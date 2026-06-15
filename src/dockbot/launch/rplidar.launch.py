import os

from ament_index_python.packages import get_package_share_directory

from launch import LaunchDescription
from launch.actions import ExecuteProcess, RegisterEventHandler
from launch.event_handlers import OnProcessExit
from launch_ros.actions import Node


def generate_launch_description():
    pkg_path = get_package_share_directory('dockbot')

    # if a previous session was killed mid-scan the A1 wedges until a USB
    # re-enumeration — health-check (and reset if needed) before starting
    preflight = ExecuteProcess(
        cmd=['python3', os.path.join(pkg_path, 'scripts', 'reset_rplidar.py')],
        output='screen')

    lidar = Node(
        package='rplidar_ros',
        executable='rplidar_composition',
        output='screen',
        respawn=True,
        respawn_delay=3.0,
        parameters=[{
            'serial_port': '/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0',
            'serial_baudrate': 115200,
            'frame_id': 'laser_frame',
            'angle_compensate': True,
            'scan_mode': 'Standard'
        }]
    )

    return LaunchDescription([
        preflight,
        RegisterEventHandler(OnProcessExit(target_action=preflight,
                                           on_exit=[lidar])),
    ])
