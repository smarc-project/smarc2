"""The geofence node's service on a private domain, called the way any node would."""

import json
import time

from collections.abc import Iterator

import pytest

from rclpy.node import Node
from rclpy.parameter import Parameter
from std_msgs.msg import String

from smarc_action_base.testing import MakeNode, wait_for
from smarc_basic.geofence_node import GeofenceNode
from smarc_msgs.msg import Topics as SmarcTopics
from smarc_msgs.srv import BaseService

NAMESPACE = '/test_robot'

SQUARE = [
    {'latitude': 59.0, 'longitude': 18.0, 'altitude': 0.0},
    {'latitude': 59.0, 'longitude': 18.1, 'altitude': 0.0},
    {'latitude': 59.1, 'longitude': 18.1, 'altitude': 0.0},
    {'latitude': 59.1, 'longitude': 18.0, 'altitude': 0.0},
]
FENCE = {'waypoints': SQUARE, 'stay-inside': True, 'ceiling-altitude': 20.0, 'floor-altitude': 8.0}
OFF = {'reset-geofence': True, 'reset-islands': True}


class Caller:
    """A client node in the robot's namespace that records the service's heartbeats and feedback."""

    def __init__(self, node: Node) -> None:
        self.client = node.create_client(BaseService, SmarcTopics.GEOFENCE_SERVICE_TOPIC)
        self.running: list[str] = []
        self.feedback: list[dict] = []
        node.create_subscription(
            String,
            SmarcTopics.WARA_PS_SERVICE_RUNNING_HB_TOPIC,
            lambda msg: self.running.append(msg.data),
            10)
        node.create_subscription(
            String,
            SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC,
            lambda msg: self.feedback.append(json.loads(msg.data)),
            10)

    def set(self, uuid: str, params: object) -> BaseService.Response:
        request = BaseService.Request(task_uuid=uuid, params=json.dumps(params))
        future = self.client.call_async(request)
        assert wait_for(future.done), 'the geofence service never answered'
        return future.result()


@pytest.fixture
def geofence(ros_graph: MakeNode) -> Iterator[Caller]:
    # The node needs a map frame to publish polygons in; nothing here checks the polygons.
    server_node = ros_graph('geofence_node',
                            namespace=NAMESPACE,
                            parameter_overrides=[Parameter('map_frame', value='test_robot/odom')])
    fence = GeofenceNode(server_node)
    caller = Caller(ros_graph('geofence_caller', namespace=NAMESPACE))
    assert caller.client.wait_for_service(timeout_sec=5.0), f'{NAMESPACE}/{SmarcTopics.GEOFENCE_SERVICE_TOPIC} never showed up'
    try:
        yield caller
    finally:
        fence.shutdown()


def test_a_false_reset_is_refused(geofence: Caller) -> None:
    response = geofence.set('uuid-false', {'reset-geofence': False})
    assert not response.accepted
    assert 'waypoints' in response.failure_reason


def test_evolo_client_sets_ceiling_and_floor(ros_graph: MakeNode) -> None:
    """The move-path client sends ceiling 1000 and floor 0. Those keys used to be underscores and never stuck."""
    from evolo_move_path.client import EvoloMovePathClient

    server_node = ros_graph('geofence_node',
                            namespace=NAMESPACE,
                            parameter_overrides=[Parameter('map_frame', value='test_robot/odom')])
    fence = GeofenceNode(server_node)
    caller = Caller(ros_graph('geofence_caller', namespace=NAMESPACE))
    assert caller.client.wait_for_service(timeout_sec=5.0)

    class _Log:
        def info(self, _text: str) -> None:
            return None

        def warn(self, _text: str) -> None:
            return None

        def error(self, _text: str) -> None:
            return None

    replies: list[object] = []
    sender = EvoloMovePathClient.__new__(EvoloMovePathClient)
    sender._geofence_client = caller.client
    sender.get_logger = lambda: _Log()
    sender._log_geofence_reply = lambda name, response: replies.append((name, response))
    try:
        EvoloMovePathClient._send_polygons_to_geofence(sender, [{
            'name': 'keep',
            'stay_inside': True,
            'points': [
                {'lat': 59.0, 'lon': 18.0},
                {'lat': 59.0, 'lon': 18.1},
                {'lat': 59.1, 'lon': 18.1},
                {'lat': 59.1, 'lon': 18.0},
            ],
        }])
        assert wait_for(lambda: replies), 'the evolo client never got a reply'
        name, response = replies[0]
        assert name == 'keep'
        assert response.accepted, response.failure_reason
        _, _, ceiling, floor = fence._fence
        assert (ceiling, floor) == (1000.0, 0.0)
    finally:
        fence.shutdown()


def test_bad_params_are_refused_with_the_reason(geofence: Caller) -> None:
    response = geofence.set('uuid-bad', {'waypoints': SQUARE[:2], 'ceiling-altitude': 20.0, 'floor-altitude': 8.0})
    assert not response.accepted
    # The reason only: whoever shows it already says it was refused.
    assert response.failure_reason.startswith('waypoints needs at least 3'), response.failure_reason
    # A refused set leaves the fence off.
    time.sleep(1.5)
    assert geofence.running == []


def test_set_turns_the_fence_on_and_off(geofence: Caller) -> None:
    response = geofence.set('uuid-on', FENCE)
    assert response.accepted, response.failure_reason
    assert response.failure_reason == ''

    assert wait_for(lambda: f'{NAMESPACE}/{SmarcTopics.GEOFENCE_SERVICE_TOPIC}' in geofence.running), 'no running heartbeat while the fence is up'
    assert wait_for(lambda: geofence.feedback), 'no feedback after the fence went up'
    assert geofence.feedback[-1]['task-uuid'] == 'uuid-on'
    assert geofence.feedback[-1]['feedback'].startswith('on, 4 points')

    # A same-size replace changes no count, and its caller still hears the state.
    response = geofence.set('uuid-replace', {**FENCE, 'reset-geofence': True})
    assert response.accepted, response.failure_reason
    assert wait_for(lambda: geofence.feedback[-1]['task-uuid'] == 'uuid-replace'), 'no feedback for a same-size replace'
    assert geofence.feedback[-1]['feedback'].startswith('on, 4 points')

    response = geofence.set('uuid-off', OFF)
    assert response.accepted, response.failure_reason
    assert wait_for(lambda: geofence.feedback[-1]['feedback'] == 'off'), 'no "off" feedback'
    assert geofence.feedback[-1]['task-uuid'] == 'uuid-off'

    # The running heartbeat stops with the fence; give one late beat time to land first.
    time.sleep(1.2)
    geofence.running.clear()
    time.sleep(1.5)
    assert geofence.running == []
