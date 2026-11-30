"""Live-graph pytest fixture for any package's tests: `from smarc_action_base.testing import ros_graph`
in a conftest.py. Each test gets a private ROS domain and a spinning MultiThreadedExecutor, so a
GentlerActionServer's blocking execution loop and the client's callbacks both run while the test
thread polls. Installed with the package because test directories are not."""

import os
import random
import threading

from collections.abc import Callable, Iterator

import pytest
import rclpy

from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

# What ros_graph yields: makes a node on the test's private domain, spun by the test's executor.
MakeNode = Callable[..., Node]


@pytest.fixture
def ros_graph() -> Iterator[MakeNode]:
    saved = {k: os.environ.get(k) for k in ('ROS_DOMAIN_ID', 'ROS_LOCALHOST_ONLY')}
    # A random domain per test, so tests running side by side never hear each other.
    os.environ['ROS_DOMAIN_ID'] = str(random.randint(71, 95))
    os.environ['ROS_LOCALHOST_ONLY'] = '1'
    rclpy.init()
    executor = MultiThreadedExecutor(num_threads=4)
    nodes: list[Node] = []

    def make_node(name: str,
                  namespace: str = '/',
                  **kwargs: object) -> Node:
        node = Node(name, namespace=namespace, **kwargs)
        nodes.append(node)
        executor.add_node(node)
        return node

    spinner = threading.Thread(target=executor.spin, daemon=True)
    spinner.start()
    try:
        yield make_node
    finally:
        # Shut the context down first: a server loop still inside rate.sleep()
        # only wakes up on context shutdown, and executor.shutdown() would
        # otherwise wait on that thread forever.
        rclpy.shutdown()
        executor.shutdown(timeout_sec=2.0)
        spinner.join(timeout=5.0)
        for node in nodes:
            node.destroy_node()
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
