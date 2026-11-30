import json

from collections.abc import Callable

from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.node import Node
from std_msgs.msg import String

from smarc_action_base.smarc_action_base import combine_ns_and_action
from smarc_msgs.msg import Topics as SmarcTopics
from smarc_msgs.srv import BaseService


class GentlerServiceServer:
    """A task without the one-client limit of an action server.

    Any node can call `<service_name>/set` with a task envelope as JSON
    (task-uuid, name, agents, params), and the service keeps running whatever
    happens to the node that called it. What the params mean is the service's
    business: `on_set_received` gets them and returns None when it took them,
    or the reason it refused them, which goes back to the caller as the reply's
    message (the officer forwards it as the WARA-PS fail-reason).
    """

    # The officer calls `<name>/set` for a name it read from the heartbeat, so the
    # suffix lives here once and the caller reads it.
    SET_SERVICE = 'set'
    HEARTBEAT_PERIOD_S = 1.0

    def __init__(self,
                 node: Node,
                 service_name: str,
                 on_set_received: Callable[[dict], str | None],
                 give_state: Callable[[], str]):
        self._node: Node = node
        self._namespaced_name: str = combine_ns_and_action(node.get_namespace(), service_name)
        self._on_set_received: Callable[[dict], str | None] = on_set_received
        self._give_state: Callable[[], str] = give_state

        self._user_failure: bool = False  # set when a user-given callback threw; stays until restart
        self._last_set_uuid: str | None = None

        # One group for the service and the heartbeat, so on_set_received and
        # give_state never run at the same time and the user needs no lock.
        # Two clients calling at once are answered one after the other.
        callbacks = MutuallyExclusiveCallbackGroup()
        self._service = node.create_service(
            BaseService,
            f'{service_name}/{self.SET_SERVICE}',
            self._set_callback,
            callback_group=callbacks)
        self._hb_pub = node.create_publisher(String, SmarcTopics.WARA_PS_SERVICE_HB_TOPIC, 5)
        self._hb_timer = node.create_timer(
            self.HEARTBEAT_PERIOD_S,
            self._publish_heartbeat,
            callback_group=callbacks)

    @property
    def namespaced_name(self) -> str:
        """The name the heartbeat carries, e.g. `/sam0/geofence`."""
        return self._namespaced_name

    def _set_callback(self,
                      request: BaseService.Request,
                      response: BaseService.Response) -> BaseService.Response:
        response.accepted = False
        if self._user_failure:
            response.message = 'Refused: a callback of this service failed earlier, restart it'
            return response

        try:
            envelope = json.loads(request.request.data)
        except json.JSONDecodeError as e:
            response.message = f'Refused: request is not JSON: {e}'
            return response
        # The envelope follows the task spec, so the uuid is what the heartbeat
        # reports back. A set without one could not be told apart from the last.
        if not isinstance(envelope, dict) or 'task-uuid' not in envelope:
            response.message = 'Refused: request has no task-uuid'
            return response
        params = envelope.get('params', {})
        if not isinstance(params, dict):
            response.message = 'Refused: params is not a JSON object'
            return response

        try:
            refusal = self._on_set_received(params)
            # The state is only the answer when the set went through; a refusal
            # answers with the service's own reason.
            message = self._give_state() if refusal is None else refusal
        except Exception as e:
            # Same as GentlerActionServer: a service whose own code threw is in
            # an unknown state, so it refuses everything until someone restarts it.
            self._node.get_logger().error(f'Exception in a user-supplied callback of {self._namespaced_name}:\n {e}')
            self._user_failure = True
            response.message = f'Refused: the service failed on this request: {e}'
            return response

        if refusal is None:
            self._last_set_uuid = envelope['task-uuid']
        response.accepted = refusal is None
        response.message = message
        return response

    def _publish_heartbeat(self) -> None:
        try:
            state = self._give_state()
        except Exception as e:
            self._node.get_logger().error(f'Exception in give_state of {self._namespaced_name}:\n {e}')
            self._user_failure = True
            state = f'failed: {e}'
        self._hb_pub.publish(String(data=json.dumps({
            'name': self._namespaced_name,
            'state': state,
            'last-set-uuid': self._last_set_uuid,
        })))
