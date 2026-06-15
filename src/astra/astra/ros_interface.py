"""Astra's ROS2 node: map/pose/battery streaming, GUI teleop, Nav2 client, map saving."""
import base64
import math
import threading
import time

import rclpy
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node
from rclpy.qos import QoSProfile, QoSDurabilityPolicy, QoSReliabilityPolicy

from geometry_msgs.msg import PoseWithCovarianceStamped, Twist
from nav_msgs.msg import OccupancyGrid, Path
from sensor_msgs.msg import BatteryState
from std_msgs.msg import Bool, Float32
from nav2_msgs.action import NavigateToPose
from lifecycle_msgs.srv import GetState
from std_srvs.srv import Empty
from tf2_ros import Buffer, TransformListener


def yaw_from_quat(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y),
                      1.0 - 2.0 * (q.y * q.y + q.z * q.z))


class AstraNode(Node):
    """All ROS I/O for the backend. Callbacks store latest data; the web layer polls
    or registers listeners (called from ROS executor thread)."""

    def __init__(self):
        super().__init__('astra_backend')
        self.cb_group = ReentrantCallbackGroup()

        # latest state
        self.map_msg = None
        self.map_version = 0
        self.pose = None            # {'x','y','yaw'}
        self.battery_pct = None
        self.battery_charging = False
        self.nav_state = 'idle'     # idle|navigating|returning_to_dock|charging|estopped
        self.nav_target = None
        self.nav_goal = None        # {'x','y','yaw'} of current destination
        self.nav_distance_remaining = None
        self.nav_eta_seconds = None
        self._eta_hist = []         # [(t, dist)] recent progress for ETA estimation
        self.path = []              # [[x, y], ...] current planned route
        self.path_version = 0
        self.estopped = False
        self._goal_handle = None
        self._nav_done_cb = None
        self.on_state_change = None  # set by web layer

        map_qos = QoSProfile(depth=1,
                             reliability=QoSReliabilityPolicy.RELIABLE,
                             durability=QoSDurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(OccupancyGrid, '/map', self._on_map, map_qos,
                                 callback_group=self.cb_group)
        self.create_subscription(BatteryState, '/battery_state', self._on_battery, 10,
                                 callback_group=self.cb_group)
        self.create_subscription(Path, '/plan', self._on_plan, 10,
                                 callback_group=self.cb_group)

        self.cmd_pub = self.create_publisher(Twist, '/cmd_vel_gui', 10)
        self.charging_pub = self.create_publisher(Bool, '/astra/charging', 10)
        self.battery_set_pub = self.create_publisher(Float32, '/battery_sim/set_percentage', 10)
        self.initpose_pub = self.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
        self.estop_pub = self.create_publisher(Twist, '/cmd_vel_estop', 10)
        self._estop_timer = None

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self, spin_thread=False)
        self.create_timer(0.2, self._update_pose, callback_group=self.cb_group)

        self.nav_client = ActionClient(self, NavigateToPose, 'navigate_to_pose',
                                       callback_group=self.cb_group)
        self.nav_ready = False
        self._bt_state_client = self.create_client(GetState, '/bt_navigator/get_state',
                                                   callback_group=self.cb_group)
        self._global_loc_client = self.create_client(
            Empty, '/reinitialize_global_localization', callback_group=self.cb_group)

    # ---------------- subscriptions ----------------
    def _on_map(self, msg):
        self.map_msg = msg
        self.map_version += 1

    def _on_battery(self, msg):
        self.battery_pct = round(msg.percentage * 100.0, 1)
        self.battery_charging = (msg.power_supply_status ==
                                 BatteryState.POWER_SUPPLY_STATUS_CHARGING)

    def _on_plan(self, msg):
        if self.nav_state not in ('navigating', 'returning_to_dock'):
            return
        pts = [[p.pose.position.x, p.pose.position.y] for p in msg.poses]
        if len(pts) > 200:  # downsample for the GUI
            step = len(pts) / 200.0
            pts = [pts[int(i * step)] for i in range(200)] + [pts[-1]]
        self.path = pts
        self.path_version += 1

    def _update_pose(self):
        try:
            t = self.tf_buffer.lookup_transform('map', 'base_link', rclpy.time.Time())
            self.pose = {
                'x': t.transform.translation.x,
                'y': t.transform.translation.y,
                'yaw': yaw_from_quat(t.transform.rotation),
            }
        except Exception:
            pass  # TF not available yet (e.g. SLAM not started)

    # ---------------- teleop ----------------
    def teleop(self, lin: float, ang: float):
        if self.estopped:
            return
        msg = Twist()
        msg.linear.x = max(-0.5, min(0.5, float(lin)))
        msg.angular.z = max(-1.5, min(1.5, float(ang)))
        self.cmd_pub.publish(msg)

    # ---------------- emergency stop ----------------
    def estop_engage(self):
        """Freeze the robot: cancel navigation and hold zero velocity at top
        twist_mux priority until released."""
        if self.estopped:
            return
        self.estopped = True
        self.cancel_navigation()
        self.nav_state = 'estopped'
        if self._estop_timer is None:
            self._estop_timer = self.create_timer(0.1, lambda: self.estop_pub.publish(Twist()),
                                                  callback_group=self.cb_group)
        self.get_logger().warn('EMERGENCY STOP engaged')
        self._notify()

    def estop_release(self):
        if not self.estopped:
            return
        self.estopped = False
        if self._estop_timer is not None:
            self._estop_timer.cancel()
            self.destroy_timer(self._estop_timer)
            self._estop_timer = None
        if self.nav_state == 'estopped':
            self.nav_state = 'idle'
            self.nav_target = None
        self.get_logger().info('Emergency stop released')
        self._notify()

    # ---------------- charging / battery ----------------
    def set_charging(self, charging: bool):
        self.charging_pub.publish(Bool(data=charging))

    def set_battery(self, pct: float):
        self.battery_set_pub.publish(Float32(data=float(pct)))

    # ---------------- Nav2 health ----------------
    def bt_navigator_active(self, timeout=3.0) -> bool:
        """True only when bt_navigator's lifecycle state is ACTIVE — an action
        server can exist in the graph while still deactivated (it then rejects
        every goal), so plain server discovery is not a health check."""
        if not self._bt_state_client.wait_for_service(timeout_sec=timeout):
            return False
        fut = self._bt_state_client.call_async(GetState.Request())
        done = threading.Event()
        fut.add_done_callback(lambda _: done.set())
        if not done.wait(timeout):
            return False
        res = fut.result()
        return res is not None and res.current_state.id == 3  # PRIMARY_STATE_ACTIVE

    # ---------------- re-localization (lost / kidnapped robot) ----------------
    def relocalize(self, done_cb=None) -> bool:
        """Scatter AMCL particles over the whole map, then spin slowly so the
        laser can disambiguate where the robot actually is."""
        if self.estopped or self.nav_state in ('navigating', 'returning_to_dock',
                                               'relocalizing'):
            return False
        self.cancel_navigation()
        self.nav_state = 'relocalizing'
        self.nav_target = None
        self._notify()

        def worker():
            try:
                if self._global_loc_client.wait_for_service(timeout_sec=5.0):
                    fut = self._global_loc_client.call_async(Empty.Request())
                    done = threading.Event()
                    fut.add_done_callback(lambda _: done.set())
                    done.wait(5.0)
                else:
                    self.get_logger().warn('AMCL global localization service unavailable')
                # spin in place: ~2 slow turns each way while AMCL converges
                for direction in (1.0, -1.0):
                    for _ in range(110):           # 11 s per direction @10 Hz
                        if self.estopped:
                            raise InterruptedError
                        msg = Twist()
                        msg.angular.z = 0.6 * direction
                        self.cmd_pub.publish(msg)
                        time.sleep(0.1)
                self.cmd_pub.publish(Twist())
            except InterruptedError:
                pass
            finally:
                if self.nav_state == 'relocalizing':
                    self.nav_state = 'idle'
                self._notify()
                if done_cb:
                    done_cb()
        threading.Thread(target=worker, daemon=True).start()
        return True

    # ---------------- manual pose estimate (admin taps the map) ----------------
    def set_pose_estimate(self, x: float, y: float, done_cb=None) -> bool:
        """Admin told us where the robot really is. Seed AMCL there with an
        unknown heading, then spin briefly so the laser locks the yaw."""
        if self.estopped or self.nav_state in ('navigating', 'returning_to_dock',
                                               'relocalizing'):
            return False
        self.cancel_navigation()
        self.nav_state = 'relocalizing'
        self._notify()

        def worker():
            try:
                msg = PoseWithCovarianceStamped()
                msg.header.frame_id = 'map'
                msg.header.stamp = self.get_clock().now().to_msg()
                msg.pose.pose.position.x = float(x)
                msg.pose.pose.position.y = float(y)
                msg.pose.pose.orientation.w = 1.0
                msg.pose.covariance[0] = 0.25
                msg.pose.covariance[7] = 0.25
                msg.pose.covariance[35] = 6.28   # heading unknown
                for _ in range(3):
                    self.initpose_pub.publish(msg)
                    time.sleep(0.3)
                for _ in range(120):              # 12 s slow spin to find yaw
                    if self.estopped:
                        raise InterruptedError
                    t = Twist()
                    t.angular.z = 0.6
                    self.cmd_pub.publish(t)
                    time.sleep(0.1)
                self.cmd_pub.publish(Twist())
            except InterruptedError:
                pass
            finally:
                if self.nav_state == 'relocalizing':
                    self.nav_state = 'idle'
                self._notify()
                if done_cb:
                    done_cb()
        threading.Thread(target=worker, daemon=True).start()
        return True

    # ---------------- AMCL initial pose ----------------
    def publish_initial_pose_when_ready(self, pose: dict, timeout=60.0):
        """Tell AMCL where the robot is, once AMCL has come up (non-blocking)."""
        def worker():
            import time
            deadline = time.time() + timeout
            while time.time() < deadline:
                if self.initpose_pub.get_subscription_count() > 0:
                    time.sleep(2.0)  # let AMCL finish activating
                    msg = PoseWithCovarianceStamped()
                    msg.header.frame_id = 'map'
                    msg.header.stamp = self.get_clock().now().to_msg()
                    msg.pose.pose.position.x = pose['x']
                    msg.pose.pose.position.y = pose['y']
                    msg.pose.pose.orientation.z = math.sin(pose['yaw'] / 2.0)
                    msg.pose.pose.orientation.w = math.cos(pose['yaw'] / 2.0)
                    msg.pose.covariance[0] = 0.25
                    msg.pose.covariance[7] = 0.25
                    msg.pose.covariance[35] = 0.07
                    for _ in range(3):
                        self.initpose_pub.publish(msg)
                        time.sleep(0.5)
                    self.get_logger().info(
                        f'Initial pose sent to AMCL: ({pose["x"]:.2f}, {pose["y"]:.2f})')
                    return
                time.sleep(1.0)
            self.get_logger().warn('AMCL never subscribed to /initialpose')
        threading.Thread(target=worker, daemon=True).start()

    # ---------------- navigation ----------------
    def navigate_to(self, x: float, y: float, yaw: float, target_name: str,
                    state: str = 'navigating', done_cb=None) -> bool:
        if self.estopped:
            self.get_logger().warn('Navigation refused: emergency stop engaged')
            return False
        if self.nav_state == 'relocalizing':
            self.get_logger().warn('Navigation refused: re-localization in progress')
            return False
        if not self.nav_client.wait_for_server(timeout_sec=3.0):
            self.get_logger().error('Nav2 action server unavailable')
            return False
        self.cancel_navigation(wait=False)

        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = 'map'
        goal.pose.header.stamp = self.get_clock().now().to_msg()
        goal.pose.pose.position.x = float(x)
        goal.pose.pose.position.y = float(y)
        goal.pose.pose.orientation.z = math.sin(yaw / 2.0)
        goal.pose.pose.orientation.w = math.cos(yaw / 2.0)

        self.nav_state = state
        self.nav_target = target_name
        self.nav_goal = {'x': float(x), 'y': float(y), 'yaw': float(yaw)}
        self.nav_distance_remaining = None
        self.nav_eta_seconds = None
        self._eta_hist = []
        self.path = []
        self.path_version += 1
        self._nav_done_cb = done_cb
        self._notify()

        send_fut = self.nav_client.send_goal_async(goal, feedback_callback=self._nav_feedback)
        send_fut.add_done_callback(self._goal_response)
        return True

    def _goal_response(self, fut):
        handle = fut.result()
        if not handle or not handle.accepted:
            self.get_logger().warn('Nav goal rejected')
            self._finish_nav(False)
            return
        self._goal_handle = handle
        handle.get_result_async().add_done_callback(self._nav_result)

    def _nav_feedback(self, fb):
        dist = fb.feedback.distance_remaining
        self.nav_distance_remaining = round(dist, 2)
        eta_msg = fb.feedback.estimated_time_remaining
        eta_s = eta_msg.sec + eta_msg.nanosec * 1e-9
        if eta_s < 1.0:
            # Nav2 Humble reports 0 here — estimate from observed progress instead
            now = time.time()
            self._eta_hist.append((now, dist))
            self._eta_hist = [(t, d) for t, d in self._eta_hist if now - t < 8.0]
            if len(self._eta_hist) >= 3:
                (t0, d0), (t1, d1) = self._eta_hist[0], self._eta_hist[-1]
                speed = (d0 - d1) / (t1 - t0) if t1 > t0 else 0.0
                if speed > 0.02:
                    eta_s = dist / speed
        self.nav_eta_seconds = round(eta_s) if eta_s >= 1.0 else None

    def _nav_result(self, fut):
        try:
            status = fut.result().status
        except Exception:
            status = 0
        self._finish_nav(status == 4)  # STATUS_SUCCEEDED

    def _finish_nav(self, success: bool):
        cb = self._nav_done_cb
        self._nav_done_cb = None
        self._goal_handle = None
        target = self.nav_target
        if self.nav_state in ('navigating', 'returning_to_dock'):
            self.nav_state = 'idle'
            self.nav_target = None
        self.nav_goal = None
        self.nav_distance_remaining = None
        self.nav_eta_seconds = None
        self.path = []
        self.path_version += 1
        self._notify()
        if cb:
            try:
                cb(success, target)
            except Exception as e:
                self.get_logger().error(f'nav done callback error: {e}')

    def cancel_navigation(self, wait=True):
        if self._goal_handle is not None:
            try:
                self._goal_handle.cancel_goal_async()
            except Exception:
                pass
        self._goal_handle = None
        self._nav_done_cb = None
        if self.nav_state in ('navigating', 'returning_to_dock'):
            self.nav_state = 'idle'
            self.nav_target = None
            self.nav_goal = None
            self.nav_distance_remaining = None
            self.nav_eta_seconds = None
            self.path = []
            self.path_version += 1
            self._notify()

    def _notify(self):
        if self.on_state_change:
            try:
                self.on_state_change()
            except Exception:
                pass

    # ---------------- snapshots for the web layer ----------------
    def map_snapshot(self):
        m = self.map_msg
        if m is None:
            return None
        return {
            'type': 'map',
            'version': self.map_version,
            'w': m.info.width,
            'h': m.info.height,
            'resolution': m.info.resolution,
            'origin': {'x': m.info.origin.position.x, 'y': m.info.origin.position.y},
            # array('b').tobytes() keeps two's complement: unknown (-1) arrives as 255
            'data_b64': base64.b64encode(m.data.tobytes()).decode(),
        }

    def status_snapshot(self):
        return {
            'type': 'status',
            'state': self.nav_state,
            'target': self.nav_target,
            'goal': self.nav_goal,
            'distance_remaining': self.nav_distance_remaining,
            'eta_seconds': self.nav_eta_seconds,
            'estopped': self.estopped,
            'nav_ready': self.nav_ready,
        }

    def path_snapshot(self):
        return {'type': 'path', 'version': self.path_version, 'points': self.path}
