"""Astra backend entry point: rclpy node in a background thread + FastAPI/uvicorn.

Starts the correct dynamic stack (mapping vs localization+Nav2) based on the
persisted setup state, and tears down all managed processes on exit.
"""
import atexit
import math
import signal
import threading
import time

import rclpy
from rclpy.executors import MultiThreadedExecutor
import uvicorn

from .api import create_app
from .dock_manager import DockManager
from .llm import AstraLLM
from .process_manager import ProcessManager
from .ros_interface import AstraNode
from .store import Store


def main(args=None):
    rclpy.init(args=args)
    node = AstraNode()
    node.declare_parameter('port', 8080)
    node.declare_parameter('sim', True)
    port = node.get_parameter('port').value
    use_sim_time = node.get_parameter('sim').value

    store = Store()
    procs = ProcessManager(use_sim_time, node.get_logger())
    llm = AstraLLM(node.get_logger())
    dock_mgr = DockManager(node, store, node.get_logger())

    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    ros_thread = threading.Thread(target=executor.spin, daemon=True)
    ros_thread.start()

    # start whichever dynamic stack matches the persisted state: a wizard in
    # progress (first run or add-map) needs SLAM mapping, otherwise AMCL+Nav2
    wizard = store.config.get('wizard')
    if wizard and wizard.get('active'):
        node.get_logger().info(f'Wizard in progress ({wizard["step"]}) — starting SLAM mapping')
        procs.start_mapping_stack()
    elif store.config['setup_complete'] and store.config.get('active_map'):
        node.get_logger().info('Setup complete — starting localization + Nav2')
        procs.start_nav_stack(store.config['active_map'])
        if store.last_pose():
            node.publish_initial_pose_when_ready(store.last_pose())
    else:
        node.get_logger().info('No setup — starting SLAM mapping')
        procs.start_mapping_stack()

    # Nav2's bringup occasionally hangs (lifecycle managers stall before
    # activation) or its process dies — watch it and restart automatically.
    def nav_watchdog():
        strikes = 0
        while True:
            time.sleep(15.0)
            wizard = store.config.get('wizard')
            if (wizard and wizard.get('active')) or not store.config['setup_complete'] \
                    or not store.config.get('active_map'):
                node.nav_ready = False
                strikes = 0
                continue

            def respawn(reason):
                node.get_logger().warn(f'Nav watchdog: {reason} — restarting nav stack')
                node.nav_ready = False
                procs.start_nav_stack(store.config['active_map'])
                if store.last_pose():
                    node.publish_initial_pose_when_ready(store.last_pose())

            if not procs.running('nav'):
                respawn('nav stack process is not running')
                strikes = 0
                continue
            if node.bt_navigator_active():
                if not node.nav_ready:
                    node.get_logger().info('Nav2 is active — navigation ready')
                node.nav_ready = True
                strikes = 0
            else:
                node.nav_ready = False
                strikes += 1
                if strikes >= 5:   # ~75 s stuck without an ACTIVE bt_navigator
                    respawn('Nav2 stuck without activating')
                    strikes = 0
    threading.Thread(target=nav_watchdog, daemon=True).start()

    # remember the robot's pose (per map) so AMCL can be seeded on the next boot
    def persist_pose():
        while True:
            time.sleep(5.0)
            p = node.pose
            m = store.current_map()
            if p is None or m is None:
                continue
            last = m.get('last_pose')
            if last is None or math.hypot(p['x'] - last['x'], p['y'] - last['y']) > 0.1 \
                    or abs(p['yaw'] - last['yaw']) > 0.15:
                store.set_last_pose(p)
    threading.Thread(target=persist_pose, daemon=True).start()

    dock_mgr.start()
    atexit.register(procs.stop_all)

    # uvicorn replaces these once the server starts (and we clean up in the
    # finally block); this covers signals arriving before/without that.
    def _on_signal(signum, _frame):
        procs.stop_all()
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    app = create_app(node, store, procs, dock_mgr, llm)
    try:
        uvicorn.run(app, host='0.0.0.0', port=port, log_level='warning')
    except KeyboardInterrupt:
        pass
    finally:
        procs.stop_all()
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
