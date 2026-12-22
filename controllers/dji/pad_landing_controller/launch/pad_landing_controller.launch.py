import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

def generate_launch_description():
    
    default_config = os.path.join(
        get_package_share_directory('pad_landing_controller'), 'config', 'landing_params.yaml')
    default_model = os.path.join(
        get_package_share_directory('dji_captain'), 'models', 'M350',
        'discrete_model', 'discrete_models.yaml')
    model_path = LaunchConfiguration('model_path')
    robot_name = LaunchConfiguration('robot_name')
    use_sim_time = LaunchConfiguration('use_sim_time')
    config_file = LaunchConfiguration('config_file')
    max_drone_age_s = LaunchConfiguration('max_drone_age_s')
    max_pad_age_s = LaunchConfiguration('max_pad_age_s')
    max_prediction_s = LaunchConfiguration('max_prediction_s')
    turn_off_motors_on_landed = LaunchConfiguration('turn_off_motors_on_landed')
    descent_rate_mps = LaunchConfiguration('descent_rate_mps')
    final_descent_rate_mps = LaunchConfiguration('final_descent_rate_mps')
    max_xy_speed_mps = LaunchConfiguration('max_xy_speed_mps')
    max_down_speed_mps = LaunchConfiguration('max_down_speed_mps')
    
    return LaunchDescription([
        DeclareLaunchArgument('robot_name', default_value='M350', description='Robot namespace'),
        DeclareLaunchArgument('use_sim_time', default_value='false',
                              description='Use /clock for Unity or rosbag playback'),
        DeclareLaunchArgument('config_file', default_value=default_config),
        DeclareLaunchArgument('model_path', default_value=default_model,
                              description='Identified discrete vehicle model in YAML format'),
        DeclareLaunchArgument('max_drone_age_s', default_value='0.3',
                              description='Maximum drone odometry age [s]'),
        DeclareLaunchArgument('max_pad_age_s', default_value='1.0',
                              description='Maximum landing-pad observation age [s]'),
        DeclareLaunchArgument('max_prediction_s', default_value='10.0',
                              description='Maximum prediction duration from the last real pad observation [s]'),
        DeclareLaunchArgument('turn_off_motors_on_landed', default_value='true',
                              description='Request motor shutdown when the FSM reaches LANDED'),
        DeclareLaunchArgument('descent_rate_mps', default_value='0.4',
                              description='Height-reference descent rate [m/s]'),
        DeclareLaunchArgument('final_descent_rate_mps', default_value='0.35',
                              description='Height-reference descent rate during final descent [m/s]'),
        DeclareLaunchArgument('max_xy_speed_mps', default_value='1.5',
                              description='Maximum horizontal velocity command per axis [m/s]'),
        DeclareLaunchArgument('max_down_speed_mps', default_value='0.5',
                              description='Maximum downward velocity command [m/s]'),
        
        Node(
            package='pad_landing_controller', executable='pad_landing_as',
            name='pad_landing_action_server', namespace=robot_name, output='screen',
            parameters=[
                config_file,
                {
                    'robot_name': robot_name,
                    'landing_lqr_controller.model_path': model_path,
                    'use_sim_time': ParameterValue(use_sim_time, value_type=bool),
                    'landing_relative_state.max_drone_age_s': ParameterValue(
                        max_drone_age_s, value_type=float),
                    'landing_relative_state.max_pad_age_s': ParameterValue(
                        max_pad_age_s, value_type=float),
                    'pad_odometry.max_prediction_s': ParameterValue(
                        max_prediction_s, value_type=float),
                    'landing_manager.turn_off_motors_on_landed': ParameterValue(
                        turn_off_motors_on_landed, value_type=bool),
                    'landing_manager.descent_rate_mps': ParameterValue(
                        descent_rate_mps, value_type=float),
                    'landing_manager.final_descent_rate_mps': ParameterValue(
                        final_descent_rate_mps, value_type=float),
                    'landing_lqr_controller.max_xy_speed_mps': ParameterValue(
                        max_xy_speed_mps, value_type=float),
                    'landing_lqr_controller.max_down_speed_mps': ParameterValue(
                        max_down_speed_mps, value_type=float),
                },
            ]),
    ])
