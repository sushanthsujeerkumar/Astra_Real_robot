"""Simulated battery for testing on the laptop.

Publishes sensor_msgs/BatteryState on /battery_state at 1 Hz. Drains slowly,
recharges while /astra/charging is true. The real robot will replace this node
with a hardware battery driver publishing the same topic.
"""
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import BatteryState
from std_msgs.msg import Bool, Float32


class BatterySim(Node):
    def __init__(self):
        super().__init__('battery_sim')
        self.declare_parameter('initial_percentage', 100.0)
        self.declare_parameter('drain_rate', 0.05)    # % per second
        self.declare_parameter('charge_rate', 1.0)    # % per second

        self.percentage = self.get_parameter('initial_percentage').value
        self.charging = False

        self.pub = self.create_publisher(BatteryState, '/battery_state', 10)
        self.create_subscription(Bool, '/astra/charging', self.on_charging, 10)
        self.create_subscription(Float32, '/battery_sim/set_percentage', self.on_set, 10)
        self.create_timer(1.0, self.tick)

    def on_charging(self, msg: Bool):
        self.charging = msg.data

    def on_set(self, msg: Float32):
        self.percentage = max(0.0, min(100.0, msg.data))
        self.get_logger().info(f'Battery manually set to {self.percentage:.0f}%')

    def tick(self):
        if self.charging:
            rate = self.get_parameter('charge_rate').value
            self.percentage = min(100.0, self.percentage + rate)
        else:
            rate = self.get_parameter('drain_rate').value
            self.percentage = max(0.0, self.percentage - rate)

        msg = BatteryState()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.percentage = self.percentage / 100.0
        msg.power_supply_status = (BatteryState.POWER_SUPPLY_STATUS_CHARGING
                                   if self.charging else
                                   BatteryState.POWER_SUPPLY_STATUS_DISCHARGING)
        msg.present = True
        self.pub.publish(msg)


def main(args=None):
    rclpy.init(args=args)
    node = BatterySim()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
