import rclpy
import numpy as np
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rcl_interfaces.msg import ParameterDescriptor, FloatingPointRange, SetParametersResult
from dji_msgs.msg import Links as DJILinks
from dji_msgs.msg import Topics as DJITopics

from geometry_msgs.msg import WrenchStamped, TwistStamped
from smarc_action_base.gentler_action_server import GentlerActionServer
from alars.alars_common import DroneState

from geometry_msgs.msg import Vector3Stamped

LOOP_FREQUENCY = 10  # Hz

class BalloonModeAction():
    """
    Keeps the rope vector parallel to the drone's vertical axis by moving the drone in the horizontal plane.
    """
    def __init__(self,
                 node: Node):
        self._node = node
        def string_param(name: str, default: str) -> str:
            return self._node.declare_parameter(name, default).get_parameter_value().string_value
        def double_param(name: str, default: float, min_value: float, max_value: float, description: str = '') -> float:
            descriptor = ParameterDescriptor(description=description, 
                                            read_only=False, 
                                            floating_point_range=[FloatingPointRange(from_value=min_value, to_value=max_value, step=0.00)])
            return self._node.declare_parameter(name, default, descriptor).get_parameter_value().double_value
        
        self._robot_name = string_param('robot_name', 'M350')
        self.BASE_FLAT_FRAME = self._robot_name +'/' + DJILinks.BASE_FLAT
        self._rope_force_sub = self._node.create_subscription(
            WrenchStamped, 
            DJITopics.ROPE_FORCE_ESTIMATE_TOPIC, 
            self._sub_cb, 
            10
        )
        self._rope_force_timeout = 0.5 # seconds
        self._last_sub_time = self.now
        self._drone_state = DroneState(node, self._robot_name)

        self._rope_force = np.zeros(3)
        # velocity publisher
        self._setpoint_pub = self._node.create_publisher(
            msg_type = TwistStamped,
            topic = DJITopics.VELOCITY_SETPOINT_TOPIC,
            qos_profile= 10
        )
        # control variables
        self._last_angle = None # error for the PID controller
        self._i_term = 0.0 # integral term for the PID controller
        self._min_force_magnitude = double_param('min_force_magnitude', 1.0, 0.0, 20.0, 'Minimum force magnitude to consider')
        self._min_angle_deg = double_param('min_angle_deg', 5.0, 0.0, 45.0, 'Minimum angle to consider')
        self._max_vel = double_param('max_vel', 1.0, 0.0, 5.0, 'Maximum velocity amplitude to publish')
        # PID controller gains
        self._K_p = double_param('K_p', 2.0, 0.0, 10.0, 'Proportional gain for the PID controller')
        self._K_d = double_param('K_d', 0.0, 0.0, 10.0, 'Derivative gain for the PID controller')
        self._K_i = double_param('K_i', 0.0, 0.0, 10.0, 'Integral gain for the PID controller')

        self._as = GentlerActionServer(
            node,
            "alars_balloon_mode",
            self._on_goal_received,
            self._on_cancel_received,
            self._prepare_loop,
            self._loop_inner,
            self._give_feedback,
            loop_frequency=LOOP_FREQUENCY
        )


        self._node.add_on_set_parameters_callback(self._on_parameter_set_callback)

        self._last_pubbed_vel = None


    @property
    def now(self):
        return self._node.get_clock().now()

    def _on_goal_received(self, goal_request: dict) -> tuple[bool, str]:
        self._node.get_logger().info(f"Received goal request: {goal_request}")
        return True, ''
    
    def _on_cancel_received(self) -> bool:
        self._node.get_logger().info("Received cancel request")
        return True
    
    def _prepare_loop(self) -> None:
        self._node.get_logger().info("Preparing loop for action execution")
        self._last_angle = None
        self._i_term = 0.0

    def _loop_inner(self) -> tuple[bool | None, str]:
        # project the rope force onto the horizontal plane
        force = self._rope_force
        if self.now - self._last_sub_time > rclpy.duration.Duration(seconds=self._rope_force_timeout):
                self._node.get_logger().warn("Rope force data timeout. Stopping the drone.")
                return False, 'Rope force data timeout. Stopping the drone.'
        f_xy = np.linalg.norm(force[:2])
        angle = np.arctan2(f_xy, -force[2])
        if self._last_angle is None:
            self._last_angle = angle
        min_angle_rad = np.deg2rad(self._min_angle_deg)
        if angle < min_angle_rad:
            self._i_term = 0.0
            self._last_angle = angle
            return None, ''
        if np.linalg.norm(force) < self._min_force_magnitude:
            self._i_term = 0.0
            self._last_angle = angle
            return None, ''
        dt = 1/LOOP_FREQUENCY
        error = angle - min_angle_rad
        self._i_term += self._K_i * error * dt
        amplitude = self._K_p * error + self._K_d * (angle - self._last_angle) / dt + self._i_term
        saturated = np.clip(amplitude, -self._max_vel, self._max_vel) # limit the amplitude to max_vel
        if self._K_i > 0.0 and saturated != amplitude:
            self._i_term -= (amplitude - saturated) * dt # anti-windup
            self._i_term = max(self._i_term, 0.0) # avoid negative integral
        # create a velocity vector in the direction of the rope
        self._last_angle = angle
        vel = saturated * force[:2] / f_xy if f_xy > 1e-6 else np.zeros(2)
        self._publish_velocity(vel[0], vel[1])
        self._last_pubbed_vel = vel
        return None, ''
    
    def _give_feedback(self) -> str:
        feedback = f"Pubbing: {self._last_pubbed_vel} m/s."
        self._node.get_logger().info(feedback)
        self._last_pubbed_vel = None
        # reset the last pubbed vel, so if its not pubbed, it says none later
        return feedback

    def _publish_velocity(self, vel_x, vel_y):
        msg = TwistStamped()
        msg.header.frame_id = self.BASE_FLAT_FRAME
        msg.header.stamp = self.now.to_msg()
        msg.twist.linear.x = float(vel_x)
        msg.twist.linear.y = float(vel_y)
        self._setpoint_pub.publish(msg)

    def _sub_cb(self, msg: WrenchStamped) -> None:
        transformed = self._force_to_base_flat(msg)
        if transformed is None:
            return
        self._rope_force = np.array([transformed.vector.x, transformed.vector.y, transformed.vector.z])
        self._last_sub_time = self.now

    def _force_to_base_flat(self, force: WrenchStamped):
        force_vector = Vector3Stamped()
        force_vector.header.stamp = force.header.stamp
        force_vector.header.frame_id = force.header.frame_id
        force_vector.vector.x = force.wrench.force.x
        force_vector.vector.y = force.wrench.force.y
        force_vector.vector.z = force.wrench.force.z
        res = self._drone_state.vector_stamped_in_base_flat(force_vector)
        return res

    def _on_parameter_set_callback(self, params):
        for param in params:
            if param.name == 'min_force_magnitude':
                self._min_force_magnitude = param.value
            elif param.name == 'min_angle_deg':
                self._min_angle_deg = param.value
            elif param.name == 'max_vel':
                self._max_vel = param.value
            elif param.name == 'K_p':
                self._K_p = param.value
            elif param.name == 'K_d':
                self._K_d = param.value
            elif param.name == 'K_i':
                self._K_i = param.value
        self._node.get_logger().info(f"Parameters updated.")
        return SetParametersResult(successful=True)



def main():
    rclpy.init()
    node = Node("alars_balloon_mode_action_server")
    
    BalloonModeAction(node)

    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        node.get_logger().info("Shutting down alars_balloon_mode_action_server")
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown()
