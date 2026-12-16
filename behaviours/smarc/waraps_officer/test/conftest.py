import pytest
from rclpy.time_source import CLOCK_TOPIC
from rosgraph_msgs.msg import Clock
from smarc_utilities.testing import ros_graph  # noqa: F401


@pytest.fixture
def sim_clock(ros_graph):  # noqa: F811
    """Publishes a sim clock from 100 s, one second per 20 ms, as the Unity sim would."""
    node = ros_graph('sim_clock', '/')
    publisher = node.create_publisher(Clock, CLOCK_TOPIC, 10)
    seconds = 100

    def tick() -> None:
        nonlocal seconds
        seconds += 1
        message = Clock()
        message.clock.sec = seconds
        publisher.publish(message)

    node.create_timer(0.02, tick)
