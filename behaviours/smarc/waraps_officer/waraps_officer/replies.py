"""The records the officer publishes, and their JSON. No rclpy."""

import json
from dataclasses import dataclass
from enum import Enum

from waraps_officer.tasks import HeardServer, ExecutingTask, TASK_SIGNALS, WaraPSTaskStates

# The officer's own task states that WARA-PS 1.1.2 TaskFeedback calls something else.
_FEEDBACK_STATUS = {
    WaraPSTaskStates.STARTED: 'starting',
    WaraPSTaskStates.RESUMED: 'running',
    WaraPSTaskStates.ENOUGH: 'finished',
    WaraPSTaskStates.ERROR: 'failed',
}


def to_feedback_status(state: str) -> str:
    """The WARA-PS 1.1.2 feedback word for one of the officer's task states. States the spec shares pass through."""
    return _FEEDBACK_STATUS.get(state, state)


@dataclass(frozen=True)
class ExecReply:
    """The reply to a ping, a query-task or an accepted signal-unit: those commands are not in the spec."""
    agent_uuid: str
    com_uuid: str
    response: str
    task_uuid: str | None = None

    def document(self) -> dict:
        body = {
            'agent-uuid': self.agent_uuid,
            'com-uuid': self.com_uuid,
            'response': self.response,
        }
        # Only a query-task reply has a task.
        if self.task_uuid is not None:
            body['task-uuid'] = self.task_uuid
        return body


class TaskResponse(Enum):
    """WARA-PS 1.1.2 TaskResponse."""
    RUNNING = 'running'
    FAILED = 'failed'
    FINISHED = 'finished'


@dataclass(frozen=True)
class TaskReply:
    """WARA-PS 1.1.2 TaskResponsePayload: a task started, was refused, failed or finished."""
    agent_uuid: str
    com_uuid: str
    task_uuid: str
    response: TaskResponse
    fail_reason: str = ''

    def document(self) -> dict:
        body = {
            'agent-uuid': self.agent_uuid,
            'com-uuid': self.com_uuid,
            'task-uuid': self.task_uuid,
            'response': self.response.value,
        }
        # The spec sends fail-reason and response-to together, and only on failed.
        if self.response is TaskResponse.FAILED:
            body['fail-reason'] = self.fail_reason
            body['response-to'] = self.com_uuid
        return body


@dataclass(frozen=True)
class Feedback:
    """WARA-PS 1.1.2 TaskFeedbackPayload, plus the server's feedback text. status is the officer's own state."""
    agent_uuid: str
    com_uuid: str
    task_uuid: str
    feedback: str
    status: str
    tst_uuid: str | None = None

    def document(self) -> dict:
        body = {
            'agent-uuid': self.agent_uuid,
            'com-uuid': self.com_uuid,
            'task-uuid': self.task_uuid,
            'feedback': self.feedback,
            'status': to_feedback_status(self.status),
        }
        # A direct task has no TST, so the key is left out.
        if self.tst_uuid is not None:
            body['tst-uuid'] = self.tst_uuid
        return body


@dataclass(frozen=True)
class AvailableRow:
    name: str
    signals: tuple[str, ...]
    last_seen: float
    ros_name: str

    def document(self) -> dict:
        return {
            'name': self.name,
            'signals': list(self.signals),
            'last_seen': self.last_seen,
            'ros_name': self.ros_name,
        }


# A row's task-status: WARA-PS 1.1.2 TaskStatus is planning, running or paused. A task
# whose cancel waits for its server keeps aborted or enough: that is our own addition.
_ROW_STATUS = {
    WaraPSTaskStates.STARTED: 'planning',
    WaraPSTaskStates.RESUMED: 'running',
}
# task-ttf when there is no estimate.
_NO_TTF = -1


@dataclass(frozen=True)
class ExecutingRow:
    """WARA-PS 1.1.2 ExecutingTask, plus description and tst-uuid. status is the officer's own state.

    tst_uuid is the TST a leaf belongs to, None for a direct task. The swarm spec tags a
    Sub-Task's row with its Parent the same way (parent-task-uuid).
    """
    task_uuid: str
    task_name: str
    status: str
    description: str
    tst_uuid: str | None = None

    def document(self) -> dict:
        word = _ROW_STATUS.get(self.status, self.status)
        body = {
            'task-uuid': self.task_uuid,
            'task-name': self.task_name,
            'task-status': word,
            'description': self.description,
        }
        # The spec leaves task-ttf out while planning, and needs it otherwise.
        if self.status != WaraPSTaskStates.STARTED:
            body['task-ttf'] = _NO_TTF
        if self.tst_uuid is not None:
            body['tst-uuid'] = self.tst_uuid
        return body


# A TST row's tst-status while its leaves answer their cancels, by how the TST will end: the
# same words a stopping task row carries. The spec does not define TST rows.
_TST_STOPPING_STATUS = {
    TaskResponse.FINISHED: WaraPSTaskStates.ENOUGH,
    TaskResponse.FAILED: WaraPSTaskStates.ABORTED,
}


@dataclass(frozen=True)
class TstRow:
    """A TST whose final response has not been sent. end_response is None while it can still start leaves."""
    tst_uuid: str
    end_response: TaskResponse | None

    def document(self) -> dict:
        if self.end_response is None:
            return {'tst-uuid': self.tst_uuid, 'tst-status': WaraPSTaskStates.RUNNING}
        return {'tst-uuid': self.tst_uuid, 'tst-status': _TST_STOPPING_STATUS[self.end_response]}


@dataclass(frozen=True)
class DirectExecutionInfo:
    """The document on WARA_PS_DIRECT_EXECUTION_INFO_TOPIC: every task the officer runs.

    A TST's leaves are tasks like any other (same servers, same signals), so they are listed
    here too, tagged with their tst-uuid.
    """
    name: str
    rate: float
    stamp: float
    available: tuple[AvailableRow, ...]
    executing: tuple[ExecutingRow, ...]

    def document(self) -> dict:
        return {
            'name': self.name,
            'rate': self.rate,
            'type': 'DirectExecutionInfo',
            'stamp': self.stamp,
            'tasks-available': [row.document() for row in self.available],
            'tasks-executing': [row.document() for row in self.executing],
        }


@dataclass(frozen=True)
class TstExecutionInfo:
    """The document on WARA_PS_TST_EXEC_INFO_TOPIC: one row per TST whose final response has not been sent.

    A TST's leaves are rows in the direct info.
    """
    name: str
    rate: float
    stamp: float
    executing: tuple[TstRow, ...]

    def document(self) -> dict:
        return {
            'name': self.name,
            'rate': self.rate,
            'type': 'TSTExecutionInfo',
            'stamp': self.stamp,
            'tsts-executing': [row.document() for row in self.executing],
        }


@dataclass(frozen=True)
class ServiceRow:
    """A heartbeating service, in services-available, or one whose running heartbeat is on, in services-executing."""
    name: str
    last_seen: float
    ros_name: str

    def document(self) -> dict:
        return {
            'name': self.name,
            'last_seen': self.last_seen,
            'ros_name': self.ros_name,
        }


@dataclass(frozen=True)
class ServiceExecutionInfo:
    """The execution info for services, on its own topic.

    WARA-PS has no services, so they stay out of tasks-available.
    """
    name: str
    rate: float
    stamp: float
    available: tuple[ServiceRow, ...]
    executing: tuple[ServiceRow, ...]

    def document(self) -> dict:
        return {
            'name': self.name,
            'rate': self.rate,
            'type': 'ServiceExecutionInfo',
            'stamp': self.stamp,
            'services-available': [row.document() for row in self.available],
            'services-executing': [row.document() for row in self.executing],
        }


@dataclass(frozen=True)
class ServiceFeedback:
    """What a service sent with send_feedback. task-uuid is the request it was about, None before any request was accepted."""
    agent_uuid: str
    task_uuid: str | None
    name: str
    feedback: str

    def document(self) -> dict:
        return {
            'agent-uuid': self.agent_uuid,
            'task-uuid': self.task_uuid,
            'name': self.name,
            'feedback': self.feedback,
        }


def direct_execution_info(
    name: str,
    rate_hz: float,
    stamp_s: float,
    available: list[HeardServer],
    executing: list[ExecutingTask],
) -> DirectExecutionInfo:
    """Build the DirectExecutionInfo stamped stamp_s from the heard servers in available and the tasks in executing."""
    return DirectExecutionInfo(
        name=name,
        rate=rate_hz,
        stamp=stamp_s,
        available=tuple(AvailableRow(task.name, TASK_SIGNALS, task.last_seen, task.ros_name) for task in available),
        executing=tuple(_executing_row(task) for task in executing),
    )


def executing_tasks(executing: list[ExecutingTask]) -> list[ExecutingRow]:
    return [_executing_row(task) for task in executing]


def _executing_row(task: ExecutingTask) -> ExecutingRow:
    return ExecutingRow(task.uuid, task.name, task.status, task.description, task.tst_uuid)


def dumps(
    payload: ExecReply | TaskReply | Feedback | DirectExecutionInfo | TstExecutionInfo | ServiceExecutionInfo
    | ServiceFeedback | list[ExecutingRow],
) -> str:
    """The JSON document for one published record. The executing-tasks topic carries a bare list of rows."""
    if isinstance(payload, list):
        return json.dumps([row.document() for row in payload])
    return json.dumps(payload.document())
