"""The ``waraps_officer`` node: ROS topics in and out of ``WarapsOfficer``.

Nothing here decides anything. Each subscription hands its message to the
officer, and each output the officer has is a publisher here.
"""

import json

import rclpy
from rclpy.node import Node
from smarc_action_base.gentler_action_client import GentlerActionClient
from smarc_action_base.gentler_service_client import GentlerServiceClient, ServiceClientState
from smarc_msgs.msg import Topics
from std_msgs.msg import Empty, Int8, String

from waraps_officer.replies import dumps
from waraps_officer.officer import WarapsOfficer
from waraps_officer.services import CancelCall, ServiceAnswer, ServiceCaller, WarapsServices


class Ros2WarapsOfficer:
    def __init__(self, node: Node) -> None:
        robot_name = node.declare_parameter('robot_name', '').get_parameter_value().string_value
        if not robot_name:
            raise ValueError('robot_name parameter is required')
        pulse_rate = node.declare_parameter('pulse_rate', 1.0).get_parameter_value().double_value
        liveliness_s = node.declare_parameter('task_liveliness_timeout', 10.0).get_parameter_value().double_value
        health_timeout_s = node.declare_parameter('health_timeout_s', 10.0).get_parameter_value().double_value
        tick_rate = node.declare_parameter('tick_rate', 10.0).get_parameter_value().double_value
        answer_timeout_s = node.declare_parameter('service_answer_timeout_s', 5.0).get_parameter_value().double_value
        self._node = node
        self._service_slots: list[_ServiceSlot] = []

        self._direct_info_pub = node.create_publisher(String, Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC, 10)
        self._tst_info_pub = node.create_publisher(String, Topics.WARA_PS_TST_EXEC_INFO_TOPIC, 10)
        self._exec_response_pub = node.create_publisher(String, Topics.WARA_PS_EXEC_RESPONSE_TOPIC, 10)
        self._exec_feedback_pub = node.create_publisher(String, Topics.WARA_PS_EXEC_FEEDBACK_TOPIC, 10)
        self._tst_response_pub = node.create_publisher(String, Topics.WARA_PS_TST_RESPONSE_TOPIC, 10)
        self._tst_feedback_pub = node.create_publisher(String, Topics.WARA_PS_TST_FEEDBACK_TOPIC, 10)
        self._executing_tasks_pub = node.create_publisher(String, Topics.WARA_PS_SENSOR_EXECUTING_TASKS_TOPIC, 10)
        self._abort_pub = node.create_publisher(Empty, Topics.ABORT_TOPIC, 10)
        self._health_pub = node.create_publisher(Int8, Topics.OFFICER_HEALTH_TOPIC, 10)
        self._srv_info_pub = node.create_publisher(String, Topics.WARA_PS_SRV_EXECUTION_INFO_TOPIC, 10)
        self._srv_response_pub = node.create_publisher(String, Topics.WARA_PS_SRV_RESPONSE_TOPIC, 10)
        self._srv_feedback_pub = node.create_publisher(String, Topics.WARA_PS_SRV_FEEDBACK_TOPIC, 10)
        self._executing_services_pub = node.create_publisher(String, Topics.WARA_PS_SENSOR_EXECUTING_SERVICES_TOPIC, 10)

        self._officer = WarapsOfficer(
            client_factory=lambda ros_name: GentlerActionClient(node, ros_name),
            name=robot_name,
            rate_hz=pulse_rate,
            liveliness_s=liveliness_s,
            health_timeout_s=health_timeout_s,
            publish_abort=lambda: self._abort_pub.publish(Empty()),
            publish_health=lambda level: self._health_pub.publish(Int8(data=level)),
            publish_exec_response=lambda payload: self._exec_response_pub.publish(String(data=dumps(payload))),
            publish_tst_response=lambda payload: self._tst_response_pub.publish(String(data=dumps(payload))),
            publish_exec_feedback=lambda payload: self._exec_feedback_pub.publish(String(data=dumps(payload))),
            publish_tst_feedback=lambda payload: self._tst_feedback_pub.publish(String(data=dumps(payload))),
            publish_direct_execution_info=lambda payload: self._direct_info_pub.publish(String(data=dumps(payload))),
            publish_tst_execution_info=lambda payload: self._tst_info_pub.publish(String(data=dumps(payload))),
            publish_executing_tasks=lambda payload: self._executing_tasks_pub.publish(String(data=dumps(payload))),
        )

        officer = self._officer
        self._services = WarapsServices(
            caller_factory=self._service_caller,
            agent_uuid=lambda: officer.agent_uuid,
            name=robot_name,
            rate_hz=pulse_rate,
            liveliness_s=liveliness_s,
            answer_timeout_s=answer_timeout_s,
            publish_response=lambda payload: self._srv_response_pub.publish(String(data=dumps(payload))),
            publish_feedback=lambda payload: self._srv_feedback_pub.publish(String(data=dumps(payload))),
            publish_execution_info=lambda payload: self._srv_info_pub.publish(String(data=dumps(payload))),
            # Names, not rows. dumps() calls .document() on each row and would crash on a str.
            publish_executing=lambda names: self._executing_services_pub.publish(String(data=json.dumps(names))),
        )
        services = self._services
        node.create_subscription(
            String,
            Topics.WARA_PS_EXEC_COMMAND_TOPIC,
            lambda msg: officer.handle_exec_command(msg.data, self._now_s()),
            10,
        )
        node.create_subscription(
            String,
            Topics.WARA_PS_TST_COMMAND_TOPIC,
            lambda msg: officer.handle_tst_command(msg.data, self._now_s()),
            10,
        )
        node.create_subscription(
            String,
            Topics.WARA_PS_ABORT_TOPIC,
            lambda msg: officer.abort_all(self._now_s()),
            10,
        )
        node.create_subscription(
            String,
            Topics.WARA_PS_ACTION_SERVER_HB_TOPIC,
            lambda msg: officer.track_action_server(msg.data, self._now_s()),
            10,
        )
        node.create_subscription(
            Int8,
            Topics.VEHICLE_HEALTH_TOPIC,
            lambda msg: officer.update_vehicle_health(msg.data, self._now_s()),
            10,
        )
        node.create_subscription(
            String,
            Topics.WARA_PS_SERVICE_HB_TOPIC,
            lambda msg: services.track_service(msg.data, self._now_s()),
            10,
        )
        node.create_subscription(
            String,
            Topics.WARA_PS_SERVICE_RUNNING_HB_TOPIC,
            lambda msg: services.track_running_service(msg.data, self._now_s()),
            10,
        )
        node.create_subscription(
            String,
            Topics.WARA_PS_SERVICE_FEEDBACK_TOPIC,
            lambda msg: services.forward_feedback(msg.data),
            10,
        )
        node.create_subscription(
            String,
            Topics.WARA_PS_SRV_COMMAND_TOPIC,
            lambda msg: services.handle_command(msg.data, self._now_s()),
            10,
        )
        self._level1_sub = node.create_subscription(
            String,
            Topics.WARA_PS_HEARTBEAT_TOPIC,
            self._learn_agent_uuid_once,
            10,
        )
        node.create_timer(1.0 / pulse_rate, self._pulse)
        node.create_timer(1.0 / tick_rate, self._tick)
        node.get_logger().info(f"waraps_officer '{robot_name}', pulse {pulse_rate} Hz")

    def _now_s(self) -> float:
        return self._node.get_clock().now().nanoseconds * 1e-9

    def _pulse(self) -> None:
        now_s = self._now_s()
        self._officer.publish_status(now_s)
        self._services.publish_status(now_s)

    def _tick(self) -> None:
        for slot in self._service_slots:
            slot.poll()
        now_s = self._now_s()
        self._officer.advance_tasks(now_s)
        self._services.reply_to_calls(now_s)
        # After the timeouts have dropped their calls. A send before that runs a command already failed.
        for slot in self._service_slots:
            slot.send_waiting()

    def _service_caller(self, ros_name: str) -> ServiceCaller:
        """One GentlerServiceClient for this service. The tick reads the reply."""
        slot = _ServiceSlot(self._node, ros_name)
        self._service_slots.append(slot)
        return slot.call

    def _learn_agent_uuid_once(self, msg: String) -> None:
        """The agent uuid never changes, so stop listening once the officer has it."""
        if self._officer.learn_agent_uuid(msg.data) and self._level1_sub is not None:
            self._node.destroy_subscription(self._level1_sub)
            self._level1_sub = None


class _ServiceSlot:
    """Calls to one service, one at a time. A second command waits until the reply is in."""

    def __init__(self, node: Node, ros_name: str) -> None:
        self._client = GentlerServiceClient(node, ros_name)
        self._waiting: list[tuple[str, dict, ServiceAnswer]] = []
        self._on_answer: ServiceAnswer | None = None

    def call(self, task_uuid: str, params: str, on_answer: ServiceAnswer) -> CancelCall:
        item = (task_uuid, json.loads(params), on_answer)
        self._waiting.append(item)
        self._send_next()

        def cancel() -> None:
            if item in self._waiting:
                self._waiting.remove(item)
                return
            # Already sent. Ignore the late reply. The next tick sends whatever is still queued.
            if self._on_answer is on_answer:
                self._on_answer = None
                self._client.get_ready()

        return cancel

    def poll(self) -> None:
        """Take a reply that is in. The tick sends the next call after the timeouts have been walked."""
        report = self._client.poll()
        if report.answered and self._on_answer is not None:
            answer = self._on_answer
            self._on_answer = None
            self._client.get_ready()
            answer(report.accepted, report.failure_reason)

    def send_waiting(self) -> None:
        self._send_next()

    def _send_next(self) -> None:
        if self._on_answer is not None or not self._waiting:
            return
        # The client starts disconnected. A service that has not shown up yet stays queued,
        # and the officer's answer timeout fails it.
        if self._client.state is ServiceClientState.DISCONNECTED and not self._client.server_alive(timeout_s=0.0):
            return
        if self._client.state is not ServiceClientState.READY:
            return
        task_uuid, params, on_answer = self._waiting.pop(0)
        if not self._client.call(params, task_uuid=task_uuid):
            self._waiting.insert(0, (task_uuid, params, on_answer))
            return
        self._on_answer = on_answer


def main(args: list[str] | None = None) -> None:
    rclpy.init(args=args)
    node = Node('waraps_officer')
    Ros2WarapsOfficer(node)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
