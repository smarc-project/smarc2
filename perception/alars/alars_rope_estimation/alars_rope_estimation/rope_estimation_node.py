from collections import deque
from geometry_msgs.msg import WrenchStamped, Vector3Stamped
import numpy as np
from numpy.typing import NDArray
import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from rcl_interfaces.msg import ParameterDescriptor, FloatingPointRange
from std_msgs.msg import Float32
from tf2_geometry_msgs import do_transform_vector3

from smarc_action_base.gentler_service_server import GentlerServiceServer

from dji_msgs.msg import Topics as DJITopics
from dji_msgs.msg import Links  as DJILinks
from smarc_georef_cpp import GeorefUtils, TransformException

NUM_LOAD_CELLS: int = 3

assert NUM_LOAD_CELLS in (3,4)

class RopeEstimationNode(Node):
    """
    ROS2 Node for estimating rope direction and force from 3/4 load cells.

    This node subscribes to load cell topics, infers their geometry from TF,
    and publishes the estimated rope force/direction.
    """
    def __init__(self) -> None:
        super().__init__('rope_estimation_node')
        def double_param(name: str, default: float, min_value: float, max_value: float, description: str = '') -> float:
            descriptor = ParameterDescriptor(description=description, 
                                            read_only=False, 
                                            floating_point_range=[FloatingPointRange(from_value=min_value, to_value=max_value, step=0.00)])
            return self.declare_parameter(name, default, descriptor).get_parameter_value().double_value
                
        # PARAMETERS
        self.rope_lever_arm = double_param("rope_lever_arm", 0.05, 0.0, 1.0, "Lever arm of the rope w.r.t. the load cells (m).")
        self.sub_timeout = double_param("topics.sub_timeout", 0.5, 0.0, 5.0, "Timeout (s) for the load cell topics.")
        self.publish_rate = double_param("topics.publish_rate", 10.0, 1.0, 60.0, "Publishing rate (Hz) for the rope estimate.")
        self.calibration_window_s = double_param("calibration_window_s", 0.5, 0.1, 10.0, "Time window for collecting calibration samples.")
        self.calibration_max_angle_deg = double_param("calibration_max_angle_deg", 30.0, 0.1, 90.0, "Maximum allowed angle (degrees) for the calibration.")
        
        self.logger_info_enable = self.declare_parameter("logger_info.enable", True).get_parameter_value().bool_value

        # tf
        ns = self.get_namespace().strip("/")
        lc_links = [DJILinks.LOAD_CELL_11_LINK, DJILinks.LOAD_CELL_12_LINK, DJILinks.LOAD_CELL_71_LINK, DJILinks.LOAD_CELL_72_LINK]
        self.frame_lcs = [f"{ns}/{lc_links[i]}" for i in range(NUM_LOAD_CELLS)]
        self.frame_rope = f"{ns}/{DJILinks.ROPE_BASE_LINK}" # the rope pivot
        self.frame_base_flat = f"{ns}/{DJILinks.BASE_FLAT}"

        self.georef = GeorefUtils(node=self)

        self.lc_readings = np.zeros(NUM_LOAD_CELLS) # load cell readings in kg
        self.readings_timestamps = np.zeros(NUM_LOAD_CELLS) # timestamps of the load cell readings

        # subscribers
        load_cell_topics = [DJITopics.LOAD_CELL_11_WEIGHT_TOPIC, DJITopics.LOAD_CELL_12_WEIGHT_TOPIC, DJITopics.LOAD_CELL_71_WEIGHT_TOPIC, DJITopics.LOAD_CELL_72_WEIGHT_TOPIC]
        self.lc_subs = [
            self.create_subscription(Float32, load_cell_topics[i], lambda msg, idx=i: self.load_cell_cb(msg, idx), 10)
            for i in range(NUM_LOAD_CELLS)
        ]
        # publishers
        self.force_pub = self.create_publisher(WrenchStamped, DJITopics.ROPE_FORCE_ESTIMATE_TOPIC, 10)

        # calibration service
        self.calibration_service = GentlerServiceServer(
            node=self,
            service_name="rope_estimation_node/calibrate_rope_estimation",
            on_set_received=self.calibration_service_cb
        )
        # calibration variables
        self.calibration_rotation_matrix : NDArray[np.float64] = np.eye(3)
        self.raw_forces_queue = deque(maxlen=int(self.calibration_window_s*self.publish_rate))

        self.equation_matrix : NDArray[np.float64] | None = None

        self.create_timer(1.0 / self.publish_rate, self.publish_rope_estimation)

        self.log_info("Rope Estimation node initialized.")

    def build_equation_matrix(self) -> NDArray[np.float64] | None:
        """
        Build the equation matrix from the load cell transforms.
        The matrix is used to solve for the rope force vector via force and torque balance equations.
        """
        transforms = []
        try:
            for i in range(NUM_LOAD_CELLS):
                transforms.append(self.georef.lookup_transform(self.frame_rope, self.frame_lcs[i]))
        except TransformException as e:
            self.log_info(f"Error looking up transforms: {e}")
            return None

        # Extract positions
        equation_matrix = np.ones((3,NUM_LOAD_CELLS)) # 3 equations:
        # force balance: sum(F_i) = -F_z
        # torque balance 1: sum(y_i * F_i) = - ROPE_LEVER_ARM * F_y
        # torque balance 2: sum(x_i * F_i) = - ROPE_LEVER_ARM * F_x
        for i in range(NUM_LOAD_CELLS):
            equation_matrix[1,i] = transforms[i].transform.translation.y
            equation_matrix[2,i] = transforms[i].transform.translation.x
        # check if the matrix is full rank
        if (np.linalg.matrix_rank(equation_matrix) < 3):
            self.get_logger().error("[RopeEstimationNode] The load cells are collinear!")
            return None
        return equation_matrix

    def publish_rope_estimation(self) -> None:
        if self.equation_matrix is None:
            self.equation_matrix = self.build_equation_matrix()
            if self.equation_matrix is None:
                self.get_logger().warn("Equation matrix was none!")
                return
        # Check if the readings are recent enough
        current_time = self.get_clock().now().nanoseconds / 1e9
        time_diffs = current_time - self.readings_timestamps
        if np.any(time_diffs > self.sub_timeout):
            self.get_logger().warn(f"Load cell readings are too old ({time_diffs}), skipping estimation.", throttle_duration_sec=2.0)
            self.raw_forces_queue.clear()
            return
        # right hand side of the equation:
        force_vector = np.zeros(3)
        b = self.equation_matrix @ self.lc_readings*9.81
        force_vector[2] = -b[0]
        force_vector[1] = -b[1] / self.rope_lever_arm
        force_vector[0] = -b[2] / self.rope_lever_arm
        self.raw_forces_queue.append(force_vector)
        self.publish_force(self.calibration_rotation_matrix @ force_vector)
        self.log_info(f"Estimated rope force: {self.calibration_rotation_matrix @ force_vector}")
        

    def publish_force(self, force: NDArray[np.float64]) -> None:
        """
        Publishes the estimated rope force as a WrenchStamped message.
        """
        msg = WrenchStamped()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = self.frame_rope
        msg.wrench.force.x = force[0]
        msg.wrench.force.y = force[1]
        msg.wrench.force.z = force[2]
        self.force_pub.publish(msg)

    def load_cell_cb(self, msg: Float32, idx: int) -> None:
        self.lc_readings[idx] = msg.data
        self.readings_timestamps[idx] = self.get_clock().now().nanoseconds / 1e9

    def log_info(self, msg: str) -> None:
        if self.logger_info_enable:
            self.get_logger().info(msg)

    def calibration_service_cb(self, params: dict) -> tuple[bool, str]:
        if len(self.raw_forces_queue) < self.raw_forces_queue.maxlen:
            return False, 'Not enough force samples.'
        mean_force = np.mean(self.raw_forces_queue, axis=0)
        # get down direction
        down_vector_flat = Vector3Stamped()
        down_vector_flat.vector.z = -1.0
        try:
            tf = self.georef.lookup_transform(self.frame_rope, self.frame_base_flat)
        except TransformException as e:
            return False, f'Error while looking up transform: {e}'
        d = do_transform_vector3(down_vector_flat, tf)
        down_vector = np.array([d.vector.x, d.vector.y, d.vector.z])
        angle = np.rad2deg(np.arccos(np.clip(np.dot(mean_force, down_vector) / (np.linalg.norm(mean_force) * np.linalg.norm(down_vector)), -1.0, 1.0)))
        if angle > self.calibration_max_angle_deg:
            return False, f'Current rope direction is too far from down direction ({angle:.2f} deg).'
        self.calibration_rotation_matrix = self.calculate_rotation(mean_force, down_vector) # make new direction 'point down'
        self.log_info(f"Calibration done. Mean force: {mean_force}, down vector: {down_vector}, rotation matrix: {self.calibration_rotation_matrix}")
        return True, ''

    def calculate_rotation(self, u: NDArray[np.float64], v: NDArray[np.float64]) ->  NDArray[np.float64]:
        """
        Calculates the rotation matrix between vectors u and v using Rodrigues' rotation formula such that v = Ru.
        """
        u = u/np.linalg.norm(u)
        v = v/np.linalg.norm(v)
        k = np.cross(u, v)
        c = np.dot(u, v)
        K = np.array([[0, -k[2], k[1]], 
                      [k[2], 0, -k[0]], 
                      [-k[1], k[0], 0]])
        return np.eye(3) + K + K@K/(1+c)

def main():
    rclpy.init()
    node = RopeEstimationNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()