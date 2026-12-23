"""The published records and the JSON WARA-PS reads."""

import json

import pytest

from waraps_officer.replies import (
    ExecReply,
    ExecutingRow,
    ExecutionInfo,
    ExecutionInfoKind,
    Feedback,
    ServiceExecutionInfo,
    ServiceFeedback,
    ServiceRow,
    TaskReply,
    TaskResponse,
    TstRow,
    dumps,
    execution_info,
    to_feedback_status,
)
from waraps_officer.tasks import HeardServer, WaraPSTaskStates


def test_replies_and_feedback_documents():
    assert json.loads(dumps(ExecReply('a', 'c', 'pong'))) == {'agent-uuid': 'a', 'com-uuid': 'c', 'response': 'pong'}
    queried = json.loads(dumps(ExecReply('a', 'c', 'planning', 't')))
    assert queried == {'agent-uuid': 'a', 'com-uuid': 'c', 'response': 'planning', 'task-uuid': 't'}
    with_tst = json.loads(dumps(Feedback('agent', 'c', 't', 'hi', 'running', 'm')))
    assert with_tst['tst-uuid'] == 'm'
    direct = json.loads(dumps(Feedback('agent', 'c', 't', 'hi', 'running')))
    assert direct == {'agent-uuid': 'agent', 'com-uuid': 'c', 'task-uuid': 't', 'feedback': 'hi', 'status': 'running'}


@pytest.mark.parametrize('state, word', [
    (WaraPSTaskStates.STARTED, 'starting'),
    (WaraPSTaskStates.RUNNING, 'running'),
    (WaraPSTaskStates.PAUSED, 'paused'),
    (WaraPSTaskStates.RESUMED, 'running'),
    (WaraPSTaskStates.ENOUGH, 'finished'),
    (WaraPSTaskStates.ABORTED, 'aborted'),
    (WaraPSTaskStates.ERROR, 'failed'),
    (WaraPSTaskStates.FINISHED, 'finished'),
])
def test_feedback_status_is_the_wara_ps_word(state, word):
    assert to_feedback_status(state) == word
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
    direct = json.loads(dumps(execution_info('sam0', 1.0, 4.0, available, [])))
    tst = json.loads(dumps(ExecutionInfo('sam0', 1.0, ExecutionInfoKind.TST, 4.0)))
    assert direct['type'] == 'DirectExecutionInfo'
    assert tst['type'] == 'TSTExecutionInfo'


def test_the_tst_info_lists_the_tsts_and_no_tasks():
    rows = (TstRow('m', None),)
    tst = json.loads(dumps(ExecutionInfo('sam0', 1.0, ExecutionInfoKind.TST, 4.0, tsts=rows)))
    assert tst == {'name': 'sam0', 'rate': 1.0, 'type': 'TSTExecutionInfo', 'stamp': 4.0,
                   'tsts-executing': [{'tst-uuid': 'm', 'tst-status': 'running'}]}


def test_a_stopping_tst_row_says_how_it_will_end_in_the_task_rows_words():
    assert TstRow('m', TaskResponse.FAILED).document() == {'tst-uuid': 'm', 'tst-status': 'aborted'}
    assert TstRow('m', TaskResponse.FINISHED).document() == {'tst-uuid': 'm', 'tst-status': 'enough'}


def test_only_a_tst_leafs_row_carries_tst_uuid():
    leaf = ExecutingRow('a', 'move-to', WaraPSTaskStates.RESUMED, 'go', tst_uuid='m').document()
    direct = ExecutingRow('t1', 'move-to', WaraPSTaskStates.RESUMED, 'go').document()
    assert leaf['tst-uuid'] == 'm'
    assert 'tst-uuid' not in direct


def test_service_info_and_feedback_documents():
    row = ServiceRow('fence-keeper', 3.0, '/sam0/fence_keeper')
    info = json.loads(dumps(ServiceExecutionInfo('sam0', 1.0, 4.0, (row,), ())))
    assert info == {'name': 'sam0', 'rate': 1.0, 'type': 'ServiceExecutionInfo', 'stamp': 4.0,
                    'services-available': [{'name': 'fence-keeper', 'last_seen': 3.0, 'ros_name': '/sam0/fence_keeper'}],
                    'services-executing': []}
    feedback = json.loads(dumps(ServiceFeedback('a', None, 'fence-keeper', 'up')))
    assert feedback == {'agent-uuid': 'a', 'task-uuid': None, 'name': 'fence-keeper', 'feedback': 'up'}


@pytest.mark.parametrize('state, word, ttf', [
    (WaraPSTaskStates.STARTED, 'planning', None),
    (WaraPSTaskStates.RUNNING, 'running', -1),
    (WaraPSTaskStates.RESUMED, 'running', -1),
    (WaraPSTaskStates.PAUSED, 'paused', -1),
    (WaraPSTaskStates.ABORTED, 'aborted', -1),
    (WaraPSTaskStates.ENOUGH, 'enough', -1),
])
def test_an_executing_row_is_the_wara_ps_executing_task(state, word, ttf):
    row = json.loads(dumps([ExecutingRow('t', 'move-to', state, 'go')]))[0]
    expected = {'task-uuid': 't', 'task-name': 'move-to', 'task-status': word, 'description': 'go'}
    if ttf is not None:
        expected['task-ttf'] = ttf
    assert row == expected
