"""Payload shapes, with no ROS running."""

import json
import math

import pytest
from smarc_msgs.msg import Topics

from waraps_officer.level1 import (
    Agent,
    agent_levels,
    all_finite,
    fresh,
    HEALTH_WORDS,
    health_json,
    heartbeat_json,
    position_json,
    scalar_json,
    sensor_info_json,
)

AGENT = Agent(agent_type='underwater', agent_uuid='abc-123', name='sam0', rate_hz=2.0)


def test_scalar_is_a_json_number():
    assert json.loads(scalar_json(12.5)) == 12.5
    assert json.loads(scalar_json(3)) == 3.0


def test_position_is_a_geopoint():
    assert json.loads(position_json(58.8, 17.6, -2.5)) == {
        'latitude': 58.8, 'longitude': 17.6, 'altitude': -2.5, 'rostype': 'GeoPoint', 'type': 'GeoPoint'}


def test_heartbeat_shape():
    hb = json.loads(heartbeat_json(AGENT, ['sensor', 'direct execution'], 1700000000.5))
    assert hb == {
        'agent-type': 'underwater',
        'agent-uuid': 'abc-123',
        'levels': ['sensor', 'direct execution'],
        'name': 'sam0',
        'rate': 2.0,
        'stamp': 1700000000.5,
        'type': 'HeartBeat',
    }


def test_sensor_info_shape():
    info = json.loads(sensor_info_json(AGENT, ['depth', 'position'], 12.0))
    assert info == {
        'name': 'sam0',
        'rate': 2.0,
        'sensor-data-provided': ['depth', 'position'],
        'stamp': 12.0,
        'type': 'SensorInfo',
    }


@pytest.mark.parametrize('direct, tst, expected', [
    (False, False, ['sensor']),
    (True, False, ['sensor', 'direct execution']),
    (False, True, ['sensor', 'tst execution']),
    (True, True, ['sensor', 'direct execution', 'tst execution']),
])
def test_levels_follow_who_is_there(direct, tst, expected):
    assert agent_levels(direct, tst) == expected


def test_finite_rejects_nan_inf_and_non_numbers():
    assert all_finite(1.0, -2, 0.0)
    assert not all_finite(math.nan)
    assert not all_finite(1.0, math.inf)
    assert not all_finite(None)
    assert not all_finite('1.0')


def test_fresh_window():
    assert fresh(stamp_s=100.0, now_s=105.0, stale_after_s=10.0)
    assert fresh(stamp_s=100.0, now_s=110.0, stale_after_s=10.0)
    assert not fresh(stamp_s=100.0, now_s=110.1, stale_after_s=10.0)
    assert not fresh(stamp_s=None, now_s=110.0, stale_after_s=10.0)
    assert not fresh(stamp_s=200.0, now_s=110.0, stale_after_s=10.0)   # from the future (sim time reset)


@pytest.mark.parametrize('health, word', [
    (Topics.VEHICLE_HEALTH_READY, 'ready'),
    (Topics.VEHICLE_HEALTH_WAITING, 'waiting'),
    (Topics.VEHICLE_HEALTH_ERROR, 'error'),
])
def test_health_is_a_json_word(health, word):
    assert json.loads(health_json(health)) == word


@pytest.mark.parametrize('health', [3, -1, 127])
def test_unknown_health_has_no_payload(health):
    assert health_json(health) is None


def test_every_vehicle_health_level_has_a_sensor_word():
    """A health level added to smarc_msgs needs a word in HEALTH_WORDS, or that vehicle's health goes silent."""
    levels = {
        name: value
        for name, value in vars(Topics).items()
        if name.startswith('VEHICLE_HEALTH_') and isinstance(value, int)
    }
    assert levels, 'no VEHICLE_HEALTH_* levels found in smarc_msgs Topics'
    missing = sorted(name for name, value in levels.items() if value not in HEALTH_WORDS)
    assert not missing, f'add these to level1.HEALTH_WORDS: {missing}'
