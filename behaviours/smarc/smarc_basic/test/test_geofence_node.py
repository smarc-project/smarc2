"""Geofence node fixes that need no running graph: the status message and the map frame."""

from collections.abc import Iterator

import pytest
import rclpy

from rclpy.node import Node
from rclpy.time import Time

from smarc_basic.geofence_node import GeofenceNode, PointInPolyResults, status_message
from smarc_msgs.msg import GeofenceStatusStamped


def test_outside_reason_is_cleared_once_back_inside() -> None:
    stamp = Time(seconds=10)
    ceiling = status_message(PointInPolyResults.OUTSIDE_CEILING, stamp)
    assert ceiling.status == GeofenceStatusStamped.STATUS_OUTSIDE
    assert ceiling.outside_reason == GeofenceStatusStamped.REASON_CEILING

    inside = status_message(PointInPolyResults.INSIDE, stamp)
    assert inside.status == GeofenceStatusStamped.STATUS_INSIDE
    assert inside.outside_reason == GeofenceStatusStamped().outside_reason

    inactive = status_message(PointInPolyResults.INVALID, stamp)
    assert inactive.status == GeofenceStatusStamped.STATUS_INACTIVE
    assert inactive.outside_reason == GeofenceStatusStamped().outside_reason


@pytest.mark.parametrize('result, reason', [
    (PointInPolyResults.OUTSIDE_LATLON, GeofenceStatusStamped.REASON_FENCE),
    (PointInPolyResults.OUTSIDE_CEILING, GeofenceStatusStamped.REASON_CEILING),
    (PointInPolyResults.OUTSIDE_FLOOR, GeofenceStatusStamped.REASON_FLOOR),
    (PointInPolyResults.INSIDE_ISLAND, GeofenceStatusStamped.REASON_ISLAND),
])
def test_each_outside_result_has_its_reason(result: PointInPolyResults, reason: int) -> None:
    msg = status_message(result, Time(seconds=10))
    assert msg.status == GeofenceStatusStamped.STATUS_OUTSIDE
    assert msg.outside_reason == reason
    assert msg.time.sec == 10


@pytest.fixture
def ros_context() -> Iterator[None]:
    # A context to make a node in; nothing spins, so no private domain is needed.
    rclpy.init()
    try:
        yield
    finally:
        rclpy.shutdown()


def test_no_map_frame_is_refused_at_start(ros_context: None) -> None:
    node = Node('geofence_node', namespace='/test_robot')
    try:
        with pytest.raises(ValueError, match='map_frame'):
            GeofenceNode(node)
    finally:
        node.destroy_node()

