import json

from collections.abc import Callable

from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.node import Node
from std_msgs.msg import String

from smarc_action_base.gentler_action_server import GentlerActionServer, split_verdict
from smarc_action_base.smarc_action_base import combine_ns_and_action
from smarc_msgs.msg import Topics as SmarcTopics
from smarc_msgs.srv import BaseService


class GentlerServiceServer:
    """A task without the one-client limit of an action server.

    Any node can call the service `<ns>/<service_name>` with a task envelope as
    JSON (task-uuid, name, agents, params), and the service keeps running
    whatever happens to the node that called it. What the params mean is the
    service's business: `on_set_received` gets them and answers the way
    GentlerActionServer's on_goal_received does, (accepted, reason) or a bare
    bool. A refusal's reason goes back to the caller as the reply's
    failure_reason (the officer forwards it as the WARA-PS fail-reason), and a
    refusal without one is sent as GentlerActionServer.MISSING_REASON.

    It heartbeats its name the same way an action server does, a second
    heartbeat while the service says it is running, and feedback when asked.
    """

    HEARTBEAT_PERIOD_S = 1.0
    FAILED_REASON = 'A callback of this service failed earlier. Fix it and restart the service.'
    NOT_VALID_JSON_REASON = 'Envelope is not valid JSON:'
    NOT_A_JSON_OBJECT_REASON = 'Envelope must be a JSON object.'
    NO_TASK_UUID_REASON = 'Envelope has no task-uuid.'
    PARAMS_NOT_A_JSON_OBJECT_REASON = 'Params must be a JSON object.'

    def __init__(self,
                 node: Node,
                 service_name: str,
                 on_set_received: Callable[[dict], tuple[bool, str] | bool]) -> None:
        self._node: Node = node
        # The same string an action server heartbeats, and the name a caller calls.
        self._service_name: str = combine_ns_and_action(node.get_namespace(), service_name)
        self._heartbeat_msg = String(data=self._service_name)
        self._on_set_received: Callable[[dict], tuple[bool, str] | bool] = on_set_received

        self._user_failure: bool = False  # set when on_set_received threw; stays until restart
        self._last_set_uuid: str | None = None

        # One group for the service and the timers, so a set is never answered
        # halfway through a heartbeat. Two clients calling at once are answered
        # one after the other.
        callback_group = MutuallyExclusiveCallbackGroup()
        self._service = node.create_service(
            BaseService,
            service_name,
            self._set_callback,
            callback_group=callback_group)

        self._hb_pub = node.create_publisher(String, SmarcTopics.WARA_PS_SERVICE_HB_TOPIC, 5)
        self._hb_timer = node.create_timer(
            self.HEARTBEAT_PERIOD_S,
            lambda: self._hb_pub.publish(self._heartbeat_msg),
            callback_group=callback_group)

        self._running_hb_pub = node.create_publisher(String, SmarcTopics.WARA_PS_SERVICE_RUNNING_HB_TOPIC, 5)
        self._running_hb_timer = node.create_timer(
            self.HEARTBEAT_PERIOD_S,
            lambda: self._running_hb_pub.publish(self._heartbeat_msg),
            callback_group=callback_group)
        # A service is not running until it says so.
        self._running_hb_timer.cancel()

        self._feedback_pub = node.create_publisher(String, SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC, 5)

    def set_running(self, running: bool) -> None:
        """Start or stop the running heartbeat. The service decides what running means."""
        if running:
            self._running_hb_timer.reset()
        else:
            self._running_hb_timer.cancel()

    def send_feedback(self, feedback: str) -> None:
        """Publish feedback for the set being taken, or else the last accepted set."""
        self._feedback_pub.publish(String(data=json.dumps({
            'service': self._service_name,
            'task-uuid': self._last_set_uuid,
            'feedback': feedback,
        })))

    def _set_callback(self,
                      request: BaseService.Request,
                      response: BaseService.Response) -> BaseService.Response:
        response.accepted = False
        if self._user_failure:
            response.failure_reason = self.FAILED_REASON
            return response

        try:
            task = json.loads(request.envelope.data)
        except json.JSONDecodeError as e:
            response.failure_reason = f'{self.NOT_VALID_JSON_REASON} {e}'
            return response
        if not isinstance(task, dict):
            response.failure_reason = self.NOT_A_JSON_OBJECT_REASON
            return response
        # The envelope follows the task spec, so the uuid is what feedback
        # reports back. A set without one could not be told apart from the last.
        if 'task-uuid' not in task:
            response.failure_reason = self.NO_TASK_UUID_REASON
            return response
        params = task.get('params', {})
        if not isinstance(params, dict):
            response.failure_reason = self.PARAMS_NOT_A_JSON_OBJECT_REASON
            return response

        # Feedback the service sends while taking this set is about this set, so the uuid
        # is this one's while on_set_received runs. A refusal gives the last accepted one back.
        last_accepted_uuid = self._last_set_uuid
        self._last_set_uuid = task['task-uuid']
        try:
            accepted, reason = split_verdict(self._on_set_received(params))
        except Exception as e:
            # Same as GentlerActionServer: a service whose own code threw is in
            # an unknown state, so it refuses everything until someone restarts it.
            # Feedback says so once; the heartbeat keeps going because the node is alive.
            self._node.get_logger().error(f'Exception in on_set_received of {self._service_name}:\n {e}')
            self._user_failure = True
            self.send_feedback(self.FAILED_REASON)
            # The running heartbeat is left alone: the service may still be doing its
            # thing (a geofence still enforcing), and FAILED_REASON already went out.
            response.failure_reason = f'on_set_received raised: {e}'
            return response
        # A refusal answers with the service's own reason, which the officer
        # forwards as the WARA-PS fail-reason. An empty reason would read as
        # no failure, so it is sent as missing. A None answer is refused the
        # same way, as on_goal_received's is.
        if not accepted:
            self._last_set_uuid = last_accepted_uuid
            response.failure_reason = reason or GentlerActionServer.MISSING_REASON
            return response

        response.accepted = True
        return response
