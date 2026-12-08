from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    # Launch arguments
    robot_ns = LaunchConfiguration('robot_name')
    use_sim_time = LaunchConfiguration('use_sim_time')
    ignore_health_check = LaunchConfiguration('ignore_health_check')
    dive_depth_threshold = LaunchConfiguration('dive_depth_threshold')
    altitude_limit = LaunchConfiguration('altitude_limit')
    altitude_limit_at_speed = LaunchConfiguration('altitude_limit_at_speed')
    max_dive_time = LaunchConfiguration('max_dive_time')
    max_depth = LaunchConfiguration('max_depth')
    abort_recovery_time = LaunchConfiguration('abort_recovery_time')

    #Namespace
    robot_ns_launch_arg = DeclareLaunchArgument(
        'robot_name', default_value='lolo',
        description='Namespace the captain runs in')

    # General
    use_sim_time_launch_arg = DeclareLaunchArgument(
        'use_sim_time', default_value='false',
        description='Use simulation (/clock) time')

    ignore_health_check_launch_arg = DeclareLaunchArgument(
        'ignore_health_check', default_value='false',
        description='Forward commands regardless of health (abort still applies)')

    # Health limits
    dive_depth_threshold_launch_arg = DeclareLaunchArgument(
        'dive_depth_threshold', default_value='1.0',
        description='Depth [m, positive down] above which the vehicle counts as diving')

    altitude_limit_launch_arg = DeclareLaunchArgument(
        'altitude_limit', default_value='0.5',
        description='Minimum altitude [m]')

    altitude_limit_at_speed_launch_arg = DeclareLaunchArgument(
        'altitude_limit_at_speed', default_value='1.5',
        description='Minimum altitude [m] when moving faster than 0.5 m/s')

    max_dive_time_launch_arg = DeclareLaunchArgument(
        'max_dive_time', default_value='1800.0',
        description='Maximum time [s] below dive_depth_threshold')

    max_depth_launch_arg = DeclareLaunchArgument(
        'max_depth', default_value='12.0',
        description='Maximum depth [m, positive down]')

    abort_recovery_time_launch_arg = DeclareLaunchArgument(
        'abort_recovery_time', default_value='10.0',
        description='Time [s] the health stays ERROR after an abort')

    # Node
    # value_type converts the launch argument string, so float parameters
    # also accept integers (15 -> 15.0).
    captain_node = Node(
        package='lolo_captain_cpp',
        executable='lolo_captain_cpp',
        namespace=robot_ns,
        output='screen',
        parameters=[{
            # General
            'use_sim_time': ParameterValue(use_sim_time, value_type=bool),
            'ignore_health_check': ParameterValue(ignore_health_check, value_type=bool),

            # Health monitor
            'dive_depth_threshold': ParameterValue(dive_depth_threshold, value_type=float),
            'altitude_limit': ParameterValue(altitude_limit, value_type=float),
            'altitude_limit_at_speed': ParameterValue(altitude_limit_at_speed, value_type=float),
            'max_dive_time': ParameterValue(max_dive_time, value_type=float),
            'max_depth': ParameterValue(max_depth, value_type=float),
            'abort_recovery_time': ParameterValue(abort_recovery_time, value_type=float),
        }],
    )

    return LaunchDescription([
        robot_ns_launch_arg,
        use_sim_time_launch_arg,
        ignore_health_check_launch_arg,
        dive_depth_threshold_launch_arg,
        altitude_limit_launch_arg,
        altitude_limit_at_speed_launch_arg,
        max_dive_time_launch_arg,
        max_depth_launch_arg,
        abort_recovery_time_launch_arg,
        captain_node
    ])
