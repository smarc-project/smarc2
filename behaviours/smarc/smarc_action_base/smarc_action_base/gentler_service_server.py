import json

from collections.abc import Callable

from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.node import Node
from std_msgs.msg import String

from smarc_action_base.gentler_action_server import GentlerActionServer, _wrong_return_reason, split_verdict
from smarc_action_base.smarc_action_base import combine_ns_and_action
from smarc_msgs.msg import Topics as SmarcTopics
from smarc_msgs.srv import BaseService


class GentlerServiceServer:
    r"""A smarc_msgs/srv/BaseService server. The request is a task_uuid and the params as a JSON object.

    On a node in namespace /sam:

        server = GentlerServiceServer(node, 'smarc/srv/geofence', on_set_received)

    is called with:

        ros2 service call /sam/smarc/srv/geofence smarc_msgs/srv/BaseService \
          "{task_uuid: '1234', params: '{\"waypoints\": [{\"latitude\": 58.840, \"longitude\": 17.651}, {\"latitude\": 58.841, \"longitude\": 17.653}, {\"latitude\": 58.839, \"longitude\": 17.654}], \"ceiling-altitude\": 0.0, \"floor-altitude\": -20.0}'}"

    task_uuid is the task-uuid of the WARA-PS command the call answers, and may be empty.

    Your on_set_received function gets the params as a dict:

        {'waypoints': [{'latitude': 58.840, 'longitude': 17.651},
                       {'latitude': 58.841, 'longitude': 17.653},
                       {'latitude': 58.839, 'longitude': 17.654}],
         'ceiling-altitude': 0.0,
         'floor-altitude': -20.0}

    and returns (True, '') to accept the request, or (False, 'why not') to refuse it,
    for example (False, 'waypoints needs at least 3 points to make a polygon, got 2').
    The caller gets accepted=True, or accepted=False with that reason in failure_reason.
    If on_set_received raises, this call and every later one is refused until the node restarts.

    Call set_running(True) while the service is doing something (a geofence is set)
    and set_running(False) when it stops. While running, the server publishes its
    name, /sam/smarc/srv/geofence, on Topics.WARA_PS_SERVICE_RUNNING_HB_TOPIC once a second.
    It starts out not running.

    send_feedback('fence is up') publishes
    {"service": "/sam/smarc/srv/geofence", "task-uuid": "1234", "feedback": "fence is up"}
    on Topics.WARA_PS_SERVICE_FEEDBACK_TOPIC.
    """

    HEARTBEAT_PERIOD_S = 1.0
    FAILED_REASON = 'A callback of this service failed earlier. Fix it and restart the service.'
    NOT_VALID_JSON_REASON = 'Params is not valid JSON:'
    PARAMS_NOT_A_JSON_OBJECT_REASON = 'Params must be a JSON object.'

    def __init__(self,
                 node: Node,
                 service_name: str,
                 on_set_received: Callable[[dict], tuple[bool, str] | bool]) -> None:
        self._node: Node = node
        # /<ns>/<service_name>: the name to call, and what both heartbeats publish.
        self._service_name: str = combine_ns_and_action(node.get_namespace(), service_name)
        self._heartbeat_msg = String(data=self._service_name)
        self._on_set_received: Callable[[dict], tuple[bool, str] | bool] = on_set_received

        self._user_failure: bool = False  # set when on_set_received threw; stays until restart
        self._last_set_uuid: str = ''

        # The service and both timers share one mutually exclusive group, so two
        # calls that arrive together are answered one after the other.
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
        # Off until the owner calls set_running(True).
        self._running_hb_timer.cancel()

        self._feedback_pub = node.create_publisher(String, SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC, 5)

    def set_running(self, running: bool) -> None:
        """True while the service is doing something (a geofence is set), False once it stops.

        While True, the service's name is published on Topics.WARA_PS_SERVICE_RUNNING_HB_TOPIC once a second.
        """
        if running:
            self._running_hb_timer.reset()
        else:
            self._running_hb_timer.cancel()

    def send_feedback(self, feedback: str) -> None:
        """Publish {service, task-uuid, feedback} on Topics.WARA_PS_SERVICE_FEEDBACK_TOPIC.

        Called from inside on_set_received, the task-uuid is the request being answered.
        Called any other time, it is the last accepted request's.
        """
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
            params = json.loads(request.params)
        except json.JSONDecodeError as e:
            response.failure_reason = f'{self.NOT_VALID_JSON_REASON} {e}'
            return response
        if not isinstance(params, dict):
            response.failure_reason = self.PARAMS_NOT_A_JSON_OBJECT_REASON
            return response

        # While on_set_received runs, feedback is about this request. If it is
        # refused, feedback goes back to the last accepted request's uuid.
        last_accepted_uuid = self._last_set_uuid
        self._last_set_uuid = request.task_uuid
        try:
            user_result = self._on_set_received(params)
        except Exception as e:
            # Code that threw may have left the service half changed, so every
            # later call is refused until the node restarts. The heartbeat keeps
            # going, since the node is still alive.
            self._node.get_logger().error(f'Exception in on_set_received of {self._service_name}:\n {e}')
            self._user_failure = True
            self.send_feedback(self.FAILED_REASON)
            # set_running is left as it was: a geofence that was set may still be enforced.
            response.failure_reason = f'on_set_received raised: {e}'
            return response
        try:
            accepted, reason = split_verdict(user_result)
        except TypeError as error:
            self._node.get_logger().error(f'on_set_received returned the wrong type:\n {error}')
            self._user_failure = True
            self.send_feedback(self.FAILED_REASON)
            response.failure_reason = _wrong_return_reason('on_set_received', error)
            return response
        # None counts as a refusal. A refusal with an empty reason is sent as
        # MISSING_REASON, so the caller can tell that no reason was given.
        if not accepted:
            self._last_set_uuid = last_accepted_uuid
            response.failure_reason = reason or GentlerActionServer.MISSING_REASON
            return response

        response.accepted = True
        return response
