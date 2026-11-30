"""WARA-PS level 1 payloads. Pure; no rclpy.

Everything the vehicle node puts on the wire is built here, so the shapes
are tested without a ROS graph. Every payload is ``json.dumps`` output; the
bridge forwards it unchanged.
"""

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass

from smarc_msgs.msg import Topics

SENSOR_LEVEL = 'sensor'
DIRECT_EXECUTION_LEVEL = 'direct_execution'
TST_EXECUTION_LEVEL = 'tst_execution'

# What each smarc vehicle health value is called on WARA-PS.
HEALTH_WORDS = {
    Topics.VEHICLE_HEALTH_READY: 'ready',
    Topics.VEHICLE_HEALTH_WAITING: 'waiting',
    Topics.VEHICLE_HEALTH_ERROR: 'error',
}


@dataclass(frozen=True)
class Agent:
    """Who this heartbeat is about."""
    agent_type: str
    agent_uuid: str
    name: str
    rate_hz: float


@dataclass(frozen=True)
class Reading:
    """One number from a vehicle topic and when it arrived (ROS seconds)."""
    value: float
    stamp_s: float


@dataclass(frozen=True)
class LatLon:
    """A GeoPoint. ``altitude`` is relative to the water level, not the ground below."""
    latitude: float
    longitude: float
    altitude: float
    stamp_s: float


def all_finite(*values: object) -> bool:
    return all(isinstance(v, (int, float)) and math.isfinite(v) for v in values)


def fresh(stamp_s: float | None, now_s: float, stale_after_s: float) -> bool:
    """True while a reading stamped ``stamp_s`` is young enough to publish."""
    return stamp_s is not None and 0.0 <= now_s - stamp_s <= stale_after_s


def agent_levels(direct_execution: bool, tst_execution: bool) -> list[str]:
    out = [SENSOR_LEVEL]
    if direct_execution:
        out.append(DIRECT_EXECUTION_LEVEL)
    if tst_execution:
        out.append(TST_EXECUTION_LEVEL)
    return out


def scalar_json(value: float) -> str:
    return json.dumps(float(value))


def health_json(health: int) -> str | None:
    """The health sensor payload, or None for a value smarc_msgs does not define."""
    word = HEALTH_WORDS.get(health)
    return None if word is None else json.dumps(word)


def position_json(latitude: float, longitude: float, altitude: float) -> str:
    return json.dumps({
        'latitude': float(latitude),
        'longitude': float(longitude),
        'altitude': float(altitude),
        'type': 'GeoPoint',
    })


def heartbeat_json(agent: Agent, levels: Sequence[str], stamp_s: float) -> str:
    return json.dumps({
        'agent-type': agent.agent_type,
        'agent-uuid': agent.agent_uuid,
        'levels': list(levels),
        'name': agent.name,
        'rate': agent.rate_hz,
        'stamp': stamp_s,
        'type': 'HeartBeat',
    })


def sensor_info_json(agent: Agent, sensor_names: Sequence[str], stamp_s: float) -> str:
    return json.dumps({
        'name': agent.name,
        'rate': agent.rate_hz,
        'sensor-data-provided': list(sensor_names),
        'stamp': stamp_s,
        'type': 'SensorInfo',
    })
