"""Post-setup stack: AMCL + map_server on the saved map + full Nav2.

Spawned and managed by the astra backend's ProcessManager. The backend
publishes the robot's last known pose on /initialpose once AMCL is up.
"""
import os

from ament_index_python.packages import get_package_share_directory

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration


def generate_launch_description():
    use_sim_time = LaunchConfiguration('use_sim_time')
    map_yaml = LaunchConfiguration('map')
    dockbot_launch = os.path.join(get_package_share_directory('dockbot'), 'launch')

    localization = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([os.path.join(dockbot_launch, 'localization_launch.py')]),
        launch_arguments={'use_sim_time': use_sim_time, 'map': map_yaml}.items())

    nav2 = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([os.path.join(dockbot_launch, 'navigation_launch.py')]),
        launch_arguments={'use_sim_time': use_sim_time}.items())

    return LaunchDescription([
        DeclareLaunchArgument('use_sim_time', default_value='true'),
        DeclareLaunchArgument(
            'map',
            default_value=os.path.expanduser('~/.astra/maps/university_map.yaml')),
        localization,
        nav2,
    ])
