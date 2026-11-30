"""WARA-PS exec and TST commands, parsed into dataclasses. No rclpy.

The command words (``ping``, ``start-task``, ``seq``, ...) are the WARA-PS
protocol's own, so they stay strings here; the officer gets a ``StartTask``,
a ``Mission``, or a ``Rejection`` carrying the fail-reason. Signals
(``$abort``, ``$pause``, ...) go through as the WARA-PS strings in
``tasks.WaraPSCommandSignals``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass

from waraps_officer.tasks import TASK_SIGNALS

DEFAULT_MISSION_TIMEOUT_S = 1800.0


def parse_json_object(text: str) -> dict:
    """The JSON object a String carried, or {} when it is not one: a command parser then rejects it with a reason."""
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


@dataclass(frozen=True)
class Rejection:
    """A command the officer will not run. task_uuid is the start-tst's tst-uuid, or empty when the command has none."""
    com_uuid: str
    task_uuid: str
    reason: str


@dataclass(frozen=True)
class Ping:
    com_uuid: str


@dataclass(frozen=True)
class StartTask:
    com_uuid: str
    task_uuid: str
    name: str
    params: dict
    description: str


@dataclass(frozen=True)
class CallService:
    """A service command: call the service with this envelope. The envelope is the
    command's task object as sent, with the command's task-uuid in it."""
    com_uuid: str
    task_uuid: str
    name: str
    envelope: dict


@dataclass(frozen=True)
class SignalTask:
    com_uuid: str
    task_uuid: str
    signal: str


@dataclass(frozen=True)
class SignalUnit:
    com_uuid: str
    signal: str


@dataclass(frozen=True)
class QueryTask:
    com_uuid: str
    task_uuid: str


@dataclass(frozen=True)
class Leaf:
    task_uuid: str
    name: str
    params: dict
    description: str


@dataclass(frozen=True)
class Seq:
    children: tuple[Leaf | Seq | Conc, ...]


@dataclass(frozen=True)
class Conc:
    children: tuple[Leaf | Seq | Conc, ...]
    stop_on_first: bool


@dataclass(frozen=True)
class Mission:
    com_uuid: str
    tst_uuid: str
    timeout_s: float
    root: Seq | Conc


def parse_exec_command(command: dict) -> Rejection | Ping | QueryTask | SignalTask | SignalUnit | StartTask:
    com_uuid = command.get('com-uuid', '')
    task_uuid = command.get('task-uuid', '')
    if command.get('command') is None:
        return Rejection(com_uuid, task_uuid, "missing 'command' key")
    kind = command['command']

    if kind == 'ping':
        return Ping(com_uuid)
    if kind == 'query-task':
        if 'task-uuid' not in command:
            return Rejection(com_uuid, task_uuid, "missing 'task-uuid'")
        return QueryTask(com_uuid, command['task-uuid'])
    if kind == 'signal-task':
        if 'task-uuid' not in command:
            return Rejection(com_uuid, task_uuid, "missing 'task-uuid'")
        signal = command.get('signal')
        if signal not in TASK_SIGNALS:
            return Rejection(com_uuid, task_uuid, 'invalid signal')
        return SignalTask(com_uuid, command['task-uuid'], signal)
    if kind == 'signal-unit':
        return _parse_signal_unit(command, com_uuid)
    if kind != 'start-task':
        return Rejection(com_uuid, task_uuid, f'unknown command: {kind}')

    task = command.get('task')
    if not isinstance(task, dict) or 'name' not in task or 'task-uuid' not in command:
        return Rejection(com_uuid, task_uuid, "start-task needs 'task-uuid' and a 'task' with a 'name'")
    name = _action_name(task, com_uuid, task_uuid)
    if isinstance(name, Rejection):
        return name
    params = task['params'] if isinstance(task.get('params'), dict) else {}
    return StartTask(
        com_uuid=com_uuid,
        task_uuid=command['task-uuid'],
        name=name,
        params=params,
        description=task.get('description', ''),
    )


def parse_service_command(command: dict) -> Rejection | CallService:
    """A service command has a start-task's shape on its own topic, so it needs no 'command' word.

    The task object goes to the service whole (name, agents, params, whatever the
    sender put in), because what it means is the service's business.
    """
    com_uuid = command.get('com-uuid', '')
    task_uuid = command.get('task-uuid', '')
    task = command.get('task')
    if not isinstance(task, dict) or not task.get('name') or 'task-uuid' not in command:
        return Rejection(com_uuid, task_uuid, "a service command needs 'task-uuid' and a 'task' with a 'name'")
    return CallService(com_uuid, task_uuid, task['name'], {**task, 'task-uuid': task_uuid})


def parse_tst(command: dict) -> Rejection | SignalUnit | Mission:
    com_uuid = command.get('com-uuid', '')
    if command.get('command') is None:
        return Rejection(com_uuid, '', "missing 'command' key")
    kind = command['command']
    if kind == 'signal-unit':
        return _parse_signal_unit(command, com_uuid)
    if kind != 'start-tst':
        return Rejection(com_uuid, '', f'unknown command: {kind}')

    tst = command.get('tst')
    if not isinstance(tst, dict):
        return Rejection(com_uuid, '', "missing 'tst'")
    tst_uuid = tst.get('tst-uuid', '')
    if tst.get('name') not in ('seq', 'conc'):
        return Rejection(com_uuid, tst_uuid, 'tst root must be seq or conc')

    params = tst.get('params')
    timeout = params.get('timeout', DEFAULT_MISSION_TIMEOUT_S) if isinstance(params, dict) else DEFAULT_MISSION_TIMEOUT_S
    try:
        timeout = float(timeout)
    except (TypeError, ValueError):
        return Rejection(com_uuid, tst_uuid, 'mission timeout should be a number of seconds')

    root = _parse_subtree(tst, {}, com_uuid, tst_uuid)
    if isinstance(root, Rejection):
        return root
    return Mission(com_uuid, tst_uuid, timeout, root)


def leaves(node: Leaf | Seq | Conc) -> Iterator[Leaf]:
    if isinstance(node, Leaf):
        yield node
        return
    for child in node.children:
        yield from leaves(child)


def _parse_signal_unit(command: dict, com_uuid: str) -> SignalUnit | Rejection:
    """signal-unit is valid on both the exec and the TST topic."""
    signal = command.get('signal')
    if signal not in TASK_SIGNALS:
        return Rejection(com_uuid, '', 'invalid signal')
    return SignalUnit(com_uuid, signal)


def _action_name(task: dict, com_uuid: str, task_uuid: str) -> str | Rejection:
    """The action to start. A custom-task names it in params.action-name instead of name."""
    name = task.get('name')
    if name != 'custom-task':
        return name
    params = task.get('params')
    if not isinstance(params, dict) or not params.get('action-name'):
        return Rejection(com_uuid, task_uuid, "custom-task missing 'action-name' in params")
    return params['action-name']


def _parse_subtree(task: dict, inherited: dict, com_uuid: str, tst_uuid: str) -> Leaf | Seq | Conc | Rejection:
    """A seq, a conc, or a leaf. common-params flow down; a leaf's own params win.

    A rejection anywhere in the tree answers the start-tst, so it carries the tst-uuid.
    """
    if not isinstance(task, dict) or 'name' not in task:
        return Rejection(com_uuid, tst_uuid, 'malformed task in mission')
    name = task['name']
    # A task that has children must be a seq or a conc.
    if name in ('seq', 'conc') or 'children' in task:
        if name not in ('seq', 'conc'):
            return Rejection(com_uuid, tst_uuid, 'malformed task in mission')
        children = task.get('children')
        if not isinstance(children, list):
            return Rejection(com_uuid, tst_uuid, f"{name} without a 'children' list")
        # An empty seq or conc means the mission was sent before it was fully planned.
        # Running the rest would do something nobody planned, so the whole TST is refused.
        if not children:
            return Rejection(com_uuid, tst_uuid, 'empty seq or conc in mission')
        merged = dict(inherited)
        if isinstance(task.get('common-params'), dict):
            merged.update(task['common-params'])
        built = []
        for child in children:
            parsed = _parse_subtree(child, merged, com_uuid, tst_uuid)
            # One bad leaf rejects the whole mission: half a TST is not what the operator sent.
            if isinstance(parsed, Rejection):
                return parsed
            built.append(parsed)
        if name == 'conc':
            params = task.get('params') if isinstance(task.get('params'), dict) else {}
            return Conc(tuple(built), params.get('stop-on-first') is True)
        return Seq(tuple(built))

    if 'task-uuid' not in task:
        return Rejection(com_uuid, tst_uuid, 'malformed task in mission')
    action = _action_name(task, com_uuid, tst_uuid)
    if isinstance(action, Rejection):
        return action
    params = dict(inherited)
    if isinstance(task.get('params'), dict):
        params.update(task['params'])
    return Leaf(
        task_uuid=task['task-uuid'],
        name=action,
        params=params,
        description=task.get('description', ''),
    )
