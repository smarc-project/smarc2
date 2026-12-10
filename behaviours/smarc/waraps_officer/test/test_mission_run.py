"""A running TST: what starts, what gets cancelled, and when it is over."""

from waraps_officer.commands import parse_tst
from waraps_officer.mission_run import ActiveMission, next_after_leaf, start_run
from waraps_officer.replies import TaskReply, TaskResponse


def test_stop_on_first_cancels_the_sibling_after_a_seq_runs_in_order():
    mission = parse_tst({
        'command': 'start-tst', 'com-uuid': 'c',
        'tst': {
            'name': 'conc', 'params': {'stop-on-first': True}, 'children': [
                {'name': 'seq', 'children': [
                    {'name': 'move-to', 'task-uuid': 'a'},
                    {'name': 'move-to', 'task-uuid': 'b'},
                ]},
                {'name': 'wait', 'task-uuid': 'c'},
            ],
        },
    })
    run, first_steps = start_run(mission.root)
    assert [leaf.task_uuid for leaf in first_steps.start] == ['a', 'c']
    nxt = next_after_leaf(run, 'a', 'finished')
    assert [leaf.task_uuid for leaf in nxt.start] == ['b']
    assert nxt.cancel == ()
    assert nxt.done is False
    stopped = next_after_leaf(run, 'b', 'finished')
    assert stopped.start == ()
    assert stopped.cancel == ('c',)
    assert stopped.done is False
    ended = next_after_leaf(run, 'c', 'enough')
    assert ended.done is True
    assert ended.cancel == ()


def _two_leaf_seq(started_s: float = 0.0) -> ActiveMission:
    mission = parse_tst({
        'command': 'start-tst', 'com-uuid': 'cmd',
        'tst': {'name': 'seq', 'tst-uuid': 'tst', 'params': {'timeout': 10}, 'children': [
            {'name': 'move-to', 'task-uuid': 'a'},
            {'name': 'move-to', 'task-uuid': 'b'},
        ]},
    })
    run, _ = start_run(mission.root)
    return ActiveMission(mission, run, started_s)


def test_the_first_failed_leaf_is_the_missions_fail_reason():
    mission = _two_leaf_seq()
    mission.note_failure('a', 'move-to', 'stuck')
    mission.note_failure('b', 'move-to', 'later')
    assert mission.stop(TaskResponse.FAILED, 'mission failed') is True
    assert mission.final_reply('agent') == TaskReply(
        'agent', 'cmd', 'tst', TaskResponse.FAILED, 'move-to: stuck',
    )


def test_a_leaf_failing_after_the_mission_stopped_is_not_why_it_failed():
    mission = _two_leaf_seq()
    mission.stop(TaskResponse.FAILED, 'aborted')
    mission.note_failure('a', 'move-to', 'cancelled: aborted')
    assert mission.final_reply('agent').fail_reason == 'aborted'


def test_an_abort_escalates_a_finished_stop_but_nothing_softens_a_failed_one():
    mission = _two_leaf_seq()
    assert mission.stop(TaskResponse.FINISHED, 'enough') is True
    assert mission.run is None
    assert mission.stop(TaskResponse.FINISHED, 'enough') is False
    assert mission.stop(TaskResponse.FAILED, 'abort') is True
    assert mission.stop(TaskResponse.FINISHED, 'enough') is False
    assert mission.final_reply('agent') == TaskReply(
        'agent', 'cmd', 'tst', TaskResponse.FAILED, 'abort',
    )


def test_a_finished_mission_carries_no_fail_reason():
    mission = _two_leaf_seq()
    mission.note_failure('a', 'move-to', 'stuck')
    mission.stop(TaskResponse.FINISHED, '')
    assert mission.final_reply('agent') == TaskReply(
        'agent', 'cmd', 'tst', TaskResponse.FINISHED, '',
    )


def test_a_mission_expires_on_the_clock_it_is_given_until_it_stops():
    mission = _two_leaf_seq(started_s=100.0)
    assert mission.expired(110.0) is False
    assert mission.expired(110.5) is True
    mission.stop(TaskResponse.FAILED, 'mission timeout exceeded')
    assert mission.expired(200.0) is False
