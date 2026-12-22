from .math_utils import (
    numpy_to_vector3,
    rotate_covariance,
    rotation,
    transform_point,
    vector3_to_numpy,
)
import numpy as np
from copy import deepcopy
import os
from enum import Enum

from ament_index_python.packages import get_package_share_directory
import rclpy
from rclpy.node import Node
from rclpy.time import Time
from rclpy.qos import qos_profile_sensor_data
from rclpy.executors import MultiThreadedExecutor

from geometry_msgs.msg import Point, PoseWithCovariance, Quaternion, TwistStamped
from nav_msgs.msg import Odometry
from std_srvs.srv import Trigger

from smarc_action_base.gentler_action_server import GentlerActionServer
from smarc_georef_cpp import GeorefUtils, TransformException
from smarc_msgs.msg import Topics as SmarcTopics
from transforms3d.quaternions import mat2quat
from dji_msgs.msg import (
    ObjectEkfStatusArray,
    ObjectEkfStatus,
    ObjectPoseWithCovariance,
    ObjectPoseWithCovarianceArray,
    PadLandingStatus,
    Topics as DJITopics,
    Links as DJILinks,
    PsdkTopics,
)
from .landing_control import LandingControl
from .pad_motion_handler import PadMotionHandler


class LandingState(Enum):
    IDLE = 0
    ACQUIRE = 1
    ALIGN = 2
    DESCEND = 3
    FINAL_DESCENT = 4
    TOUCHDOWN = 5
    LANDED = 6
    ABORT_CLIMB = 7
    ABORT_HOLD = 8


class PadLandingAS:
    """Action server for autonomous landing on pad:"
    "   --- Node (Done)
    "   --- GAS (Done)
    "   --- Subs (Done)
    "   --- Pubs (Done)
    "   Includes relative state estimation of the drone with respect to the landing pad,
    "   using the pad's EKF and prediction during detection loss.
    """

    PAD_CLASS_NAME = 'land_pad'
    ACTION_NAME = 'alars_land_on_pad'
    MAX_EKF_UPDATE_AGE_S = 0.8
    MAX_STATUS_AGE_S = 1.5
    MAX_PAD_POSITION_COV_TRACE= 3.0
    MAX_CONTROL_STATE_AGE_S = 0.2

    ACQUIRE_DWELL_S = 2.0
    ALIGN_DWELL_S = 2.0
    FINAL_DESCENT_ENTRY_MARGIN_M = 0.08
    TOUCHDOWN_DWELL_S = 0.5
    TOUCHDOWN_HOLD_S = 1.0
    ABORT_HOLD_DURATION_S = 1.5

    def __init__(self, node):
        self._node = node

        self._node.declare_parameter('robot_name', 'M350')
        
        self._node.declare_parameter('landing_relative_state.max_drone_age_s', 0.8)
        self._node.declare_parameter('landing_relative_state.max_pad_age_s', 1.5)
        
        self._node.declare_parameter('pad_odometry.max_prediction_s', 10.0)

        self._node.declare_parameter('landing_manager.default_timeout', 120.0)
        self._node.declare_parameter('landing_manager.align_xy_tolerance_m', 0.35)
        self._node.declare_parameter('landing_manager.align_speed_tolerance_mps', 0.2)
        self._node.declare_parameter('landing_manager.descent_rate_mps', 0.8)
        self._node.declare_parameter('landing_manager.descent_pause_xy_m', 0.2)
        self._node.declare_parameter('landing_manager.descent_pause_speed_mps', 0.6)
        self._node.declare_parameter('landing_manager.final_descent_height_m', 3.0)
        self._node.declare_parameter('landing_manager.final_descent_rate_mps', 0.35)
        self._node.declare_parameter('landing_manager.touchdown_height_m', 0.2)
        self._node.declare_parameter('landing_manager.touchdown_detection_height_m', 0.25)
        self._node.declare_parameter('landing_manager.touchdown_xy_tolerance_m', 0.2)
        self._node.declare_parameter('landing_manager.touchdown_vertical_speed_mps', 0.2)
        self._node.declare_parameter('landing_manager.estimate_loss_abort_s', 2.0)
        self._node.declare_parameter('landing_manager.abort_xy_error_m', 6.0)
        self._node.declare_parameter('landing_manager.abort_safe_height_m', 3.0)
        self._node.declare_parameter('landing_manager.abort_climb_speed_mps', 0.3)
        self._node.declare_parameter('landing_manager.abort_climb_duration_s', 5.0)
        self._node.declare_parameter('landing_manager.turn_off_motors_on_landed', True)

        default_model = os.path.join(
            get_package_share_directory('dji_captain'), 'models', 'M350',
            'discrete_model', 'discrete_models.yaml')
        self._node.declare_parameter('landing_lqr_controller.model_path', default_model)
        self._node.declare_parameter('landing_lqr_controller.q_diagonal_xy', [2.0, 2.0, 8.0, 8.0])
        self._node.declare_parameter('landing_lqr_controller.r_diagonal_xy', [4.0, 4.0])
        self._node.declare_parameter('landing_lqr_controller.z_kp', 0.55)
        self._node.declare_parameter('landing_lqr_controller.z_kd', 0.30)
        self._node.declare_parameter('landing_lqr_controller.max_xy_speed_mps', 1.5)
        self._node.declare_parameter('landing_lqr_controller.max_up_speed_mps', 0.45)
        self._node.declare_parameter('landing_lqr_controller.max_down_speed_mps', 0.35)

        self.ROBOT_NAME: str = self._node.get_parameter('robot_name').get_parameter_value().string_value.strip('/')
        
        self._max_drone_age_s: float = self._node.get_parameter('landing_relative_state.max_drone_age_s').get_parameter_value().double_value
        self._max_pad_age_s: float = self._node.get_parameter('landing_relative_state.max_pad_age_s').get_parameter_value().double_value
        
        self._max_prediction_s: float = self._node.get_parameter('pad_odometry.max_prediction_s').get_parameter_value().double_value

        self._default_timeout: float = self._node.get_parameter('landing_manager.default_timeout').get_parameter_value().double_value
        self._align_xy_tolerance_m: float = self._node.get_parameter('landing_manager.align_xy_tolerance_m').get_parameter_value().double_value
        self._align_speed_tolerance_mps: float = self._node.get_parameter('landing_manager.align_speed_tolerance_mps').get_parameter_value().double_value
        self._descent_rate_mps: float = self._node.get_parameter('landing_manager.descent_rate_mps').get_parameter_value().double_value
        self._descent_pause_xy_m: float = self._node.get_parameter('landing_manager.descent_pause_xy_m').get_parameter_value().double_value
        self._descent_pause_speed_mps: float = self._node.get_parameter('landing_manager.descent_pause_speed_mps').get_parameter_value().double_value
        self._final_descent_height_m: float = self._node.get_parameter('landing_manager.final_descent_height_m').get_parameter_value().double_value
        self._final_descent_rate_mps: float = self._node.get_parameter('landing_manager.final_descent_rate_mps').get_parameter_value().double_value
        self._touchdown_height_m: float = self._node.get_parameter('landing_manager.touchdown_height_m').get_parameter_value().double_value
        self._touchdown_detection_height_m: float = self._node.get_parameter('landing_manager.touchdown_detection_height_m').get_parameter_value().double_value
        self._touchdown_xy_tolerance_m: float = self._node.get_parameter('landing_manager.touchdown_xy_tolerance_m').get_parameter_value().double_value
        self._touchdown_vertical_speed_mps: float = self._node.get_parameter('landing_manager.touchdown_vertical_speed_mps').get_parameter_value().double_value
        self._estimate_loss_abort_s: float = self._node.get_parameter('landing_manager.estimate_loss_abort_s').get_parameter_value().double_value
        self._abort_xy_error_m: float = self._node.get_parameter('landing_manager.abort_xy_error_m').get_parameter_value().double_value
        self._abort_safe_height_m: float = self._node.get_parameter('landing_manager.abort_safe_height_m').get_parameter_value().double_value
        self._abort_climb_speed_mps: float = self._node.get_parameter('landing_manager.abort_climb_speed_mps').get_parameter_value().double_value
        self._abort_climb_duration_s: float = self._node.get_parameter('landing_manager.abort_climb_duration_s').get_parameter_value().double_value
        self._turn_off_motors_on_landed: bool = self._node.get_parameter('landing_manager.turn_off_motors_on_landed').get_parameter_value().bool_value

        self._model_path: str = self._node.get_parameter('landing_lqr_controller.model_path').get_parameter_value().string_value
        self._q_diagonal_xy = self._node.get_parameter('landing_lqr_controller.q_diagonal_xy').get_parameter_value().double_array_value
        self._r_diagonal_xy = self._node.get_parameter('landing_lqr_controller.r_diagonal_xy').get_parameter_value().double_array_value
        self._z_kp: float = self._node.get_parameter('landing_lqr_controller.z_kp').get_parameter_value().double_value
        self._z_kd: float = self._node.get_parameter('landing_lqr_controller.z_kd').get_parameter_value().double_value
        self._max_xy_speed_mps: float = self._node.get_parameter('landing_lqr_controller.max_xy_speed_mps').get_parameter_value().double_value
        self._max_up_speed_mps: float = self._node.get_parameter('landing_lqr_controller.max_up_speed_mps').get_parameter_value().double_value
        self._max_down_speed_mps: float = self._node.get_parameter('landing_lqr_controller.max_down_speed_mps').get_parameter_value().double_value

        if not np.isfinite(self._default_timeout) or self._default_timeout <= 0.0:
            raise ValueError('Landing default_timeout must be positive and finite')
        if not (self._touchdown_height_m <= self._final_descent_height_m):
            raise ValueError('Expected touchdown height <= final descent height')

        self._TF_NS: str = f"{self.ROBOT_NAME}/"
        self.MAP_FRAME: str = self._TF_NS + DJILinks.MAP
        self.BASE_FRAME: str = self._TF_NS + DJILinks.BASE_LINK
        self.BASE_FLAT_FRAME: str = self._TF_NS + DJILinks.BASE_FLAT
        self.LANDING_GEAR_FRAME: str = self._TF_NS + DJILinks.LANDING_GEAR_CENTER

        self._control: LandingControl = LandingControl(
            self._model_path, self._q_diagonal_xy, self._r_diagonal_xy,
            z_kp=self._z_kp, z_kd=self._z_kd,
            max_up_speed_mps=self._max_up_speed_mps)
        self._last_control_time: Time | None = None
        self._command_active: bool = False

        self._georef: GeorefUtils = GeorefUtils(node=self._node)
        self._drone_input: Odometry | None = None
        self._pad_input: ObjectPoseWithCovariance | None = None
        self._pad_received_at: Time | None = None
        self._drone_odom: Odometry | None = None
        self._pad_odom: Odometry | None = None
        self._status: ObjectEkfStatus | None = None
        self._status_stamp: Time | None = None
        self._pad_tracker: PadMotionHandler = PadMotionHandler(
            max_observation_age_s=self._max_pad_age_s,
            max_prediction_s=self._max_prediction_s)
        self._relative_position: np.ndarray | None = None
        self._relative_velocity: np.ndarray | None = None
        self._pad_velocity_map: np.ndarray | None = None
        self._relative_state_stamp: Time | None = None
        self._relative_prediction_active: bool = False
        
        self._pad_input_valid: bool = False
        self._previous_relative_state_valid: bool = False

        self._start_requested: bool = False
        self._action_result: tuple[bool, str] | None = None
        self._feedback: str = 'IDLE | waiting for landing data'
        self._action_pending: bool = False
        self._action_failure_reason: str = ''
        self._action_started_at: Time | None = None
        self._goal_timeout: float = self._default_timeout
        self._cancel_requested: bool = False
        self._state = LandingState.IDLE
        self._state_detail: str = 'waiting for landing goal'
        self._state_entered: Time = self.now
        self._last_fsm_update: Time = self._state_entered
        self._condition_since: Time | None = None
        self._invalid_since: Time | None = None
        self._height_reference = 0.0
        self._vertical_reference_velocity = 0.0
        self._enable_descent = False
        self._descent_allowed = False

        # Subscribers
        node.create_subscription(
            Odometry, 
            SmarcTopics.ODOM_TOPIC,
            self._drone_odom_callback, 
            qos_profile_sensor_data)
        
        node.create_subscription(
            ObjectPoseWithCovarianceArray, 
            DJITopics.PROJECTED_OBJECT_POSES_ARRAY_TOPIC,
            self._pose_array_callback, 
            qos_profile_sensor_data)
        
        node.create_subscription(
            ObjectEkfStatusArray, 
            DJITopics.OBJECT_EKF_STATUS_ARRAY_TOPIC,
            self._status_array_callback, 
            qos_profile_sensor_data)
        
        # Publisher
        self._velocity_publisher = node.create_publisher(TwistStamped, DJITopics.VELOCITY_SETPOINT_TOPIC, 10)
        self._status_publisher = node.create_publisher(PadLandingStatus, DJITopics.PAD_LANDING_STATUS_TOPIC, 10)
        
        # Service client to turn off motors
        self._turn_off_motors_client = node.create_client(Trigger, PsdkTopics.PROPS_OFF_SRV)
        
        # Process estimation, FSM, control and inputs.
        node.create_timer(self._control.dt, self._update)

        # GAS requests and monitors the landing attempt.
        self._as: GentlerActionServer = GentlerActionServer(
            self._node, self.ACTION_NAME,
            self._on_goal_received, self._on_cancel_received, self._prepare_loop,
            self._loop_inner, self._give_feedback, loop_frequency=10.0)

        self._node.get_logger().info(
            f'Landing model loaded from {self._model_path}, dt={self._control.dt:.3f}s; '
            f'state={self._state.name}.')

    @property
    def now(self) -> Time:
        """Read the current time from the node's ros clock."""
        return self._node.get_clock().now()
    
    ### Auxiliary methods
    
    def _pose_to_map(self, pose: PoseWithCovariance, frame: str):
        """Transform pose/covariance to map and return the source-to-map rotation."""
        position = vector3_to_numpy(pose.pose.position)
        orientation = rotation(pose.pose.orientation)
        frame_rotation = np.eye(3)
        if frame != self.MAP_FRAME:
            transform = self._georef.lookup_transform(self.MAP_FRAME, frame, timeout_sec=0.02)
            position = transform_point(position, transform)
            frame_rotation = rotation(transform.transform.rotation)
            orientation = frame_rotation @ orientation
        
        covariance = rotate_covariance(pose.covariance, frame_rotation)
        if (not np.isfinite(np.concatenate((position, covariance.ravel()))).all()
                or np.any(np.diag(covariance) < 0)):
            raise ValueError('non-finite pose or invalid covariance')
        
        return position, orientation, covariance, frame_rotation
    
    def _make_odometry(self, header, child_frame, position, orientation, covariance, velocity):
        """Build map-frame odometry with linear velocity expressed in child axes."""
        odometry = Odometry()
        odometry.header = deepcopy(header)
        odometry.header.frame_id = self.MAP_FRAME
        odometry.child_frame_id = child_frame
        odometry.pose.pose.position = Point(x=float(position[0]), y=float(position[1]), z=float(position[2]))
        
        w, x, y, z = mat2quat(orientation)
        odometry.pose.pose.orientation = Quaternion(w=float(w), x=float(x), y=float(y), z=float(z))
        odometry.pose.covariance = covariance.ravel().tolist()
        odometry.twist.twist.linear = numpy_to_vector3(orientation.T @ velocity)
        return odometry

    def _is_ekf_status_valid(self, now) -> bool:
        """Check the latest ekf report and log failures."""
        logger = self._node.get_logger()
        status = self._status
        if status is None or not status.initialized:
            if not self._pad_tracker.prediction_active:
                logger.info('landing-pad EKF is not initialized', throttle_duration_sec=1.0)
            return False
        age = (now - self._status_stamp).nanoseconds * 1e-9
        
        if (self._status_stamp.nanoseconds == 0 or age < -0.05
                or age > self.MAX_STATUS_AGE_S):
            logger.info(f'EKF status timestamp stale or in the future ({age:.3f}s)', throttle_duration_sec=1.0)
            return False
        
        if not 0 <= status.time_since_last_update + max(0.0, age) <= self.MAX_EKF_UPDATE_AGE_S:
            logger.info('EKF update is stale or invalid', throttle_duration_sec=1.0)
            return False
        if status.consecutive_outliers > 0 or status.consecutive_invalid_measurements > 0:
            logger.info('latest EKF measurement was rejected', throttle_duration_sec=1.0)
            return False
        return True

    def _are_relative_inputs_valid(self, now) -> bool:
        """Check odometry, EKF quality and the prediction time limit."""
        logger = self._node.get_logger()
        predicting = self._pad_tracker.prediction_active
        if predicting and not 0 <= self._pad_tracker.observation_age(now) <= self._pad_tracker.max_prediction_s:
            logger.info('landing-pad prediction has expired', throttle_duration_sec=1.0)
            return False
        if not predicting and not self._is_ekf_status_valid(now):
            return False
        if self._drone_odom is None or self._pad_odom is None:
            logger.info('waiting for drone and pad data', throttle_duration_sec=1.0)
            return False
        if not predicting and not self._pad_input_valid:
            logger.info('latest pad input is invalid', throttle_duration_sec=1.0)
            return False
        
        drone_stamp = Time.from_msg(self._drone_odom.header.stamp)
        pad_stamp = Time.from_msg(self._pad_odom.header.stamp)
        for name, stamp, max_age in [
            ('drone', drone_stamp, self._max_drone_age_s),
            ('pad', pad_stamp, self._max_pad_age_s),
        ]:
            age = (now - stamp).nanoseconds * 1e-9
            if stamp.nanoseconds == 0 or age < -0.05 or age > max_age:
                logger.info(f'{name} timestamp stale or in the future ({age:.3f}s)', throttle_duration_sec=1.0)
                return False
        if not predicting and not self._pad_tracker.velocity_ready:
            logger.info('waiting for a second pad pose to estimate velocity', throttle_duration_sec=1.0)
            return False
        
        covariance = np.asarray(self._pad_odom.pose.covariance).reshape(6, 6)
        trace = np.trace(covariance[:3, :3])
        max_trace = self.MAX_PAD_POSITION_COV_TRACE
        if not np.isfinite(trace) or (max_trace >= 0 and trace > max_trace):
            logger.info('pad position covariance is too large', throttle_duration_sec=1.0)
            return False
        return True

    ### Callbacks

    def _drone_odom_callback(self, message: Odometry):
        self._drone_input = message

    def _pose_array_callback(self, message: ObjectPoseWithCovarianceArray):
        target = self.PAD_CLASS_NAME
        estimate = next((item for item in message.objects if item.class_name == target), None)
        if estimate is None:
            return

        pad_estimate = deepcopy(estimate)
        if not pad_estimate.header.frame_id:
            pad_estimate.header.frame_id = message.header.frame_id
        if Time.from_msg(pad_estimate.header.stamp).nanoseconds == 0:
            pad_estimate.header.stamp = deepcopy(message.header.stamp)
        if self._pad_input is not None and pad_estimate.header.stamp == self._pad_input.header.stamp:
            return
        self._pad_input = pad_estimate
        self._pad_received_at = self.now

    def _status_array_callback(self, message: ObjectEkfStatusArray):
        target = self.PAD_CLASS_NAME
        self._status = next((status for status in message.statuses if status.class_name == target), None)
        self._status_stamp = Time.from_msg(message.header.stamp)

    ### Input processing

    def _process_drone_odometry(self, message: Odometry):
        try:
            position, orientation, pose_cov, pose_rotation = self._pose_to_map(message.pose, message.header.frame_id)

            # Get the latest rotation from child_frame_id into map
            twist_tf = self._georef.lookup_transform(self.MAP_FRAME, message.child_frame_id, timeout_sec=0.02)
            twist_rotation = rotation(twist_tf.transform.rotation)

            velocity = twist_rotation @ vector3_to_numpy(message.twist.twist.linear)
            angular = twist_rotation @ vector3_to_numpy(message.twist.twist.angular)
            twist_cov = rotate_covariance(message.twist.covariance, twist_rotation)
            child_frame = self.BASE_FRAME
            if self.LANDING_GEAR_FRAME != child_frame:
                gear_tf = self._georef.lookup_transform(child_frame, self.LANDING_GEAR_FRAME, timeout_sec=0.02)
                offset = orientation @ vector3_to_numpy(gear_tf.transform.translation)
                position = position + offset
                velocity = velocity + np.cross(angular, offset)
                orientation = orientation @ rotation(gear_tf.transform.rotation)
                child_frame = self.LANDING_GEAR_FRAME

            values = np.concatenate((position, velocity, angular, twist_cov.ravel()))
            if not np.isfinite(values).all() or np.any(np.diag(twist_cov) < 0):
                raise ValueError('non-finite state or invalid covariance')

            odometry = self._make_odometry(message.header, child_frame, position, orientation, pose_cov, velocity)
            odometry.twist.twist.angular = numpy_to_vector3(orientation.T @ angular)
            odometry.twist.covariance = rotate_covariance(twist_cov, orientation.T).ravel().tolist()
            self._drone_odom = odometry

        except (TransformException, ValueError) as error:
            self._drone_odom = None
            self._node.get_logger().info(f'drone transform failed: {error}', throttle_duration_sec=1.0)

    def _process_pad_estimate(self, estimate: ObjectPoseWithCovariance, received_at: Time):
        target = self.PAD_CLASS_NAME
        try:
            # Validate the pad estimate, convert it to map and update its motion history.
            header = estimate.header
            stamp = Time.from_msg(header.stamp)
            
            # Other classes can cause the ekf array to repeat this old track.
            last_stamp = self._pad_tracker.last_observation_stamp
            if last_stamp is not None and stamp <= last_stamp:
                return
            now = self.now
            age = (now - stamp).nanoseconds * 1e-9
            if (stamp.nanoseconds == 0 or stamp > received_at or not 0 <= age <= self._pad_tracker.max_observation_age_s):
                raise ValueError('pad timestamp is stale or in the future')
            if not self._is_ekf_status_valid(now):
                self._pad_tracker.reject_observation()
                self._pad_input_valid = False
                return
            position, orientation, covariance, _ = self._pose_to_map(estimate.pose, header.frame_id)
            limit = self.MAX_PAD_POSITION_COV_TRACE
            if limit >= 0 and np.trace(covariance[:3, :3]) > limit:
                raise ValueError('pad position covariance is too large')

            odometry = self._make_odometry(header, self._TF_NS + target, position, orientation,
                covariance, np.zeros(3))
            self._pad_tracker.observe(odometry, received_at)
            self._pad_input_valid = True
    
        except (TransformException, ValueError) as error:
            self._pad_tracker.reject_observation()
            self._pad_input_valid = False
            self._node.get_logger().info(f'pad data invalid: {error}', throttle_duration_sec=1.0)

    ### Relative state update

    def _update_relative_state(self):
        """Update the relative position and velocity of the drone with respect to the pad."""
        now = self.now
        prediction_enabled = self._state in (LandingState.FINAL_DESCENT, LandingState.TOUCHDOWN)
        if self._status is None or not self._status.initialized:
            # The ekf reset must not clear a bounded forecast that remains authorized.
            source_age = self._pad_tracker.observation_age(now)
            if not (prediction_enabled
                    and 0 <= source_age <= self._pad_tracker.max_prediction_s):
                self._pad_tracker.reset()
        if not self._is_ekf_status_valid(now):
            self._pad_tracker.reject_observation()

        if self._drone_input is not None:
            self._process_drone_odometry(self._drone_input)
            self._drone_input = None
        if self._pad_input is not None:
            self._process_pad_estimate(self._pad_input, self._pad_received_at)
            self._pad_input = None

        now = self.now
        prediction = self._pad_tracker.predict(now, enabled=prediction_enabled)
        self._pad_odom = (prediction if prediction is not None
                            else self._pad_tracker.last_observation)
        inputs_valid = self._are_relative_inputs_valid(now)
        if inputs_valid != self._previous_relative_state_valid:
            self._node.get_logger().info('Relative landing state is valid' if inputs_valid
                else 'Relative landing state is invalid')
        self._previous_relative_state_valid = inputs_valid
        self._relative_state_stamp = now
        self._relative_prediction_active = self._pad_tracker.prediction_active
        if not inputs_valid:
            self._relative_position = self._relative_velocity = None
            self._pad_velocity_map = None
            return

        drone_pose = self._drone_odom.pose.pose
        pad_pose = self._pad_odom.pose.pose
        self._relative_position = (vector3_to_numpy(drone_pose.position) - vector3_to_numpy(pad_pose.position))
        
        # Odometry twists compare both velocities in map.
        drone_velocity = rotation(drone_pose.orientation) @ vector3_to_numpy(self._drone_odom.twist.twist.linear)
        pad_velocity = rotation(pad_pose.orientation) @ vector3_to_numpy(self._pad_odom.twist.twist.linear)
        self._relative_velocity = drone_velocity - pad_velocity
        self._pad_velocity_map = pad_velocity
        p, v = self._relative_position, self._relative_velocity
        self._node.get_logger().info(
            f'Relative state in {self.MAP_FRAME} (drone - pad, '
            f'{"predicted" if self._pad_tracker.prediction_active else "observed"} pad, '
            f'observation age={self._pad_tracker.observation_age(now):.2f}s, '
            f'update gap={self._pad_tracker.update_gap(now):.2f}s): '
            f'position=[{p[0]:.2f}, {p[1]:.2f}, {p[2]:.2f}] m, '
            f'velocity=[{v[0]:.2f}, {v[1]:.2f}, {v[2]:.2f}] m/s, '
            f'xy={np.linalg.norm(p[:2]):.2f} m, height={p[2]:.2f} m',
            throttle_duration_sec=1.0)
    
    # Gentler action callbacks

    def _on_goal_received(self, goal_request: dict) -> tuple[bool, str]:
        if self._action_pending:
            return False, 'Landing is already active or cleanup is unfinished.'
        self._action_pending = True
        try:
            timeout = float(goal_request.get('timeout', self._default_timeout))
        except (TypeError, ValueError, OverflowError):
            timeout = 0.0
        if not 0.0 < timeout < np.inf:
            self._action_pending = False
            return False, 'timeout must be a positive finite number.'
        enable_descent = goal_request.get('enable_descent', False)
        if not isinstance(enable_descent, bool):
            self._action_pending = False
            return False, 'enable_descent must be true or false.'
        self._goal_timeout = timeout
        self._enable_descent = enable_descent
        self._action_failure_reason = ''
        self._cancel_requested = False
        self._start_requested = False
        self._action_started_at = None
        self._action_result = None
        return True, ''

    def _prepare_loop(self) -> None:
        self._start_requested = True

    def _on_cancel_received(self) -> bool:
        if not self._action_pending or self._action_result is not None:
            return False
        self._cancel_requested = True
        return True

    def _loop_inner(self) -> tuple[bool | None, str]:
        if self._cancel_requested:
            return None, ''
        return self._action_result if self._action_result is not None else (None, '')

    def _give_feedback(self) -> str:
        return self._feedback

    # Main update loop

    def _update(self) -> None:
        """Run landing updates during a goal and finish any pending cleanup."""
        if not self._action_pending:
            self._publish_status()
            return
        try:
            if self._start_requested:
                self._start_requested = False
                self._action_started_at = self.now
                if not self._cancel_requested and self._action_result is None:
                    if not self._start_landing(enable_descent=self._enable_descent):
                        raise ValueError('Landing could not start from the current state.')
            if self._action_started_at is None:
                self._publish_status()
                return
            if (not self._as.is_valid_goal and not self._cancel_requested
                    and self._action_result is None):
                self._reset_states()
                self._transition(LandingState.IDLE, 'action execution ended')
                self._action_result = (False, 'GAS execution ended before landing completed.')
            if self._action_result is None:
                if not self._cancel_requested:
                    self._update_relative_state()
                    self._update_fsm(self.now)
                    self._control_loop()
                if (self._cancel_requested
                        or self._state in (LandingState.LANDED, LandingState.IDLE)):
                    success = self._state == LandingState.LANDED and not self._cancel_requested
                    reason = self._action_failure_reason or 'Landing attempt stopped.'
                    if self._cancel_requested:
                        reason = 'Landing action cancelled.'
                    elif success:
                        reason = ''
                    self._reset_states()
                    self._transition(LandingState.IDLE, 'landing complete' if success else reason)
                    self._action_result = (success, reason)
        except Exception as error:
            self._reset_states()
            self._transition(LandingState.IDLE, 'landing execution failed')
            if self._action_result is None:
                self._action_result = (False, str(error))
            self._node.get_logger().error(f'Landing execution failed: {error}')

        xy_error, xy_speed, height, vertical_speed = self._landing_values()
        valid = np.isfinite([xy_error, xy_speed, height, vertical_speed]).all()
        self._feedback = (
            f'{self._state.name} | xy={xy_error:.2f}m | h={height:.2f}m | '
            f'vxy={xy_speed:.2f}m/s | estimate={"valid" if valid else "invalid"}')
        if (self._action_result is not None and self._action_started_at is not None
                and not self._as.is_valid_goal):
            self._action_started_at = None
            self._action_pending = False
        self._publish_status()
    
    # Landing FSM

    def _start_landing(self, enable_descent: bool = False) -> bool:
        if self._state != LandingState.IDLE:
            return False
        self._reset_states()
        self._enable_descent = enable_descent
        self._transition(LandingState.ACQUIRE, 'landing requested')
        return True

    def _reset_states(self) -> None:
        """Clear this attempt while keeping the perception history."""
        self._publish_command(np.zeros(3), self.now)
        self._condition_since = self._invalid_since = None
        self._height_reference = 0.0
        self._vertical_reference_velocity = 0.0
        self._enable_descent = False
        self._descent_allowed = False
        self._last_fsm_update = self.now

    def _transition(self, state: LandingState, detail: str) -> None:
        if state == self._state:
            return
        previous = self._state
        self._state = state
        self._state_detail = detail
        self._state_entered = self.now
        self._condition_since = self._invalid_since = None
        if state == LandingState.ALIGN:
            self._height_reference = self._landing_values()[2]
        if state == LandingState.ABORT_CLIMB:
            self._action_failure_reason = detail
        self._node.get_logger().info(f'Landing state {previous.name} -> {state.name}: {detail}')
        # Publish every transition, including LANDED before the attempt resets.
        self._publish_status()
        if state == LandingState.LANDED and self._turn_off_motors_on_landed:
            if not self._turn_off_motors_client.service_is_ready():
                self._node.get_logger().warning('Motor shutdown service is unavailable.')
                return
            self._node.get_logger().info('Drone landed; requesting motor shutdown.')
            motor_off_result = self._turn_off_motors_client.call_async(Trigger.Request())
            motor_off_result.add_done_callback(self._motor_off_response)

    def _motor_off_response(self, motor_off_result) -> None:
        try:
            response = motor_off_result.result()
        except Exception as error:
            self._node.get_logger().error(f'Motor shutdown service failed: {error}')
            return
        if response.success:
            self._node.get_logger().info(f'Motor shutdown succeeded: {response.message}')
        else:
            self._node.get_logger().error(f'Motor shutdown was rejected: {response.message}')

    def _landing_values(self) -> tuple[float, float, float, float]:
        """Return XY error, XY relative speed, relative height and vertical relative speed."""
        position, velocity = self._relative_position, self._relative_velocity
        now = self.now
        age = (now - self._relative_state_stamp).nanoseconds * 1e-9 if self._relative_state_stamp is not None else float('inf')
        prediction_allowed = self._state in (LandingState.FINAL_DESCENT, LandingState.TOUCHDOWN)
        if (position is None or velocity is None or not 0.0 <= age <= self.MAX_CONTROL_STATE_AGE_S
                or (self._relative_prediction_active and not prediction_allowed)
                or not self._are_relative_inputs_valid(now)):
            return float('inf'), float('inf'), float('nan'), float('inf')
        return (float(np.linalg.norm(position[:2])), float(np.linalg.norm(velocity[:2])),
                float(position[2]), float(velocity[2]))

    def _condition_dwell(self, condition: bool, now: Time, duration: float) -> bool:
        if not condition:
            self._condition_since = None
            return False
        if self._condition_since is None:
            self._condition_since = now
        return (now - self._condition_since).nanoseconds * 1e-9 >= duration

    def _update_fsm(self, now: Time) -> None:
        """Advance the landing phase and its height/velocity references."""
        dt = max(0.0, min((now - self._last_fsm_update).nanoseconds * 1e-9, 0.2))
        self._last_fsm_update = now
        self._vertical_reference_velocity = 0.0
        self._descent_allowed = False
        if (self._action_started_at is not None
                and not self._cancel_requested
                and self._state not in (LandingState.IDLE, LandingState.LANDED, LandingState.ABORT_CLIMB, LandingState.ABORT_HOLD)
                and (now - self._action_started_at).nanoseconds * 1e-9 >= self._goal_timeout):
            self._transition(LandingState.ABORT_CLIMB, 'landing action timed out')
        if self._state in (LandingState.IDLE, LandingState.LANDED):
            return
        state_elapsed = max(0.0, (now - self._state_entered).nanoseconds * 1e-9)

        xy_error, xy_speed, height, vertical_speed = self._landing_values()
        estimate_valid = bool(np.isfinite([xy_error, xy_speed, height, vertical_speed]).all())
        if self._state in (LandingState.ALIGN, LandingState.DESCEND,
                           LandingState.FINAL_DESCENT, LandingState.TOUCHDOWN):
            if not estimate_valid:
                self._condition_since = None
                if self._invalid_since is None:
                    self._invalid_since = now
                if (now - self._invalid_since).nanoseconds * 1e-9 >= self._estimate_loss_abort_s:
                    self._transition(LandingState.ABORT_CLIMB, 'landing estimate lost')
                elif self._state == LandingState.TOUCHDOWN:
                    self._transition(LandingState.FINAL_DESCENT, 'touchdown estimate lost')
                return
            self._invalid_since = None
            if xy_error > self._abort_xy_error_m:
                self._transition(LandingState.ABORT_CLIMB, 'horizontal error exceeded abort limit')
                return

        if self._state == LandingState.ACQUIRE:
            if self._condition_dwell(estimate_valid, now, self.ACQUIRE_DWELL_S):
                self._transition(LandingState.ALIGN, 'estimate stable')

        elif self._state == LandingState.ALIGN:
            aligned = (xy_error <= self._align_xy_tolerance_m
                       and xy_speed <= self._align_speed_tolerance_mps)
            if self._condition_dwell(aligned, now, self.ALIGN_DWELL_S) and self._enable_descent:
                self._transition(LandingState.DESCEND, 'horizontal alignment stable')

        elif self._state in (LandingState.DESCEND, LandingState.FINAL_DESCENT):
            final_descent = self._state == LandingState.FINAL_DESCENT
            rate = self._final_descent_rate_mps if final_descent else self._descent_rate_mps
            floor = self._touchdown_height_m if final_descent else self._final_descent_height_m
            self._descent_allowed = (xy_error <= self._descent_pause_xy_m and xy_speed <= self._descent_pause_speed_mps)
            
            if self._descent_allowed and dt > 0.0:
                previous_height = self._height_reference
                self._height_reference = min(previous_height, max(floor, previous_height - rate * dt))
                self._vertical_reference_velocity = (self._height_reference - previous_height) / dt
            if not final_descent:
                if (self._height_reference <= self._final_descent_height_m
                        and height <= (self._final_descent_height_m + self.FINAL_DESCENT_ENTRY_MARGIN_M)):
                    self._transition(LandingState.FINAL_DESCENT, 'entered final descent region')
            else:
                touchdown = (height <= self._touchdown_detection_height_m
                             and xy_error <= self._touchdown_xy_tolerance_m
                             and abs(vertical_speed) <= self._touchdown_vertical_speed_mps)
                if self._condition_dwell(touchdown, now, self.TOUCHDOWN_DWELL_S):
                    self._transition(LandingState.TOUCHDOWN, 'touchdown conditions stable')

        elif self._state == LandingState.TOUCHDOWN:
            touchdown = (height <= self._touchdown_detection_height_m
                         and xy_error <= self._touchdown_xy_tolerance_m
                         and abs(vertical_speed) <= self._touchdown_vertical_speed_mps)
            if not touchdown:
                self._transition(LandingState.FINAL_DESCENT, 'touchdown conditions lost')
            elif state_elapsed >= self.TOUCHDOWN_HOLD_S:
                self._transition(LandingState.LANDED, 'FSM touchdown hold complete')

        elif self._state == LandingState.ABORT_CLIMB:
            if ((estimate_valid and height >= self._abort_safe_height_m)
                    or state_elapsed >= self._abort_climb_duration_s):
                self._transition(LandingState.ABORT_HOLD, 'abort climb phase complete')
            else:
                self._vertical_reference_velocity = self._abort_climb_speed_mps

        elif self._state == LandingState.ABORT_HOLD:
            if state_elapsed >= self.ABORT_HOLD_DURATION_S:
                self._reset_states()
                self._transition(LandingState.IDLE, 'abort complete')

    # Landing control

    def _control_loop(self) -> None:
        now = self.now
        if self._cancel_requested:
            return
        reference_age = (now - self._last_fsm_update).nanoseconds * 1e-9
        if not 0.0 <= reference_age <= self.MAX_CONTROL_STATE_AGE_S:
            self._publish_command(np.zeros(3), now)
            return

        if self._state == LandingState.ABORT_CLIMB:
            self._control.reset()
            self._last_control_time = None
            climb_speed = min(self._abort_climb_speed_mps, self._max_up_speed_mps)
            self._publish_command(np.array([0.0, 0.0, climb_speed]), now)
            return

        if (self._state not in (LandingState.ALIGN, LandingState.DESCEND, LandingState.FINAL_DESCENT)
                or not np.isfinite(self._landing_values()).all()):
            self._publish_command(np.zeros(3), now)
            return

        try:
            transform = self._georef.lookup_transform(self.BASE_FLAT_FRAME, self.MAP_FRAME, timeout_sec=0.02)
            map_to_controller = rotation(transform.transform.rotation)
            relative_position = map_to_controller @ self._relative_position
            relative_velocity = map_to_controller @ self._relative_velocity
            pad_velocity = map_to_controller @ self._pad_velocity_map

            dt = (self._control.dt if self._last_control_time is None
                  else (now - self._last_control_time).nanoseconds * 1e-9)
            if dt <= 0.0:
                self._publish_command(np.zeros(3), now)
                return
            command = self._control.compute(
                relative_position, relative_velocity, pad_velocity,
                self._height_reference, self._vertical_reference_velocity, dt,
                max_xy_speed_mps=self._max_xy_speed_mps,
                max_down_speed_mps=self._max_down_speed_mps)
            # Recheck cancellation and estimate/reference freshness before publishing
            if self._cancel_requested:
                return
            publish_time = self.now
            reference_age = (publish_time - self._last_fsm_update).nanoseconds * 1e-9
            if (not 0.0 <= reference_age <= self.MAX_CONTROL_STATE_AGE_S
                    or not np.isfinite(self._landing_values()).all()):
                self._publish_command(np.zeros(3), publish_time)
                return
            self._last_control_time = now
            self._publish_command(command, publish_time)
        except (TransformException, ValueError) as error:
            self._node.get_logger().info(
                f'Landing control unavailable: {error}', throttle_duration_sec=1.0)
            self._publish_command(np.zeros(3), self.now)

    def _publish_status(self) -> None:
        """Publish the FSM and map-frame readings only for debug."""
        now = self.now
        stamp = self._relative_state_stamp
        age = (now - stamp).nanoseconds * 1e-9 if stamp is not None else float('inf')
        valid = bool(self._state != LandingState.IDLE and self._previous_relative_state_valid
                     and self._relative_position is not None and self._relative_velocity is not None
                     and 0.0 <= age <= self.MAX_CONTROL_STATE_AGE_S
                     and np.isfinite([self._relative_position, self._relative_velocity]).all())
        message = PadLandingStatus()
        message.header.stamp = now.to_msg()
        message.header.frame_id = self.MAP_FRAME
        message.state_name = self._state.name
        message.detail = self._state_detail
        message.estimate_valid = valid
        message.prediction_active = (self._state != LandingState.IDLE
                                     and self._relative_prediction_active)
        message.relative_position = numpy_to_vector3(self._relative_position if valid else np.full(3, np.nan))
        message.relative_velocity = numpy_to_vector3(self._relative_velocity if valid else np.full(3, np.nan))
        message.height_reference = float(self._height_reference)
        message.descent_allowed = bool(valid and not self._cancel_requested and self._descent_allowed
                                       and self._state in (LandingState.DESCEND, LandingState.FINAL_DESCENT))
        self._status_publisher.publish(message)

    def _publish_command(self, command: np.ndarray, now: Time) -> None:
        """Publish the cmd to the drone"""
        moving = bool(np.any(command))
        if not moving:
            self._control.reset()
            self._last_control_time = None
            if not self._command_active:
                return
            self._node.get_logger().info('Landing output stopped: zero command.')

        message = TwistStamped()
        message.header.stamp = now.to_msg()
        message.header.frame_id = self.BASE_FLAT_FRAME
        message.twist.linear = numpy_to_vector3(command)
        self._velocity_publisher.publish(message)
        self._command_active = moving

def main(args=None):
    
    rclpy.init(args=args)
    node = Node('PadLandingNode')
    action = PadLandingAS(node)
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown()
        action._georef.shutdown()
        action._as._server.destroy()
        node.destroy_node()
        rclpy.try_shutdown()