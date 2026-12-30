"""Ros2WarapsVehicle against a real rclpy graph on a private domain."""

import json
import math
import time

import pytest
from geographic_msgs.msg import GeoPoint
from nav_msgs.msg import Odometry
from rclpy.parameter import Parameter
from smarc_msgs.msg import Topics
from smarc_utilities.testing import wait_for
from std_msgs.msg import Float32, Int8, String
from transforms3d.euler import euler2quat

from waraps_officer.waraps_vehicle import Ros2WarapsVehicle

ROOT = '/sam0'
PREFIX = Topics.WARA_PS_SENSOR_PREFIX
LAT, LON, WATER_ALT, GROUND_ALT = 58.8, 17.6, -1.5, 4.2
DEPTH, ROLL, PITCH = 3.5, 0.1, 0.2
PULSE_RATE_HZ = 10.0
STALE_AFTER_S = 0.5
# Heartbeats a reading is still published for after it last arrived.
STALE_PULSES = round(STALE_AFTER_S * PULSE_RATE_HZ)
# Heartbeats with nothing out before a topic counts as stopped. An input that arrives late is stamped fresh
# and starts the output again, so this is a margin over that: on a starved runner the output took up to
# 8 heartbeats to stop for good.
QUIET_PULSES = 2 * STALE_PULSES


class Listener:
    """Last JSON payload and message count per WARA-PS topic."""

    def __init__(self, node, topics):
        self.last = {}
        self.count = {t: 0 for t in topics}
        for topic in topics:
            node.create_subscription(String, topic, self._cb(topic), 10)

    def _cb(self, topic):
        def cb(msg):
            self.last[topic] = json.loads(msg.data)
            self.count[topic] += 1
        return cb

    def wait_until_quiet(self, *topics: str, timeout_s: float = 20.0) -> int:
        """Wait until nothing arrives on any of ``topics`` while the heartbeat goes up by QUIET_PULSES,
        and return how many heartbeats came between the call and the last message. Raises
        TimeoutError if that takes longer than ``timeout_s``.

        Messages sent before an input stopped can still be queued and come out after it, so a fixed
        sleep cannot say when the output has stopped. Quiet is counted in heartbeats, not seconds,
        because a stalled executor stops the heartbeat too and must not pass for quiet. The listener
        must hear the heartbeat. The timeout is long because CI runners have run this graph at 1 to 2
        heartbeats a second, where QUIET_PULSES alone takes 5 to 10 s.
        """
        deadline = time.monotonic() + timeout_s
        heartbeats_at_call = self.count[Topics.WARA_PS_HEARTBEAT_TOPIC]
        heartbeats_at_last = heartbeats_at_call
        count_at_call = last_count = sum(self.count[t] for t in topics)
        while time.monotonic() < deadline:
            time.sleep(0.05)
            count = sum(self.count[t] for t in topics)
            if count != last_count:
                last_count, heartbeats_at_last = count, self.count[Topics.WARA_PS_HEARTBEAT_TOPIC]
            elif self.count[Topics.WARA_PS_HEARTBEAT_TOPIC] - heartbeats_at_last >= QUIET_PULSES:
                return heartbeats_at_last - heartbeats_at_call
        raise TimeoutError(
            f'{topics} not quiet after {timeout_s} s: {last_count - count_at_call} messages, '
            f'heartbeat {heartbeats_at_call} -> {self.count[Topics.WARA_PS_HEARTBEAT_TOPIC]}')


class FakeVehicle:
    """Publishes the smarc/* vehicle topics at 20 Hz until stopped."""

    def __init__(self, node):
        self.depth = DEPTH
        self.ground_alt = GROUND_ALT
        self._latlon = node.create_publisher(GeoPoint, Topics.POS_LATLON_TOPIC, 10)
        self._depth = node.create_publisher(Float32, Topics.DEPTH_TOPIC, 10)
        self._altitude = node.create_publisher(Float32, Topics.ALTITUDE_TOPIC, 10)
        self._odom = node.create_publisher(Odometry, Topics.ODOM_TOPIC, 10)
        self._timer = node.create_timer(0.05, self._tick)

    def _tick(self):
        self._latlon.publish(GeoPoint(latitude=LAT, longitude=LON, altitude=WATER_ALT))
        self._depth.publish(Float32(data=self.depth))
        self._altitude.publish(Float32(data=self.ground_alt))
        odom = Odometry()
        w, x, y, z = euler2quat(ROLL, PITCH, 0.0)
        odom.pose.pose.orientation.w = w
        odom.pose.pose.orientation.x = x
        odom.pose.pose.orientation.y = y
        odom.pose.pose.orientation.z = z
        self._odom.publish(odom)

    def stop(self):
        self._timer.cancel()


@pytest.fixture
def vehicle(ros_graph):
    node = ros_graph('waraps_vehicle', ROOT, parameter_overrides=[
        Parameter('robot_name', value='sam0'),
        Parameter('agent_type', value='underwater'),
        Parameter('agent_uuid', value='test-uuid'),
        Parameter('pulse_rate', value=PULSE_RATE_HZ),
        Parameter('stale_after_s', value=STALE_AFTER_S),
    ])
    Ros2WarapsVehicle(node)
    return node


def test_robot_name_is_required(ros_graph):
    with pytest.raises(ValueError, match='robot_name'):
        Ros2WarapsVehicle(ros_graph('waraps_vehicle', ROOT))


def test_heartbeat_sensors_and_sensor_info(ros_graph, vehicle):
    FakeVehicle(ros_graph('fake_vehicle', ROOT))
    stick = ros_graph('stick', ROOT)
    stick.create_publisher(String, f'{PREFIX}/acoustic', 10)
    heard = Listener(ros_graph('listener', ROOT), [
        Topics.WARA_PS_HEARTBEAT_TOPIC, Topics.WARA_PS_SENSOR_INFO_TOPIC,
        Topics.WARA_PS_SENSOR_POSITION_TOPIC, Topics.WARA_PS_SENSOR_DEPTH_TOPIC,
        Topics.WARA_PS_SENSOR_ALTITUDE_TOPIC,
        Topics.WARA_PS_SENSOR_ROLL_TOPIC, Topics.WARA_PS_SENSOR_PITCH_TOPIC,
        Topics.WARA_PS_SENSOR_HEADING_TOPIC,
    ])

    hb = wait_for(lambda: heard.last.get(Topics.WARA_PS_HEARTBEAT_TOPIC))
    assert hb['type'] == 'HeartBeat'
    assert hb['name'] == 'sam0'
    assert hb['agent-type'] == 'underwater'
    assert hb['agent-uuid'] == 'test-uuid'
    assert hb['rate'] == PULSE_RATE_HZ
    assert hb['levels'] == ['sensor']

    position = wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_POSITION_TOPIC))
    assert position == {'latitude': LAT, 'longitude': LON, 'altitude': WATER_ALT, 'rostype': 'GeoPoint', 'type': 'GeoPoint'}

    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_DEPTH_TOPIC)) == DEPTH
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_ALTITUDE_TOPIC)) == pytest.approx(GROUND_ALT)
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_ROLL_TOPIC)) == pytest.approx(ROLL)
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_PITCH_TOPIC)) == pytest.approx(PITCH)

    # sensor_info is what is really on the graph: ours, the stick's, not heading (never published).
    expected = ['acoustic', 'altitude', 'depth', 'pitch', 'position', 'roll']
    info = wait_for(lambda: (heard.last.get(Topics.WARA_PS_SENSOR_INFO_TOPIC) or {}).get('sensor-data-provided') == expected
                    and heard.last[Topics.WARA_PS_SENSOR_INFO_TOPIC])
    assert info['sensor-data-provided'] == expected
    assert info['name'] == 'sam0'
    assert heard.count[Topics.WARA_PS_SENSOR_HEADING_TOPIC] == 0


def _fake_officer(node, level):
    """Advertise both execution info topics and publish level on OFFICER_HEALTH_TOPIC every 0.1 s.

    Cancel the returned timer and the health stops; the publishers stay.
    """
    node.create_publisher(String, Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC, 10)
    node.create_publisher(String, Topics.WARA_PS_TST_EXEC_INFO_TOPIC, 10)
    health = node.create_publisher(Int8, Topics.OFFICER_HEALTH_TOPIC, 10)
    return node.create_timer(0.1, lambda: health.publish(Int8(data=level)))


def test_levels_follow_the_officers_health(ros_graph, vehicle):
    heard = Listener(ros_graph('listener', ROOT), [Topics.WARA_PS_HEARTBEAT_TOPIC])
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_HEARTBEAT_TOPIC))['levels'] == ['sensor']

    # An officer in another robot's namespace does not count.
    # Wait 1 s, ten heartbeats at the fixture's 10 Hz; the levels must not change.
    _fake_officer(ros_graph('officer', '/sam1'), Topics.VEHICLE_HEALTH_READY)
    time.sleep(1.0)
    assert heard.last[Topics.WARA_PS_HEARTBEAT_TOPIC]['levels'] == ['sensor']

    # An officer in ERROR still answers commands, so it still counts.
    officer = ros_graph('officer', ROOT)
    pulse = _fake_officer(officer, Topics.VEHICLE_HEALTH_ERROR)
    assert wait_for(lambda: heard.last[Topics.WARA_PS_HEARTBEAT_TOPIC]['levels'] == ['sensor', 'direct execution', 'tst execution'])

    # A stuck officer keeps its execution info publishers on the graph; only its health stops.
    pulse.cancel()
    assert wait_for(lambda: heard.last[Topics.WARA_PS_HEARTBEAT_TOPIC]['levels'] == ['sensor'])
    assert officer.count_publishers(Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC) > 0
    assert officer.count_publishers(Topics.WARA_PS_TST_EXEC_INFO_TOPIC) > 0


def test_nan_and_stale_readings_are_not_published(ros_graph, vehicle):
    sensors = FakeVehicle(ros_graph('fake_vehicle', ROOT))
    heard = Listener(ros_graph('listener', ROOT), [
        Topics.WARA_PS_HEARTBEAT_TOPIC, Topics.WARA_PS_SENSOR_POSITION_TOPIC,
        Topics.WARA_PS_SENSOR_DEPTH_TOPIC, Topics.WARA_PS_SENSOR_ALTITUDE_TOPIC])
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_DEPTH_TOPIC)) == DEPTH
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_POSITION_TOPIC))['altitude'] == WATER_ALT

    sensors.depth = math.nan
    sensors.ground_alt = math.nan
    # A NaN that replaced the reading stops it within a pulse or two; an ignored one would leave
    # the old reading going out for STALE_PULSES.
    assert heard.wait_until_quiet(Topics.WARA_PS_SENSOR_DEPTH_TOPIC,
                                  Topics.WARA_PS_SENSOR_ALTITUDE_TOPIC) < STALE_PULSES
    position_before = heard.count[Topics.WARA_PS_SENSOR_POSITION_TOPIC]
    # Water-level altitude is still fine.
    assert wait_for(lambda: heard.count[Topics.WARA_PS_SENSOR_POSITION_TOPIC] > position_before)
    assert heard.last[Topics.WARA_PS_SENSOR_POSITION_TOPIC]['altitude'] == WATER_ALT

    sensors.stop()
    # The last position goes stale STALE_PULSES after it arrived; on a busy runner it can arrive a few
    # heartbeats late. Quiet is counted in heartbeats, so this also checks the heartbeat never stops.
    assert heard.wait_until_quiet(Topics.WARA_PS_SENSOR_POSITION_TOPIC) <= 2 * STALE_PULSES


def test_health_is_a_sensor_while_fresh(ros_graph, vehicle):
    heard = Listener(ros_graph('listener', ROOT), [
        Topics.WARA_PS_HEARTBEAT_TOPIC, Topics.WARA_PS_SENSOR_INFO_TOPIC, Topics.WARA_PS_SENSOR_HEALTH_TOPIC])
    # No health node: no health sensor.
    assert wait_for(lambda: heard.count[Topics.WARA_PS_SENSOR_INFO_TOPIC] >= 3)
    assert heard.last[Topics.WARA_PS_SENSOR_INFO_TOPIC]['sensor-data-provided'] == []
    assert heard.count[Topics.WARA_PS_SENSOR_HEALTH_TOPIC] == 0

    captain = ros_graph('captain', ROOT)
    health_pub = captain.create_publisher(Int8, Topics.VEHICLE_HEALTH_TOPIC, 10)
    health = {'value': Topics.VEHICLE_HEALTH_WAITING}
    timer = captain.create_timer(0.05, lambda: health_pub.publish(Int8(data=health['value'])))
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_HEALTH_TOPIC) == 'waiting')
    assert wait_for(lambda: heard.last[Topics.WARA_PS_SENSOR_INFO_TOPIC]['sensor-data-provided'] == ['health'])

    health['value'] = Topics.VEHICLE_HEALTH_ERROR
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_HEALTH_TOPIC) == 'error')

    # A value smarc_msgs does not define replaces the last one and is not published.
    health['value'] = 7
    # Replaced, 'error' stops within a pulse or two; kept, it would go out for STALE_PULSES.
    assert heard.wait_until_quiet(Topics.WARA_PS_SENSOR_HEALTH_TOPIC) < STALE_PULSES

    health['value'] = Topics.VEHICLE_HEALTH_READY
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_HEALTH_TOPIC) == 'ready')

    timer.cancel()
    # The last health goes stale STALE_PULSES after it arrived; on a busy runner it can arrive a few
    # heartbeats late.
    assert heard.wait_until_quiet(Topics.WARA_PS_SENSOR_HEALTH_TOPIC) <= 2 * STALE_PULSES


def test_stamps_are_wall_clock_while_the_node_runs_on_sim_time(ros_graph, sim_clock):
    """In the sim the ROS clock is sim time; WARA-PS stamps are UTC epoch seconds."""
    node = ros_graph('waraps_vehicle', ROOT, parameter_overrides=[
        Parameter('robot_name', value='sam0'),
        Parameter('pulse_rate', value=10.0),
        Parameter('use_sim_time', value=True),
    ])
    Ros2WarapsVehicle(node)
    # Odometry too, so the pulse also takes the roll and pitch path.
    FakeVehicle(ros_graph('fake_vehicle', ROOT))
    heard = Listener(ros_graph('listener', ROOT), [
        Topics.WARA_PS_HEARTBEAT_TOPIC, Topics.WARA_PS_SENSOR_INFO_TOPIC, Topics.WARA_PS_SENSOR_ROLL_TOPIC])
    wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_ROLL_TOPIC))
    heard.last.pop(Topics.WARA_PS_SENSOR_INFO_TOPIC, None)
    hb = wait_for(lambda: heard.last.get(Topics.WARA_PS_HEARTBEAT_TOPIC))
    info = wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_INFO_TOPIC))
    assert node.get_clock().now().nanoseconds * 1e-9 < 10000
    assert hb['stamp'] == pytest.approx(time.time(), abs=5.0)
    assert info['stamp'] == pytest.approx(time.time(), abs=5.0)
