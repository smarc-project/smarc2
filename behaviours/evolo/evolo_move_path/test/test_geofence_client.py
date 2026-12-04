"""The move-path client against the geofence service.

The client sends ceiling 1000 and floor 0. Those keys used to be underscores, so the
geofence never read them.
"""

from rclpy.node import Node
from rclpy.parameter import Parameter

from evolo_move_path.client import EvoloMovePathClient
from smarc_action_base.gentler_service_client import GentlerServiceClient, ServiceReport
from smarc_action_base.testing import MakeNode, wait_for
from smarc_basic.geofence_node import GeofenceNode
from smarc_msgs.msg import Topics as SmarcTopics

NAMESPACE = '/test_robot'


class _Log:
    def info(self, _text: str) -> None:
        return None

    def warn(self, _text: str) -> None:
        return None

    def error(self, _text: str) -> None:
        return None


def test_client_sets_ceiling_1000_and_floor_0(ros_graph: MakeNode) -> None:
    server_node = ros_graph(
        'geofence_node',
        namespace=NAMESPACE,
        parameter_overrides=[Parameter('map_frame', value='test_robot/odom')],
    )
    fence = GeofenceNode(server_node)
    caller_node: Node = ros_graph('geofence_caller', namespace=NAMESPACE)

    replies: list[tuple[str, ServiceReport]] = []
    sender = EvoloMovePathClient.__new__(EvoloMovePathClient)
    sender._geofence = GentlerServiceClient(caller_node, SmarcTopics.GEOFENCE_SERVICE_TOPIC)
    sender.get_logger = lambda: _Log()
    sender._log_geofence_reply = lambda name, report: replies.append((name, report))

    def logged() -> list[tuple[str, ServiceReport]]:
        # The node's timer is what logs a reply. This object was built with __new__, so poll it here.
        EvoloMovePathClient._poll_geofence(sender)
        return replies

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
        assert wait_for(logged), 'the evolo client never got a reply'
        name, response = replies[0]
        assert name == 'keep'
        assert response.accepted, response.failure_reason
        assert response.failure_reason == ''
        _, _, ceiling, floor = fence._fence
        assert (ceiling, floor) == (1000.0, 0.0)
    finally:
        fence.shutdown()
