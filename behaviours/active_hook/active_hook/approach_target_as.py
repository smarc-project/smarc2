#!/usr/bin/python

import math
from collections import namedtuple

import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.time import Time

from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from sensor_msgs.msg import CameraInfo
from yolo_msgs.msg import DetectionArray, BoundingBox2D
from transforms3d.euler import quat2euler

from smarc_action_base.gentler_action_server import GentlerActionServer
from active_hook_msgs.msg import Topics as ActiveHookTopics
from dji_msgs.msg import Topics as DjiTopics

_Attitude = namedtuple("_Attitude", ["x", "y", "z"])   # roll, pitch, yaw in degrees


class ApproachTargetAction():
    def __init__(self, node: Node):
        self._node = node

        def param_double(n: str, default:float):
            return self._node.declare_parameter(n, default).get_parameter_value().double_value
        def param_str(n: str, default:str):
            return self._node.declare_parameter(n, default).get_parameter_value().string_value

        self._default_target_class:str = param_str("target_class", "sam")
        self._detection_min_score:float = param_double("detection_min_score", 0.5)

        # fallback until camera_info arrives
        self._image_width:float = param_double("image_width", 640.0)
        self._image_height:float = param_double("image_height", 480.0)

        self._yaw_kp:float = param_double("yaw_kp", 1.5)
        self._pitch_kp:float = param_double("pitch_kp", 1.0)
        self._roll_kp:float = param_double("roll_kp", 0.06)
        self._forward_kp:float = param_double("forward_kp", 2.0)

        self._max_roll_cmd:float = param_double("max_roll_cmd", 1.0)
        self._max_forward_cmd:float = param_double("max_forward_cmd", 0.85)
        self._target_bbox_width:float = param_double("target_bbox_width", 550.0)

        self._default_lost_timeout:float = param_double("lost_timeout", 3.0)
        self._default_timeout:float = param_double("timeout", 120.0)

        loop_freq:float = 20.0

        self._node.create_subscription(
            DetectionArray, 
            DjiTopics.YOLO_DETECTIONS, 
            self._detection_callback, 
            10
        )
        self._node.create_subscription(
            CameraInfo, 
            ActiveHookTopics.CAMERA_INFO_TOPIC, 
            self._camera_info_callback, 
            10
        )
        self._node.create_subscription(
            Odometry, 
            ActiveHookTopics.ODOM_TOPIC, 
            self._odom_callback, 
            10
        )

        self._cmd_vel_pub = self._node.create_publisher(
            Twist, 
            ActiveHookTopics.AUTONOMY_CMD_VEL_TOPIC, 
            10
        )

        # goal params (can be overridden per-goal, see _on_goal_received)
        self._target_class:str = self._default_target_class
        self._lost_timeout:float = self._default_lost_timeout
        self._timeout:float = self._default_timeout

        self._start_time:Time|None = None
        self._latest_bbox:BoundingBox2D|None = None
        self._last_seen_time:Time|None = None
        self._latest_attitude: _Attitude | None = None


        self._action_server = GentlerActionServer(
            node, 
            "hugger_approach_target",
            self._on_goal_received,
            self._on_cancel_received,
            self._prepare_loop, 
            self._loop_inner, 
            self._give_feedback,
            loop_frequency=loop_freq,
        )

    @property
    def now(self) -> Time:
        return self._node.get_clock().now()

    def _detection_callback(self, msg: DetectionArray) -> None:
        candidates = [
            det for det in msg.detections
            if det.class_name == self._target_class and det.score >= self._detection_min_score
        ]
        if not candidates:
            return

        best = max(candidates, key=lambda det: det.score)
        self._latest_bbox = best.bbox
        self._last_seen_time = self.now

    def _odom_callback(self, msg: Odometry) -> None:
        q = msg.pose.pose.orientation
        roll, pitch, yaw = quat2euler([q.w, q.x, q.y, q.z], axes='sxyz')
        self._latest_attitude = _Attitude(
            x=math.degrees(roll), y=math.degrees(pitch), z=math.degrees(yaw)
        )

    def _camera_info_callback(self, msg: CameraInfo) -> None:
        self._image_width = float(msg.width)
        self._image_height = float(msg.height)

    def _on_goal_received(self, goal_request: dict) -> bool:
        self._target_class = str(goal_request.get('target_class', self._default_target_class))
        self._lost_timeout = float(goal_request.get('lost_timeout', self._default_lost_timeout))
        self._timeout = float(goal_request.get('timeout', self._default_timeout))

        if self._latest_bbox is None:
            self._node.get_logger().error(
                f"No recent '{self._target_class}' detection yet, rejecting goal"
            )
            return False

        return True

    def _on_cancel_received(self) -> bool:
        self._cmd_vel_pub.publish(Twist())
        return True

    def _prepare_loop(self) -> None:
        self._start_time = self.now

    def _loop_inner(self) -> bool | None:
        now = self.now
        elapsed = (now - self._start_time).nanoseconds / 1e9
        if elapsed >= self._timeout:
            self._node.get_logger().error(f"Approach timed out after {elapsed:.1f}s.")
            self._cmd_vel_pub.publish(Twist())
            return False

        if self._last_seen_time is None:
            self._node.get_logger().error(f"Havent seen '{self._target_class}' yet -- giving up.")
            return False
        
        since_seen = (now - self._last_seen_time).nanoseconds / 1e9
        if since_seen >= self._lost_timeout:
            self._node.get_logger().error(f"Lost '{self._target_class}' for {since_seen:.1f}s -- giving up.")
            self._cmd_vel_pub.publish(Twist())
            return False

        if self._latest_bbox is None:
            # still waiting on a freshly (re)subscribed detection_topic
            self._cmd_vel_pub.publish(Twist())
            return None

        bbox = self._latest_bbox

        if bbox.size.x >= self._target_bbox_width:
            self._node.get_logger().info(f"Close enough to '{self._target_class}' -- stopping.")
            self._cmd_vel_pub.publish(Twist())
            return True

        size_error = self._target_bbox_width - bbox.size.x
        normalized_size_error = max(0.0, min(1.0, size_error / self._target_bbox_width))
        forward_cmd = max(0.0, min(self._max_forward_cmd, self._forward_kp * normalized_size_error))

        error_x = bbox.center.position.x - self._image_width / 2.0
        error_y = bbox.center.position.y - self._image_height / 2.0

        yaw_cmd = self._yaw_kp * (error_x / (self._image_width / 2.0))
        pitch_cmd = self._pitch_kp * (error_y / (self._image_height / 2.0))

        if self._latest_attitude is not None:
            current_roll = self._latest_attitude.x
            roll_error = ((0.0 - current_roll + 180.0) % 360.0) - 180.0
            roll_cmd = max(-self._max_roll_cmd, min(self._max_roll_cmd, -self._roll_kp * roll_error))
        else:
            roll_cmd = 0.0

        twist = Twist()
        twist.linear.x = forward_cmd
        twist.angular.x = roll_cmd
        twist.angular.y = pitch_cmd
        twist.angular.z = yaw_cmd
        self._cmd_vel_pub.publish(twist)

        return None

    def _give_feedback(self) -> str:
        if self._latest_bbox is None:
            return "no detection yet"
        roll_str = f"{self._latest_attitude.x:.0f}" if self._latest_attitude is not None else "?"
        return (
            f"roll {roll_str} | "
            f"bbox_center=({self._latest_bbox.center.position.x:.0f},{self._latest_bbox.center.position.y:.0f}) "
            f"bbox_width={self._latest_bbox.size.x:.0f}/{self._target_bbox_width:.0f}"
        )


def main():
    rclpy.init()
    node = Node("approaching_sam_action_server")
    ApproachTargetAction(node)

    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
