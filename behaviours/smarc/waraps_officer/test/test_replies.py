"""The published records and the JSON WARA-PS reads."""

import json

import pytest

from waraps_officer.replies import (
    ExecReply,
    ExecutionInfoKind,
    Feedback,
    ServiceExecutionInfo,
    ServiceFeedback,
    ServiceRow,
    TaskReply,
    TaskResponse,
    dumps,
    execution_info,
)
from waraps_officer.tasks import HeardServer, WaraPSTaskStates


def test_replies_and_feedback_documents():
    assert json.loads(dumps(ExecReply('a', 'c', 'ok')))['response-to'] == 'c'
    with_tst = json.loads(dumps(Feedback('agent', 'c', 't', 'hi', 'running', 'm')))
    assert with_tst['tst-uuid'] == 'm'
    direct = json.loads(dumps(Feedback('agent', 'c', 't', 'hi', 'running')))
    assert direct == {'agent-uuid': 'agent', 'com-uuid': 'c', 'task-uuid': 't', 'feedback': 'hi', 'status': 'running'}


@pytest.mark.parametrize('state, word', [
    (WaraPSTaskStates.STARTED, 'planning'),
    (WaraPSTaskStates.RUNNING, 'running'),
    (WaraPSTaskStates.PAUSED, 'paused'),
    (WaraPSTaskStates.RESUMED, 'running'),
    (WaraPSTaskStates.ENOUGH, 'finished'),
    (WaraPSTaskStates.ABORTED, 'aborted'),
    (WaraPSTaskStates.ERROR, 'failed'),
    (WaraPSTaskStates.FINISHED, 'finished'),
])
def test_feedback_status_is_the_wara_ps_word(state, word):
    assert json.loads(dumps(Feedback('a', 'c', 't', '', state)))['status'] == word


def test_task_replies_are_the_wara_ps_task_response():
    running = json.loads(dumps(TaskReply('a', 'c', 't', TaskResponse.RUNNING)))
    assert running == {'agent-uuid': 'a', 'com-uuid': 'c', 'task-uuid': 't', 'response': 'running'}
    finished = json.loads(dumps(TaskReply('a', 'c', 't', TaskResponse.FINISHED)))
    assert finished == {'agent-uuid': 'a', 'com-uuid': 'c', 'task-uuid': 't', 'response': 'finished'}
    failed = json.loads(dumps(TaskReply('a', 'c', 't', TaskResponse.FAILED, 'busy')))
    assert failed == {'agent-uuid': 'a', 'com-uuid': 'c', 'task-uuid': 't', 'response': 'failed',
                      'fail-reason': 'busy', 'response-to': 'c'}


def test_execution_info_type_is_the_wara_ps_word():
    available = [HeardServer('move-to', '/sam0/move_to', 3.0)]
    direct = json.loads(dumps(execution_info(ExecutionInfoKind.DIRECT, 'sam0', 1.0, 4.0, available, [])))
    tst = json.loads(dumps(execution_info(ExecutionInfoKind.TST, 'sam0', 1.0, 4.0, available, [])))
    assert direct['type'] == 'DirectExecutionInfo'
    assert tst['type'] == 'TSTExecutionInfo'
    assert tst['tasks-available'] == direct['tasks-available']


def test_service_info_and_feedback_documents():
    row = ServiceRow('fence-keeper', 3.0, '/sam0/fence_keeper')
    info = json.loads(dumps(ServiceExecutionInfo('sam0', 1.0, 4.0, (row,), ())))
    assert info == {'name': 'sam0', 'rate': 1.0, 'type': 'ServiceExecutionInfo', 'stamp': 4.0,
                    'services-available': [{'name': 'fence-keeper', 'last_seen': 3.0, 'ros_name': '/sam0/fence_keeper'}],
                    'services-executing': []}
    feedback = json.loads(dumps(ServiceFeedback('a', None, 'fence-keeper', 'up')))
    assert feedback == {'agent-uuid': 'a', 'task-uuid': None, 'name': 'fence-keeper', 'feedback': 'up'}
