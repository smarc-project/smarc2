"""The officer's side of GentlerServiceServer: SMaRC services over WARA-PS. No rclpy.

``WarapsServices`` learns the services from their heartbeats. A service command
becomes one call to the service it names, and the service's answer is published
on the service response topic. Services that publish a running heartbeat are
listed in services-executing.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass

from waraps_officer.commands import CallService, Rejection, parse_json_object, parse_service_command
from waraps_officer.replies import ServiceExecutionInfo, ServiceFeedback, ServiceRow, TaskReply, TaskResponse
from waraps_officer.tasks import HeardServer, find_by_name, forget_silent, record_from_heartbeat, waraps_name

# Called with the service's (accepted, failure_reason) once it answers.
ServiceAnswer = Callable[[bool, str], None]
# Drops a call the officer has already failed. The reply, if it arrives, is ignored.
CancelCall = Callable[[], None]
# Calls one service with (task_uuid, params as JSON), and hands its answer to the ServiceAnswer later.
# The returned function drops that call.
ServiceCaller = Callable[[str, str, ServiceAnswer], CancelCall]


# Compared by identity: two calls with the same command and stamp are still two calls.
@dataclass(eq=False)
class _PendingCall:
    command: CallService
    sent_s: float
    ros_name: str
    # (accepted, failure_reason), set by the service client's callback. The tick replies.
    answer: tuple[bool, str] | None = None
    # Drops the call once this one has been failed, so the next command is not held.
    cancel: CancelCall | None = None


class WarapsServices:
    def __init__(
        self,
        caller_factory: Callable[[str], ServiceCaller],
        agent_uuid: Callable[[], str],
        name: str,
        rate_hz: float,
        liveliness_s: float,
        answer_timeout_s: float,
        publish_response: Callable[[TaskReply], None],
        publish_feedback: Callable[[ServiceFeedback], None],
        publish_execution_info: Callable[[ServiceExecutionInfo], None],
        publish_executing: Callable[[list[str]], None],
    ) -> None:
        self._caller_factory = caller_factory
        self._agent_uuid = agent_uuid
        self._name = name
        self._rate_hz = rate_hz
        self._liveliness_s = liveliness_s
        self._answer_timeout_s = answer_timeout_s
        self._publish_response = publish_response
        self._publish_feedback = publish_feedback
        self._publish_execution_info = publish_execution_info
        self._publish_executing = publish_executing
        # By ROS service name. A service heartbeats what an action server does (name, ros_name,
        # last seen), so it is kept in the same record.
        self.available: dict[str, HeardServer] = {}
        self.running: dict[str, HeardServer] = {}
        self._callers: dict[str, ServiceCaller] = {}
        self._pending: list[_PendingCall] = []

    # ---- things other nodes say --------------------------------------------

    def track_service(self, ros_name: str, now_s: float) -> None:
        service = record_from_heartbeat(ros_name, now_s)
        if service is None:
            return
        self.available[service.ros_name] = service
        # Made once, when the service is first heard: a client made just before its first
        # call could send before it has found the service, and that request is lost.
        if service.ros_name not in self._callers:
            self._callers[service.ros_name] = self._caller_factory(service.ros_name)

    def track_running_service(self, ros_name: str, now_s: float) -> None:
        service = record_from_heartbeat(ros_name, now_s)
        if service is not None:
            self.running[service.ros_name] = service

    def handle_command(self, command_json: str, now_s: float) -> None:
        command = parse_service_command(parse_json_object(command_json))
        if isinstance(command, Rejection):
            self._respond(command, TaskResponse.FAILED, command.reason)
            return
        service = find_by_name(self.available, command.name)
        if service is None:
            self._respond(command, TaskResponse.FAILED, 'service not available')
            return
        # poll stores the answer and reply_to_calls on this tick sends it.
        pending = _PendingCall(command, now_s, service.ros_name)
        self._pending.append(pending)

        def store(accepted: bool, reason: str) -> None:
            pending.answer = (accepted, reason)

        pending.cancel = self._callers[service.ros_name](
            command.task_uuid, json.dumps(command.params), store)

    def forward_feedback(self, feedback_json: str) -> None:
        """A service's send_feedback, under its WARA-PS name and the task-uuid it carries."""
        payload = parse_json_object(feedback_json)
        service = payload.get('service')
        feedback = payload.get('feedback')
        if not isinstance(service, str) or not isinstance(feedback, str):
            return
        self._publish_feedback(ServiceFeedback(
            agent_uuid=self._agent_uuid(),
            task_uuid=payload.get('task-uuid'),
            name=waraps_name(service),
            feedback=feedback,
        ))

    # ---- time ---------------------------------------------------------------

    def publish_status(self, now_s: float) -> None:
        forget_silent(self.available, now_s, self._liveliness_s)
        forget_silent(self.running, now_s, self._liveliness_s)
        executing = tuple(_service_row(service) for service in self.running.values())
        self._publish_execution_info(ServiceExecutionInfo(
            name=self._name,
            rate=self._rate_hz,
            stamp=now_s,
            available=tuple(_service_row(service) for service in self.available.values()),
            executing=executing,
        ))
        # The sensor value is just the names; the rows with ros_name and last_seen are in the info.
        self._publish_executing([row.name for row in executing])

    def reply_to_calls(self, now_s: float) -> None:
        """Reply to each call its service answered, and fail one whose service has gone or that waited past the timeout.

        An accepted call answers finished, not running: a service sends one response and
        never a second one, so running would wait for an end that does not come. Whether
        the service keeps doing something is on its running heartbeat, in services-executing.
        A service that answers after its timeout was already reported failed: the call is
        gone by then, so that answer is dropped.
        """
        for pending in list(self._pending):
            answer = pending.answer
            if answer is not None:
                accepted, reason = answer
                response = TaskResponse.FINISHED if accepted else TaskResponse.FAILED
                self._respond(pending.command, response, reason)
            elif pending.ros_name not in self.available:
                # The heartbeat stopped. Fail it here, after a reply that already arrived has been taken.
                self._respond(pending.command, TaskResponse.FAILED, 'service not available')
                if pending.cancel is not None:
                    pending.cancel()
            elif now_s - pending.sent_s > self._answer_timeout_s:
                self._respond(pending.command, TaskResponse.FAILED, 'service did not answer')
                # The slot still holds the call. Drop it, or the client stays on this one.
                if pending.cancel is not None:
                    pending.cancel()
            else:
                continue
            self._pending.remove(pending)

    def _respond(self, command: Rejection | CallService, response: TaskResponse, fail_reason: str) -> None:
        """The task response shape, so a commander reads a service's answer the way it reads a task's."""
        self._publish_response(TaskReply(self._agent_uuid(), command.com_uuid, command.task_uuid, response, fail_reason))


def _service_row(service: HeardServer) -> ServiceRow:
    return ServiceRow(service.name, service.last_seen, service.ros_name)
