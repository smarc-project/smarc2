"""WARA-PS task names and the officer's records. No rclpy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Only for the hint: this module stays free of rclpy at run time.
    from smarc_action_base.gentler_action_client import GentlerActionClient


class WaraPSTaskStates:
    STARTED = 'started'
    RUNNING = 'running'
    PAUSED = 'paused'
    RESUMED = 'resumed'
    ENOUGH = 'enough'
    ABORTED = 'aborted'
    ERROR = 'error'
    FINISHED = 'finished'


class WaraPSCommandSignals:
    ABORT = '$abort'
    ENOUGH = '$enough'
    PAUSE = '$pause'
    CONTINUE = '$continue'


TASK_SIGNALS = (
    WaraPSCommandSignals.ABORT,
    WaraPSCommandSignals.ENOUGH,
    WaraPSCommandSignals.PAUSE,
    WaraPSCommandSignals.CONTINUE,
)


def waraps_name(ros_name: str) -> str:
    """The name WARA-PS uses for an action server or a service.

    The heartbeat carries the ROS name (``/sam0/move_to``, ``/sam/smarc/srv/geofence``).
    The GUI sends the last segment with underscores written as hyphens.
    """
    return ros_name.rstrip('/').split('/')[-1].replace('_', '-')


@dataclass(frozen=True)
class HeardServer:
    """An action server or a service the officer heard heartbeat. Both heartbeat the same thing: the ROS name."""
    name: str
    ros_name: str
    last_seen: float


def record_from_heartbeat(ros_name: str, now_s: float) -> HeardServer | None:
    """The record for one heartbeat, or None when it carried no name."""
    ros_name = (ros_name or '').strip()
    if not ros_name:
        return None
    return HeardServer(waraps_name(ros_name), ros_name, now_s)


def find_by_name(heard: dict[str, HeardServer], name: str) -> HeardServer | None:
    """The heard server or service a WARA-PS command names."""
    return next((item for item in heard.values() if item.name == name), None)


def forget_silent(
    heard: dict[str, HeardServer],
    now_s: float,
    liveliness_s: float,
    keep: frozenset[str] = frozenset(),
) -> None:
    """Drop what has not heartbeat for liveliness_s, except the ROS names in keep."""
    stale = [ros_name for ros_name, item in heard.items()
             if now_s - item.last_seen > liveliness_s and ros_name not in keep]
    for ros_name in stale:
        heard.pop(ros_name)


@dataclass
class ExecutingTask:
    uuid: str
    name: str
    ros_name: str
    params: dict
    description: str
    status: str
    client: GentlerActionClient
    com_uuid: str
    tst_uuid: str | None
    stop_reason: str | None = None
    cancel_refused: bool = False
