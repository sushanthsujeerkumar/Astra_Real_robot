"""THE single command to start Astra.

    ros2 launch astra astra.launch.py              # simulation (Gazebo)
    ros2 launch astra astra.launch.py mode:=real   # real robot (Pi + RPLidar)

Starts the static layer: robot (sim or real), simulated battery (sim only),
the Astra web backend, and a fullscreen kiosk browser. The backend itself
starts/stops the mapping or localization+Nav2 stack based on setup state.
"""
import json
import os
import shutil

from ament_index_python.packages import get_package_share_directory

from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess,
                            IncludeLaunchDescription, TimerAction)
from launch.conditions import IfCondition, UnlessCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PythonExpression
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def saved_spawn_pose():
    """Where the robot was at last shutdown (active map's last AMCL pose).

    In simulation Gazebo always respawns the robot, so we spawn it at this
    pose to keep the simulated world consistent with the seeded AMCL pose —
    otherwise the GUI and Gazebo disagree and navigation drives into walls.
    Assumes the first map was started from the Gazebo spawn point, which makes
    the map frame coincide with the world frame.
    """
    try:
        cfg = json.load(open(os.path.expanduser('~/.astra/config.json')))
        maps = json.load(open(os.path.expanduser('~/.astra/maps.json')))
        wizard = cfg.get('wizard')
        if cfg.get('setup_complete') and not (wizard and wizard.get('active')):
            pose = maps['maps'][cfg['active_map']].get('last_pose')
            if pose:
                return str(pose['x']), str(pose['y']), str(pose['yaw'])
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return '0.0', '0.0', '0.0'


def find_browser():
    for b in ('google-chrome', 'chromium-browser', 'chromium'):
        path = shutil.which(b)
        if path:
            return path
    return None


def generate_launch_description():
    mode = LaunchConfiguration('mode')
    port = LaunchConfiguration('port')
    kiosk = LaunchConfiguration('kiosk')

    dockbot_launch = os.path.join(get_package_share_directory('dockbot'), 'launch')
    is_sim = PythonExpression(['"', mode, '" == "sim"'])

    # --- robot base: Gazebo simulation (respawn where the robot last was) ---
    sx, sy, syaw = saved_spawn_pose()
    sim = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([os.path.join(dockbot_launch, 'launch_sim.launch.py')]),
        launch_arguments={'spawn_x': sx, 'spawn_y': sy, 'spawn_yaw': syaw}.items(),
        condition=IfCondition(is_sim))

    # --- robot base: real hardware (Pi/Jetson + Arduino motors + RPLidar) ---
    real_base = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([os.path.join(dockbot_launch, 'launch_robot.launch.py')]),
        condition=UnlessCondition(is_sim))
    real_lidar = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([os.path.join(dockbot_launch, 'rplidar.launch.py')]),
        condition=UnlessCondition(is_sim))
    real_joystick = IncludeLaunchDescription(
        PythonLaunchDescriptionSource([os.path.join(dockbot_launch, 'joystick.launch.py')]),
        condition=UnlessCondition(is_sim))

    # --- simulated battery (real robot publishes /battery_state from hardware) ---
    battery = Node(
        package='astra', executable='battery_sim', name='battery_sim',
        parameters=[{'use_sim_time': False}],
        condition=IfCondition(is_sim))

    # --- Astra backend (web server + ROS bridge + process manager) ---
    backend = Node(
        package='astra', executable='backend', name='astra_backend',
        output='screen',
        parameters=[{'port': ParameterValue(port, value_type=int),
                     'sim': ParameterValue(is_sim, value_type=bool),
                     'use_sim_time': ParameterValue(is_sim, value_type=bool)}])

    # --- kiosk browser ---
    actions = [
        DeclareLaunchArgument('mode', default_value='sim',
                              description='sim (Gazebo) or real (Pi hardware)'),
        DeclareLaunchArgument('port', default_value='8080'),
        DeclareLaunchArgument('kiosk', default_value='true',
                              description='Open fullscreen browser automatically'),
        sim, real_base, real_lidar, real_joystick,
        battery, backend,
    ]

    browser = find_browser()
    if browser:
        actions.append(TimerAction(period=8.0, actions=[ExecuteProcess(
            cmd=[browser, '--kiosk', '--app=http://localhost:8080',
                 '--noerrdialogs', '--disable-session-crashed-bubble',
                 '--autoplay-policy=no-user-gesture-required'],
            condition=IfCondition(kiosk))]))
    else:
        actions.append(TimerAction(period=8.0, actions=[ExecuteProcess(
            cmd=['xdg-open', 'http://localhost:8080'],
            condition=IfCondition(kiosk))]))

    return LaunchDescription(actions)
