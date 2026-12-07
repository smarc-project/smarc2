#!/usr/bin/python
"""
search_target: spiral search for the target.

Climbs to pitch_start, then spirals: constant yaw spin while pitch sweeps
from pitch_start to pitch_end. Roll is held at 0 the whole time, since
pitch+yaw together drag roll along otherwise.

Yaw is just a constant rate, no closed-loop tracking. 

Pitch's progress is tied to how much yaw has actually turned (num_turns)

Stops when YOLO sees the target class confidently enough
(detection_confirm_count frames in a row above detection_min_score).
"""

import math
from collections import namedtuple

import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.time import Time

from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from yolo_msgs.msg import DetectionArray
from transforms3d.euler import quat2euler

from smarc_action_base.gentler_action_server import GentlerActionServer
from active_hook_msgs.msg import Topics as ActiveHookTopics
from dji_msgs.msg import Topics as DjiTopics

_Attitude = namedtuple("_Attitude", ["x", "y", "z"])   # roll, pitch, yaw in degrees


class SearchTargetAction():
    def __init__(self, node: Node):
        self._node = node

        def param_double(n: str, default:float):
            return self._node.declare_parameter(n, default).get_parameter_value().double_value
        def param_str(n: str, default:str):
            return self._node.declare_parameter(n, default).get_parameter_value().string_value

        # IMU reports pitch inverted: negative = up, positive = down.
        self._pitch_start: float = param_double("pitch_start", -50.0)   # up
        self._pitch_end: float = param_double("pitch_end", 50.0)      # down
        self._pitch_settle_tolerance: float = param_double("pitch_settle_tolerance", 5.0)

        self._default_num_turns: float = param_double("num_turns", 2.0)   # yaw turns for one full pitch_start->pitch_end sweep

        self._pitch_kp: float = param_double("pitch_kp", 0.1)
        self._roll_kp: float = param_double("roll_kp", 0.06)
        self._max_pitch_cmd: float = param_double("max_pitch_cmd", 0.5)
        self._max_roll_cmd: float = param_double("max_roll_cmd", 1.0)

        self._yaw_rate: float = param_double("yaw_rate", 0.7)

        self._default_timeout: float = param_double("timeout", 120.0)   # safety cutoff, seconds

        self._default_target_class: str = param_str("target_class", "sam")
        self._detection_min_score: float = param_double("detection_min_score", 0.5)
        self._detection_confirm_count: float = param_double("detection_confirm_count", 3)

        self._loop_frequency: float = 20.0

        self._latest_attitude: _Attitude | None = None
        self._node.create_subscription(
            Odometry, 
            ActiveHookTopics.ODOM_TOPIC, 
            self._odom_callback, 
            10
        )

        self._node.create_subscription(
            DetectionArray, 
            DjiTopics.YOLO_DETECTIONS, 
            self._detection_callback, 
            10
        )

        self._cmd_vel_pub = self._node.create_publisher(
            Twist, 
            ActiveHookTopics.AUTONOMY_CMD_VEL_TOPIC, 
            10
        )

        # goal params 
        self._target_class = self._default_target_class
        self._timeout = self._default_timeout
        self._num_turns = self._default_num_turns

        self._start_time: Time | None = None
        self._climbed: bool = False

        self._prev_raw_yaw: float | None = None
        self._yaw_accum: float = 0.0

        self._confirm_streak: int = 0
        self._target_confirmed: bool = False

        self._last_pitch_target: float = 0.0

        self._action_server = GentlerActionServer(
            node, "hugger_search_target",
            self._on_goal_received,
            self._on_cancel_received,
            self._prepare_loop,
            self._loop_inner,
            self._give_feedback,
            loop_frequency=self._loop_frequency,
        )

    def _odom_callback(self, msg: Odometry) -> None:
        q = msg.pose.pose.orientation
        roll, pitch, yaw = quat2euler([q.w, q.x, q.y, q.z], axes='sxyz')
        self._latest_attitude = _Attitude(
            x=math.degrees(roll), y=math.degrees(pitch), z=math.degrees(yaw)
        )

    def _detection_callback(self, msg: DetectionArray) -> None:
        seen_this_frame = any(
            det.class_name == self._target_class and det.score >= self._detection_min_score
            for det in msg.detections
        )

        if seen_this_frame:
            self._confirm_streak += 1
        else:
            self._confirm_streak = 0

        if self._confirm_streak >= self._detection_confirm_count:
            self._target_confirmed = True

    def _on_goal_received(self, goal_request: dict) -> bool:
        if self._latest_attitude is None:
            self._node.get_logger().error("No attitude data received yet, rejecting goal")
            return False

        self._target_class = str(goal_request.get('target_class', self._default_target_class))
        self._timeout = float(goal_request.get('timeout', self._default_timeout))
        self._num_turns = float(goal_request.get('num_turns', self._default_num_turns))
        return True

    def _on_cancel_received(self) -> bool:
        self._cmd_vel_pub.publish(Twist())
        return True

    def _prepare_loop(self) -> None:
        self._start_time = self._node.get_clock().now()
        self._climbed = False
        self._prev_raw_yaw = None
        self._yaw_accum = 0.0
        self._confirm_streak = 0
        self._target_confirmed = False

    def _loop_inner(self) -> bool | None:
        if self._latest_attitude is None:
            return None

        elapsed = (self._node.get_clock().now() - self._start_time).nanoseconds / 1e9
        if elapsed >= self._timeout:
            self._node.get_logger().error(
                f"Search timed out after {elapsed:.1f}s without a confirmed "
                f"'{self._target_class}' detection."
            )
            self._cmd_vel_pub.publish(Twist())
            return False

        if self._target_confirmed:
            self._node.get_logger().info(
                f"'{self._target_class}' confirmed ({self._detection_confirm_count} "
                f"consecutive frames) -- ending search."
            )
            self._cmd_vel_pub.publish(Twist())
            return True

        current_roll = self._latest_attitude.x
        current_pitch = self._latest_attitude.y
        current_yaw = self._latest_attitude.z   # sensor only ever reports (-180, 180]

        # roll target is always 0, active in both phases
        roll_error = ((0.0 - current_roll + 180.0) % 360.0) - 180.0
        roll_cmd = max(-self._max_roll_cmd, min(self._max_roll_cmd, -self._roll_kp * roll_error))

        if not self._climbed:
            # phase 1: get pitch to pitch_start, yaw stays put
            pitch_error = self._pitch_start - current_pitch
            pitch_cmd = max(-self._max_pitch_cmd, min(self._max_pitch_cmd, self._pitch_kp * pitch_error))
            yaw_cmd = 0.0

            self._last_pitch_target = self._pitch_start

            if abs(current_pitch - self._pitch_start) < self._pitch_settle_tolerance:
                self._climbed = True
                self._prev_raw_yaw = current_yaw
                self._yaw_accum = 0.0
        else:
            # phase 2: spiral
            yaw_cmd = self._yaw_rate

            delta = current_yaw - self._prev_raw_yaw
            if delta > 180.0:
                delta -= 360.0
            elif delta < -180.0:
                delta += 360.0
            self._yaw_accum += delta
            self._prev_raw_yaw = current_yaw

            progress = min(1.0, abs(self._yaw_accum) / (self._num_turns * 360.0))
            pitch_target = self._pitch_start + (self._pitch_end - self._pitch_start) * progress

            self._last_pitch_target = pitch_target

            pitch_error = pitch_target - current_pitch
            pitch_cmd = max(-self._max_pitch_cmd, min(self._max_pitch_cmd, self._pitch_kp * pitch_error))

        twist = Twist()
        twist.angular.x = roll_cmd
        twist.angular.y = pitch_cmd
        twist.angular.z = yaw_cmd
        self._cmd_vel_pub.publish(twist)

        return None

    def _give_feedback(self) -> str:
        if self._latest_attitude is None:
            return "no attitude data yet!"
        phase = "spiral" if self._climbed else "climbing to start"
        return (
            f"[{phase}] roll {self._latest_attitude.x:.0f} | "
            f"pitch {self._latest_attitude.y:.0f}->{self._last_pitch_target:.0f} | "
            f"yaw {self._latest_attitude.z:.0f} (spun {abs(self._yaw_accum):.0f} deg so far) | "
            f"detection streak {self._confirm_streak}/{self._detection_confirm_count}"
        )


def main():
    rclpy.init()
    node = Node("hugger_search_target_as")
    SearchTargetAction(node)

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
