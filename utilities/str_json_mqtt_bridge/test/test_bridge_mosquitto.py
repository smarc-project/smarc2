"""The whole node against a real broker: a mosquitto on a random port, the
WaraMQTTNode spinning in a thread, and a second paho client as the "cloud".
Skipped when mosquitto is not installed."""

import contextlib
import json
import random
import shutil
import socket
import subprocess
import threading
import time
from typing import Callable, Iterator

import paho.mqtt.client as mqtt
import pytest
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from smarc_msgs.msg import Topics
from std_msgs.msg import Empty, String

from str_json_mqtt_bridge.bridge import WaraMQTTNode

PREFIX = Topics.WARA_PS_SENSOR_PREFIX
ROBOT = 'sam0'
UNIT = 'waraps/unit/subsurface/simulation'
NAMESPACE = f'{UNIT}/test_{ROBOT}'

pytestmark = pytest.mark.skipif(shutil.which('mosquitto') is None, reason='mosquitto not installed')


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def start_mosquitto(port: int) -> subprocess.Popen:
    """A mosquitto on 127.0.0.1:port, returned once it takes connections."""
    proc = subprocess.Popen(['mosquitto', '-p', str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            socket.create_connection(('127.0.0.1', port), timeout=0.2).close()
            return proc
        except OSError:
            time.sleep(0.05)
    stop_mosquitto(proc)
    raise RuntimeError(f'mosquitto not accepting on {port} after 5 s')


def stop_mosquitto(proc: subprocess.Popen) -> None:
    proc.terminate()
    proc.wait(timeout=5)


@pytest.fixture
def broker():
    port = free_port()
    proc = start_mosquitto(port)
    try:
        yield port
    finally:
        stop_mosquitto(proc)


def paho_client():
    kwargs = {}
    if hasattr(mqtt, 'CallbackAPIVersion'):
        kwargs['callback_api_version'] = mqtt.CallbackAPIVersion.VERSION1
    return mqtt.Client(**kwargs)


def wait_for(predicate, timeout_s=10.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.05)
    return predicate()


@contextlib.contextmanager
def spinning_bridge(ros_graph: Callable[..., Node],
                    port: int,
                    extra_params: list[Parameter]) -> Iterator[tuple[WaraMQTTNode, SingleThreadedExecutor]]:
    """WaraMQTTNode on /sam0/waraps talking to the broker on ``port``, with its
    MQTT loop and a ROS executor running. Yields (bridge, executor); a test adds
    its own listener nodes to the executor."""
    overrides = [
        Parameter('robot_name', value=ROBOT),
        Parameter('mqtt.namespace', value=NAMESPACE),
        Parameter('mqtt.connection.host', value='127.0.0.1'),
        Parameter('mqtt.connection.port', value=port),
        Parameter('mqtt.connection.keepalive', value=30),
    ] + extra_params
    bridge_node = ros_graph('waraps_bridge', f'/{ROBOT}/waraps',
                            allow_undeclared_parameters=True,
                            automatically_declare_parameters_from_overrides=True,
                            parameter_overrides=overrides)
    bridge = WaraMQTTNode(bridge_node)
    bridge._mqtt_client.loop_start()
    executor = SingleThreadedExecutor()
    executor.add_node(bridge_node)
    spinner = threading.Thread(target=executor.spin, daemon=True)
    spinner.start()
    try:
        yield bridge, executor
    finally:
        bridge._mqtt_client.disconnect()
        bridge._mqtt_client.loop_stop()
        executor.shutdown()
        spinner.join(timeout=5)


def test_sensor_goes_to_broker_and_agent_comes_back(ros_graph, broker):
    vehicle = ros_graph('vehicle', f'/{ROBOT}')
    reader = ros_graph('reader', '/')
    lists = [
        Parameter('mqtt.to_mqtt', value=['heartbeat']),
        Parameter('mqtt.to_ros', value=['exec/command']),
        Parameter('mqtt.to_ros_agents', value=['kkalem_sam']),
    ]
    with spinning_bridge(ros_graph, broker, lists) as (bridge, executor):
        executor.add_node(reader)
        bridge_node = bridge.node

        # The cloud side.
        cloud_got = []
        cloud = paho_client()
        cloud.on_message = lambda c, u, m: cloud_got.append((m.topic, m.payload.decode()))
        cloud.connect('127.0.0.1', broker)
        cloud.subscribe(f'{NAMESPACE}/sensor/#')
        cloud.loop_start()
        assert wait_for(cloud.is_connected)
        assert wait_for(bridge._mqtt_client.is_connected)

        # A sensor nobody listed in yaml appears on the vehicle; the bridge finds it and forwards it.
        acoustic = vehicle.create_publisher(String, f'{PREFIX}/acoustic', 10)
        assert wait_for(lambda: vehicle.count_subscribers(f'{PREFIX}/acoustic') == 1)
        acoustic.publish(String(data=json.dumps({'rtt_s': 1.25})))
        assert wait_for(lambda: cloud_got or None) == [(f'{NAMESPACE}/sensor/acoustic', '{"rtt_s": 1.25}')]

        # Another agent publishes a sensor on the broker; it shows up in ROS under that agent.
        # The ROS publisher is created on the first message, so the reader may miss that one; keep sending.
        mirrored = []
        reader.create_subscription(String, f'/kkalem_sam/{Topics.WARA_PS_SENSOR_POSITION_TOPIC}', lambda m: mirrored.append(m.data), 10)
        position = '{"latitude": 58.8, "longitude": 17.6}'
        deadline = time.monotonic() + 10.0
        while not mirrored and time.monotonic() < deadline:
            cloud.publish(f'{UNIT}/kkalem_sam/sensor/position', position)
            time.sleep(0.2)
        assert mirrored and mirrored[0] == position

        # Our own sensor on the broker is not mirrored back, and the mirror is not forwarded out again.
        cloud.publish(f'{NAMESPACE}/sensor/position', position)
        time.sleep(1.5)
        assert [t for t, _ in cloud_got] == [f'{NAMESPACE}/sensor/acoustic', f'{NAMESPACE}/sensor/position']
        assert bridge_node.count_publishers(f'/{ROBOT}/{Topics.WARA_PS_SENSOR_POSITION_TOPIC}') == 0

        cloud.loop_stop()
        cloud.disconnect()


def test_lists_left_out_of_the_yaml_read_as_empty(ros_graph, broker):
    with spinning_bridge(ros_graph, broker, []) as (bridge, executor):
        assert bridge.ros_to_mqtt_bridges == []
        assert bridge.mqtt_to_ros_bridges == []
        assert bridge.agents_to_ros.filters == []


def test_heartbeat_only_while_the_broker_is_up(ros_graph):
    port = free_port()
    mosquitto = start_mosquitto(port)
    beats = []
    listener = ros_graph('listener', f'/{ROBOT}/waraps')     # the bridge node's own namespace
    listener.create_subscription(Empty, Topics.WARA_PS_MQTT_BRIDGE_HEARTBEAT_TOPIC, beats.append, 10)
    try:
        with spinning_bridge(ros_graph, port, []) as (bridge, executor):
            executor.add_node(listener)
            assert wait_for(lambda: len(beats) >= 2)

            # Broker gone: the bridge is still up, but it is not bridging, so it must not say it is.
            stop_mosquitto(mosquitto)
            assert wait_for(lambda: not bridge._mqtt_client.is_connected())
            time.sleep(0.5)     # a beat already in flight may still land
            beats.clear()
            time.sleep(3.0)
            assert beats == []

            # Broker back on the same port: paho reconnects by itself and the beat comes back.
            mosquitto = start_mosquitto(port)
            assert wait_for(lambda: beats, timeout_s=20.0)
    finally:
        stop_mosquitto(mosquitto)
