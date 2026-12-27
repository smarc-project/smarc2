"""WarapsOfficer.advance_tasks against a fake client."""

import json
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from smarc_action_base.smarc_action_base import ActionClientState
from smarc_msgs.msg import Topics

from waraps_officer.replies import TaskReply, dumps
from waraps_officer.officer import WarapsOfficer
from waraps_officer.tasks import WaraPSTaskStates

ROS = '/sam0/move_to'
# A wall-clock stamp, far from the ROS seconds the tests pass as now.
STAMP = 1765900000.5
NAME = 'move-to'


class FakeClient:
    def __init__(self) -> None:
        self.state = ActionClientState.READY
        self.feedback = ''
        self.sent = []
        self.cancels = 0
        self.cancel_refused = False
        self.refuse_cancel = False
        self.error_on_cancel = False
        self.failure_reason = None

    def poll(self) -> SimpleNamespace:
        return SimpleNamespace(
            state=self.state,
            feedback=self.feedback,
            cancel_refused=self.cancel_refused,
            failure_reason=self.failure_reason,
        )

    def send(self, goal_json: str) -> bool:
        self.sent.append(goal_json)
        self.state = ActionClientState.SENT
        return True

    def cancel(self) -> None:
        if self.state is ActionClientState.CANCELLING:
            return
        self.cancel_refused = False
        self.cancels += 1
        if self.refuse_cancel:
            self.cancel_refused = True
            self.state = ActionClientState.RUNNING
            return
        if self.error_on_cancel:
            self.state = ActionClientState.ERROR
            return
        self.state = ActionClientState.CANCELLING

    def get_ready(self) -> None:
        self.state = ActionClientState.READY

    def server_alive(self, timeout_s: float = 0.0) -> bool:
        self.state = ActionClientState.READY
        return True


class Published:
    """What the officer published since the last clear(), one list per output topic."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.aborts = 0
        self.health = []
        self.exec_response = []
        self.tst_response = []
        self.exec_feedback = []
        self.tst_feedback = []
        self.direct_execution_info = []
        self.tst_execution_info = []
        self.executing_tasks = []

    def count_abort(self) -> None:
        self.aborts += 1


def officer_for(client_factory: Callable[[str], FakeClient], published: Published) -> WarapsOfficer:
    return WarapsOfficer(
        client_factory=client_factory,
        name='sam0',
        rate_hz=1.0,
        liveliness_s=10.0,
        health_timeout_s=10.0,
        publish_abort=published.count_abort,
        publish_health=lambda level: published.health.append(level),
        publish_exec_response=lambda reply: published.exec_response.append(reply),
        publish_tst_response=lambda reply: published.tst_response.append(reply),
        publish_exec_feedback=lambda message: published.exec_feedback.append(message),
        publish_tst_feedback=lambda message: published.tst_feedback.append(message),
        publish_direct_execution_info=lambda info: published.direct_execution_info.append(info),
        publish_tst_execution_info=lambda info: published.tst_execution_info.append(info),
        publish_executing_tasks=lambda rows: published.executing_tasks.append(rows),
    )


def officer_with(state: ActionClientState = ActionClientState.READY) -> tuple[WarapsOfficer, FakeClient, Published]:
    client = FakeClient()
    client.state = state
    published = Published()
    officer = officer_for(lambda ros_name: client, published)
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 0.0)
    officer.track_action_server(ROS, 0.0)
    return officer, client, published


def officer_with_clients(ros_names: list[str]) -> tuple[WarapsOfficer, dict[str, FakeClient], Published]:
    clients = {ros_name: FakeClient() for ros_name in ros_names}
    published = Published()
    officer = officer_for(lambda ros_name: clients[ros_name], published)
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 0.0)
    for ros_name in ros_names:
        officer.track_action_server(ros_name, 0.0)
    return officer, clients, published


def start(
    officer: WarapsOfficer,
    published: Published,
    now: float = 1.0,
    task_uuid: str = 't1',
    name: str = NAME,
) -> TaskReply:
    """Send a start-task; return the exec response it got."""
    text = json.dumps({'command': 'start-task', 'com-uuid': 'c', 'task-uuid': task_uuid,
                        'task': {'name': name, 'params': {'rpm': 300, 'timeout': 8}}})
    published.clear()
    officer.handle_exec_command(text, now)
    return published.exec_response[-1]


def signal_task(
    officer: WarapsOfficer,
    task_uuid: str,
    signal: str,
    now: float,
    com_uuid: str = 's',
) -> None:
    """Send a signal-task for task_uuid."""
    text = json.dumps({'command': 'signal-task', 'com-uuid': com_uuid,
                       'task-uuid': task_uuid, 'signal': signal})
    officer.handle_exec_command(text, now)


def test_started_and_ready_sends_the_goal_then_a_busy_client_rejects_the_next() -> None:
    officer, client, published = officer_with()
    started = start(officer, published)
    assert started.response.value == 'running'
    assert officer.executing[0].status == WaraPSTaskStates.STARTED

    officer.advance_tasks(1.1)
    assert client.sent == ['{"rpm": 300, "timeout": 8}']
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING

    refused = start(officer, published, task_uuid='t2')
    assert refused.fail_reason == 'task already executing on move-to'


def test_paused_cancels_and_stays_resumed_sends_again() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    officer.executing[0].status = WaraPSTaskStates.PAUSED
    officer.advance_tasks(1.0)
    assert client.cancels == 1
    assert officer.executing[0].status == WaraPSTaskStates.PAUSED

    client.state = ActionClientState.CANCELLED
    officer.advance_tasks(1.1)
    assert client.state is ActionClientState.READY

    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$continue'}), 1.2)
    officer.advance_tasks(1.3)
    assert len(client.sent) == 1
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING


def test_abort_waits_until_the_server_accepts_and_blocks_a_new_start() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$abort'}), 1.0)
    officer.advance_tasks(1.1)
    assert client.cancels == 1
    assert client.state is ActionClientState.CANCELLING
    assert [task.uuid for task in officer.executing] == ['t1']
    refused = start(officer, published, now=1.2, task_uuid='t2')
    assert refused.fail_reason == 'task already executing on move-to'

    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert officer.executing == []
    assert published.exec_feedback[0].feedback == 'cancelled: $abort'
    assert published.exec_feedback[0].status == 'aborted'

    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 2.0)
    start(officer, published, now=2.1)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    client.state = ActionClientState.RUNNING
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$enough'}), 2.2)
    officer.advance_tasks(2.3)
    assert officer.executing
    client.state = ActionClientState.CANCELLED
    officer.advance_tasks(2.4)
    assert officer.executing == []


def test_officer_health_is_waiting_then_error_then_ready() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    assert officer.health() == Topics.VEHICLE_HEALTH_READY

    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$abort'}), 1.0)
    published.clear()
    officer.advance_tasks(1.1)
    assert officer.health() == Topics.VEHICLE_HEALTH_WAITING
    assert published.health[-1] == Topics.VEHICLE_HEALTH_WAITING
    assert published.aborts == 0

    client.refuse_cancel = True
    client.state = ActionClientState.RUNNING
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$abort'}), 1.2)
    officer.advance_tasks(1.3)
    assert officer.health() == Topics.VEHICLE_HEALTH_ERROR

    client.refuse_cancel = False
    client.state = ActionClientState.CANCELLED
    officer.advance_tasks(1.4)
    assert officer.executing == []
    assert officer.health() == Topics.VEHICLE_HEALTH_READY


def test_a_refused_cancel_stays_running_and_is_reported() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    client.refuse_cancel = True
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$abort'}), 1.0)
    published.clear()
    officer.advance_tasks(1.1)
    assert client.cancels == 1
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING
    assert published.exec_feedback[0].feedback == 'cancel refused: action still running'
    assert published.aborts == 0
    refused = start(officer, published, now=1.2, task_uuid='t2')
    assert refused.fail_reason == 'task already executing on move-to'
    officer.advance_tasks(1.3)
    assert client.cancels == 1


def test_a_refused_pause_is_reported_once() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    client.refuse_cancel = True
    officer.executing[0].status = WaraPSTaskStates.PAUSED
    officer.advance_tasks(1.0)
    assert client.cancels == 1
    published.clear()
    officer.advance_tasks(1.1)
    assert published.exec_feedback[0].feedback == 'cancel refused: action still running'
    assert officer.executing[0].status == WaraPSTaskStates.PAUSED
    officer.advance_tasks(1.2)
    assert client.cancels == 1


def test_health_reports_a_refusal_instead_of_asking_again() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_ERROR, 1.0)
    officer.advance_tasks(1.1)
    assert client.cancels == 1
    client.state = ActionClientState.RUNNING
    client.cancel_refused = True
    published.clear()
    officer.advance_tasks(1.2)
    assert client.cancels == 1
    assert published.exec_feedback[0].feedback == 'cancel refused: action still running'
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING


def test_health_asks_once_after_a_different_stop_was_refused() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    client.refuse_cancel = True
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$abort'}), 1.0)
    officer.advance_tasks(1.1)
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING
    assert client.cancels == 1
    client.refuse_cancel = False
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_ERROR, 2.0)
    officer.advance_tasks(2.1)
    assert client.cancels == 2
    assert client.state is ActionClientState.CANCELLING


def test_a_refused_pause_that_finishes_leaves_the_list() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    client.refuse_cancel = True
    officer.executing[0].status = WaraPSTaskStates.PAUSED
    officer.advance_tasks(1.0)
    officer.advance_tasks(1.1)
    assert officer.executing[0].status == WaraPSTaskStates.PAUSED
    client.state = ActionClientState.DONE
    client.feedback = 'there'
    published.clear()
    officer.advance_tasks(1.2)
    assert officer.executing == []
    assert published.exec_feedback[0].status == 'finished'
    assert published.exec_feedback[0].feedback == 'finished'


def test_continue_after_a_refused_pause_keeps_the_running_goal() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    client.refuse_cancel = True
    officer.executing[0].status = WaraPSTaskStates.PAUSED
    officer.advance_tasks(1.0)
    officer.advance_tasks(1.1)
    assert officer.executing[0].status == WaraPSTaskStates.PAUSED
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$continue'}), 1.2)
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING
    officer.advance_tasks(1.3)
    assert client.sent == []
    assert client.cancels == 1


def test_a_cancel_that_errors_is_reported_on_the_task() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    client.error_on_cancel = True
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't1', 'signal': '$abort'}), 1.0)
    published.clear()
    officer.advance_tasks(1.1)
    assert officer.executing == []
    assert published.exec_feedback[0].status == 'error'
    assert 'ERROR' in published.exec_feedback[0].feedback
    assert published.aborts == 0


def test_done_finishes_and_error_reports_the_client_state() -> None:
    officer, client, published = officer_with(ActionClientState.DONE)
    client.feedback = 'there'
    start(officer, published)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    published.clear()
    officer.advance_tasks(1.0)
    assert officer.executing == []
    assert published.exec_feedback[0].status == 'finished'
    assert published.exec_feedback[0].feedback == 'finished'

    client.state = ActionClientState.ERROR
    client.feedback = ''
    start(officer, published, now=2.0)
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 2.0)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    published.clear()
    officer.advance_tasks(2.1)
    assert published.exec_feedback[0].status == 'error'
    assert 'ERROR' in published.exec_feedback[0].feedback


def test_a_second_server_runs_beside_the_first_and_both_can_finish() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    start(officer, published)
    other = start(officer, published, now=1.1, task_uuid='t2', name='wait')
    assert other.response.value == 'running'
    assert [task.uuid for task in officer.executing] == ['t1', 't2']
    officer.advance_tasks(1.2)
    assert len(clients[ROS].sent) == 1
    assert len(clients['/sam0/wait'].sent) == 1
    clients[ROS].state = ActionClientState.DONE
    clients['/sam0/wait'].state = ActionClientState.DONE
    published.clear()
    officer.advance_tasks(1.3)
    assert officer.executing == []
    assert [message.status for message in published.exec_feedback] == ['finished', 'finished']


def test_a_third_start_on_a_busy_server_is_rejected() -> None:
    officer, _clients, published = officer_with_clients([ROS, '/sam0/wait'])
    start(officer, published)
    refused = start(officer, published, now=1.1, task_uuid='t2')
    assert refused.fail_reason == 'task already executing on move-to'
    other = start(officer, published, now=1.2, task_uuid='t3', name='wait')
    assert other.response.value == 'running'
    assert [task.uuid for task in officer.executing] == ['t1', 't3']


def test_stop_on_first_cancels_the_slower_task_and_waits() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    text = json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'conc', 'tst-uuid': 'm', 'params': {'stop-on-first': True}, 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {}},
            {'name': 'wait', 'task-uuid': 'b', 'params': {}},
        ]}})
    published.clear()
    officer.handle_tst_command(text, 1.0)
    assert published.tst_response[0].response.value == 'running'
    assert [task.uuid for task in officer.executing] == ['a', 'b']
    officer.advance_tasks(1.1)
    clients[ROS].state = ActionClientState.DONE
    published.clear()
    officer.advance_tasks(1.2)
    assert [task.uuid for task in officer.executing] == ['b']
    assert clients['/sam0/wait'].cancels == 1
    assert clients['/sam0/wait'].state is ActionClientState.CANCELLING
    assert officer.health() == Topics.VEHICLE_HEALTH_WAITING
    assert any(message.feedback == 'cancelling: stop-on-first' for message in published.tst_feedback)
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert officer.executing == []
    assert published.tst_feedback[0].feedback == 'cancelled: stop-on-first'
    assert officer.health() == Topics.VEHICLE_HEALTH_READY


def test_a_seq_inside_a_conc_runs_in_order() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    text = json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'conc', 'tst-uuid': 'm', 'children': [
            {'name': 'seq', 'children': [
                {'name': NAME, 'task-uuid': 'a', 'params': {'n': 1}},
                {'name': NAME, 'task-uuid': 'b', 'params': {'n': 2}},
            ]},
            {'name': 'wait', 'task-uuid': 'c', 'params': {}},
        ]}})
    officer.handle_tst_command(text, 1.0)
    assert [task.uuid for task in officer.executing] == ['a', 'c']
    officer.advance_tasks(1.1)
    clients[ROS].state = ActionClientState.DONE
    officer.advance_tasks(1.2)
    assert [task.uuid for task in officer.executing] == ['c', 'b']
    assert clients['/sam0/wait'].cancels == 0
    officer.advance_tasks(1.3)
    assert len(clients[ROS].sent) == 2
    assert [task.status for task in officer.executing if task.uuid == 'b'] == [WaraPSTaskStates.RUNNING]


def test_seq_starts_the_next_leaf_when_the_current_one_finishes() -> None:
    officer, client, published = officer_with()
    text = json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {'n': 1}},
            {'name': NAME, 'task-uuid': 'b', 'params': {'n': 2}},
        ]}})
    published.clear()
    officer.handle_tst_command(text, 1.0)
    assert published.tst_response[0].response.value == 'running'
    assert officer.executing[0].uuid == 'a'

    officer.advance_tasks(1.1)                              # send the first goal
    client.state = ActionClientState.DONE
    officer.advance_tasks(1.2)
    assert [task.uuid for task in officer.executing] == ['b']
    assert officer.executing[0].status == WaraPSTaskStates.STARTED
    officer.advance_tasks(1.3)
    assert len(client.sent) == 2
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING


def test_health_not_ready_rejects_a_start_and_cancels_what_is_running() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    refused = start(officer, published, now=100.0)            # the ready sample at 0.0 is stale
    assert refused.fail_reason == 'vehicle health status is not ok'

    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 0.0)
    start(officer, published, now=1.0)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_ERROR, 2.0)
    published.clear()
    officer.advance_tasks(2.1)
    assert [task.uuid for task in officer.executing] == ['t1']
    assert published.exec_feedback[0].feedback == 'cancelling: vehicle health ERROR'
    assert client.cancels == 1
    assert published.aborts == 0
    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(2.2)
    assert officer.executing == []
    assert published.exec_feedback[0].feedback == 'cancelled: vehicle health ERROR'


def test_signal_unit_on_exec_replies_there_and_aborts() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    published.clear()
    officer.handle_exec_command(json.dumps({'command': 'signal-unit', 'com-uuid': 'c', 'signal': '$abort'}), 1.0)
    assert [task.uuid for task in officer.executing] == ['t1']
    assert client.state is ActionClientState.CANCELLING
    assert published.exec_response[0].response == 'ok'
    assert published.aborts == 1


def test_unit_abort_cancels_and_publishes_the_smarc_abort() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    published.clear()
    officer.abort_all(1.0)
    assert [task.uuid for task in officer.executing] == ['t1']
    assert published.aborts == 1
    client.state = ActionClientState.CANCELLED
    officer.advance_tasks(1.1)
    assert officer.executing == []


def test_a_task_that_stops_heartbeating_is_forgotten() -> None:
    officer, _, published = officer_with()
    officer.publish_status(20.0, STAMP)
    assert officer.available == {}


def test_unknown_task_is_rejected() -> None:
    officer, _, published = officer_with()
    text = json.dumps({'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't', 'task': {'name': 'nope', 'params': {}}})
    published.clear()
    officer.handle_exec_command(text, 1.0)
    assert published.exec_response[0].fail_reason == 'task not available'


def test_a_mission_times_out_on_the_officers_clock() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    text = json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'params': {'timeout': 5}, 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {}},
        ]}})
    officer.handle_tst_command(text, 1.0)
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 5.0)

    officer.advance_tasks(5.9)
    assert client.cancels == 0

    published.clear()
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 6.1)
    officer.advance_tasks(6.1)
    assert client.cancels == 1
    assert published.tst_feedback[0].feedback == 'cancelling: mission timeout exceeded'


def officer_with_tst_beside_direct_task() -> tuple[WarapsOfficer, dict[str, FakeClient], Published]:
    """Return an officer running direct task d on wait, and TST m (5 s timeout) whose one leaf a
    runs on move-to; every client is RUNNING."""
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    start(officer, published, name='wait', task_uuid='d')
    officer.advance_tasks(1.0)
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'params': {'timeout': 5}, 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {}},
        ]}}), 1.0)
    officer.advance_tasks(1.1)
    for client in clients.values():
        client.state = ActionClientState.RUNNING
    return officer, clients, published


def test_a_mission_timeout_leaves_a_direct_task_running() -> None:
    officer, clients, published = officer_with_tst_beside_direct_task()
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 6.1)
    published.clear()
    officer.advance_tasks(6.1)
    assert clients[ROS].cancels == 1
    assert clients['/sam0/wait'].cancels == 0
    assert [message.feedback for message in published.tst_feedback] == ['cancelling: mission timeout exceeded']
    assert published.exec_feedback == []

    clients[ROS].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(6.2)
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: mission timeout exceeded'
    assert assert_failed(published.tst_response[1], 'c', 'm') == 'mission timeout exceeded'
    assert published.exec_response == []
    assert [(task.uuid, task.status) for task in officer.executing] == [('d', WaraPSTaskStates.RUNNING)]


def test_bad_health_aborts_a_tst_and_a_direct_task_beside_it() -> None:
    officer, clients, published = officer_with_tst_beside_direct_task()
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_ERROR, 2.0)
    published.clear()
    officer.advance_tasks(2.1)
    assert clients[ROS].cancels == 1
    assert clients['/sam0/wait'].cancels == 1
    assert [message.feedback for message in published.tst_feedback] == ['cancelling: vehicle health ERROR']
    assert [message.feedback for message in published.exec_feedback] == ['cancelling: vehicle health ERROR']

    for client in clients.values():
        client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(2.2)
    assert officer.executing == []
    assert assert_failed(published.tst_response[-1], 'c', 'm') == 'vehicle health ERROR'


def test_a_tasks_timeout_param_goes_to_the_server_and_the_officer_does_not_cancel_on_it() -> None:
    officer, client, published = officer_with()
    start(officer, published)
    officer.advance_tasks(1.1)
    assert client.sent == ['{"rpm": 300, "timeout": 8}']

    client.state = ActionClientState.RUNNING
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 100.0)
    officer.advance_tasks(100.0)
    assert client.cancels == 0
    assert officer.executing[0].status == WaraPSTaskStates.RUNNING


def test_a_server_running_our_task_is_not_forgotten_when_it_skips_heartbeats() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)

    officer.publish_status(20.0, STAMP)

    assert ROS in officer.available
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 20.0)
    refused = start(officer, published, now=20.0, task_uuid='t2')
    assert refused.fail_reason == 'task already executing on move-to'


# ---- WARA-PS 1.1.2 task responses ----------------------------------------------


def document(record: object) -> dict:
    """The JSON the bridge would put on the broker for one published record."""
    return json.loads(dumps(record))


def assert_failed(record: object, com_uuid: str, task_uuid: str) -> str:
    """A spec failed response; returns its fail-reason."""
    body = document(record)
    assert body['response'] == 'failed'
    assert body['response-to'] == com_uuid
    assert body['com-uuid'] == com_uuid
    assert body['task-uuid'] == task_uuid
    assert body['fail-reason']
    assert not body['fail-reason'].lower().startswith('rejected')
    return body['fail-reason']


def test_an_accepted_start_task_responds_running_with_its_task_uuid() -> None:
    officer, _, published = officer_with()
    body = document(start(officer, published, task_uuid='t1'))
    assert body == {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 't1', 'response': 'running'}


def test_each_start_task_refusal_is_failed_with_a_reason() -> None:
    officer, _, published = officer_with()
    stale = start(officer, published, now=100.0)                 # the ready sample at 0.0 is stale
    assert 'health' in assert_failed(stale, 'c', 't1')

    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 1.0)
    unknown = start(officer, published, task_uuid='t2', name='nope')
    assert assert_failed(unknown, 'c', 't2') == 'task not available'

    start(officer, published, task_uuid='t3')
    busy = start(officer, published, task_uuid='t4')
    assert assert_failed(busy, 'c', 't4') == 'task already executing on move-to'


def test_a_malformed_exec_command_is_failed_with_a_reason() -> None:
    officer, _, published = officer_with()
    for command, task_uuid in (
        ({'com-uuid': 'c'}, ''),
        ({'command': 'nope', 'com-uuid': 'c'}, ''),
        ({'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't'}, 't'),
        ({'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't', 'task': {'name': 'custom-task', 'params': {}}}, 't'),
        ({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't', 'signal': '$nope'}, 't'),
        ({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 'gone', 'signal': '$abort'}, 'gone'),
    ):
        published.clear()
        officer.handle_exec_command(json.dumps(command), 1.0)
        assert_failed(published.exec_response[-1], 'c', task_uuid)


def test_each_start_tst_refusal_is_failed_with_the_tst_uuid() -> None:
    officer, _, published = officer_with()

    def mission(children: list, now: float = 1.0) -> object:
        published.clear()
        officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
            'name': 'seq', 'tst-uuid': 'm', 'children': children}}), now)
        return published.tst_response[0]

    leaf = {'name': NAME, 'task-uuid': 'a', 'params': {}}
    assert assert_failed(mission([{'name': 'seq', 'children': []}]), 'c', 'm') == 'empty seq or conc in mission'
    assert assert_failed(mission([{'name': 'nope', 'task-uuid': 'a'}]), 'c', 'm') == 'task not available'
    assert 'health' in assert_failed(mission([leaf], now=100.0), 'c', 'm')
    twice = mission([{'name': 'conc', 'children': [leaf, dict(leaf, **{'task-uuid': 'b'})]}])
    assert assert_failed(twice, 'c', 'm') == 'move-to would run twice at once'

    assert document(mission([leaf])) == {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'm', 'response': 'running'}
    assert assert_failed(mission([leaf]), 'c', 'm') == 'task already executing on a mission'


def test_an_action_that_fails_responds_failed_with_the_servers_reason() -> None:
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.advance_tasks(1.1)
    client.state = ActionClientState.ERROR
    client.failure_reason = 'waypoint is on land'
    published.clear()
    officer.advance_tasks(1.2)
    assert officer.executing == []
    assert assert_failed(published.exec_response[0], 'c', 't1') == 'waypoint is on land'
    assert published.exec_feedback[0].status == 'error'
    assert published.exec_feedback[0].feedback == 'waypoint is on land'


def test_a_plain_ros_rejection_without_a_reason_gets_one_from_the_officer() -> None:
    # Not a GentlerActionServer refusal: that is accepted, then aborted with ERROR and a reason.
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.advance_tasks(1.1)
    client.state = ActionClientState.REJECTED
    published.clear()
    officer.advance_tasks(1.2)
    assert 'REJECTED' in assert_failed(published.exec_response[0], 'c', 't1')


def test_an_action_that_succeeds_responds_finished() -> None:
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.advance_tasks(1.1)
    client.state = ActionClientState.DONE
    published.clear()
    officer.advance_tasks(1.2)
    assert document(published.exec_response[0]) == {
        'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 't1', 'response': 'finished'}


def test_abort_ends_failed_and_enough_ends_finished() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    for signal, response in (('$abort', 'failed'), ('$enough', 'finished')):
        officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 1.0)
        client.state = ActionClientState.RUNNING
        start(officer, published, task_uuid='t1')
        officer.executing[0].status = WaraPSTaskStates.RUNNING
        officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 's', 'task-uuid': 't1', 'signal': signal}), 1.0)
        assert document(published.exec_response[-1]) == {
            'agent-uuid': '', 'com-uuid': 's', 'task-uuid': 't1', 'response': 'running'}
        client.state = ActionClientState.CANCELLED
        published.clear()
        officer.advance_tasks(1.1)
        assert document(published.exec_response[0])['response'] == response
        assert document(published.exec_response[0])['task-uuid'] == 't1'


def test_a_mission_timeout_ends_the_leaf_failed_on_the_tst_topic() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'params': {'timeout': 5}, 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {}},
        ]}}), 1.0)
    officer.update_vehicle_health(Topics.VEHICLE_HEALTH_READY, 6.1)
    published.clear()
    officer.advance_tasks(6.1)
    assert published.tst_response == []                       # the cancel is only asked for
    client.state = ActionClientState.CANCELLED
    officer.advance_tasks(6.2)
    assert published.exec_response == []
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: mission timeout exceeded'
    assert assert_failed(published.tst_response[1], 'c', 'm') == 'mission timeout exceeded'
    assert len(published.tst_response) == 2


def test_a_tst_leaf_that_finishes_responds_finished_on_the_tst_topic() -> None:
    officer, client, published = officer_with()
    published.clear()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    assert [document(reply) for reply in published.tst_response] == [
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'm', 'response': 'running'},
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'a', 'response': 'running'},
    ]
    officer.advance_tasks(1.1)
    client.state = ActionClientState.DONE
    published.clear()
    officer.advance_tasks(1.2)
    assert [document(reply) for reply in published.tst_response] == [
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'a', 'response': 'finished'},
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'm', 'response': 'finished'},
    ]


def test_a_failed_leaf_fails_its_mission_with_the_leafs_reason() -> None:
    officer, client, published = officer_with()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {}},
            {'name': NAME, 'task-uuid': 'b', 'params': {}},
        ]}}), 1.0)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.ERROR
    client.failure_reason = 'waypoint is on land'
    published.clear()
    officer.advance_tasks(1.2)
    assert officer.executing == []
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'waypoint is on land'
    assert assert_failed(published.tst_response[1], 'c', 'm') == 'move-to: waypoint is on land'
    assert len(published.tst_response) == 2


def test_enough_on_a_leaf_ends_its_mission_finished_once_the_cancel_lands() -> None:
    officer, client, published = officer_with()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    published.clear()
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 's', 'task-uuid': 'a', 'signal': '$enough'}), 1.2)
    officer.advance_tasks(1.3)
    assert published.tst_response == []
    client.state = ActionClientState.CANCELLED
    officer.advance_tasks(1.4)
    assert [document(reply) for reply in published.tst_response] == [
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'a', 'response': 'finished'},
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'm', 'response': 'finished'},
    ]


def running_conc_of_move_to_and_wait() -> tuple[WarapsOfficer, dict[str, FakeClient], Published]:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'conc', 'tst-uuid': 'm', 'params': {'stop-on-first': False}, 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {}},
            {'name': 'wait', 'task-uuid': 'b', 'params': {}},
        ]}}), 1.0)
    officer.advance_tasks(1.1)
    clients[ROS].state = ActionClientState.RUNNING
    clients['/sam0/wait'].state = ActionClientState.RUNNING
    return officer, clients, published


def test_abort_on_a_conc_leaf_aborts_its_sibling_too() -> None:
    officer, clients, published = running_conc_of_move_to_and_wait()
    published.clear()
    signal_task(officer, 'b', '$abort', 1.2)
    # The sibling is told first, with the reason the TST fails for; then the signalled leaf.
    assert [(message.task_uuid, message.feedback) for message in published.tst_feedback] == [
        ('a', 'cancelling: $abort on wait'),
        ('b', 'cancelling: $abort'),
    ]
    assert clients[ROS].cancels == 1
    clients[ROS].state = ActionClientState.CANCELLED
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: $abort on wait'
    assert assert_failed(published.tst_response[1], 'c', 'b') == 'cancelled: $abort'
    assert assert_failed(published.tst_response[2], 'c', 'm') == '$abort on wait'


def test_abort_on_a_conc_leaf_escalates_its_siblings_enough() -> None:
    officer, clients, published = running_conc_of_move_to_and_wait()
    signal_task(officer, 'b', '$enough', 1.2)
    signal_task(officer, 'a', '$abort', 1.3, com_uuid='s2')
    clients[ROS].state = ActionClientState.CANCELLED
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.4)
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: $abort'
    assert assert_failed(published.tst_response[1], 'c', 'b') == 'cancelled: $abort on move-to'
    assert assert_failed(published.tst_response[2], 'c', 'm') == '$abort on move-to'


def seq_of_wait_then_move_to(officer: WarapsOfficer) -> None:
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [
            {'name': 'wait', 'task-uuid': 'a', 'params': {}},
            {'name': NAME, 'task-uuid': 'b', 'params': {}},
        ]}}), 1.0)
    officer.advance_tasks(1.1)


def test_enough_on_a_leaf_lets_its_seq_go_on_to_the_next_leaf() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    seq_of_wait_then_move_to(officer)
    clients['/sam0/wait'].state = ActionClientState.RUNNING
    signal_task(officer, 'a', '$enough', 1.2)
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert [document(reply) for reply in published.tst_response] == [
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'a', 'response': 'finished'},
        {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'b', 'response': 'running'},
    ]
    officer.advance_tasks(1.4)
    clients[ROS].state = ActionClientState.DONE
    officer.advance_tasks(1.5)
    assert document(published.tst_response[-1]) == {
        'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'm', 'response': 'finished'}


def test_enough_on_a_conc_child_waits_for_its_sibling_then_the_seq_goes_on() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [
            {'name': 'conc', 'task-uuid': 'k', 'params': {'stop-on-first': False}, 'children': [
                {'name': NAME, 'task-uuid': 'a', 'params': {}},
                {'name': 'wait', 'task-uuid': 'b', 'params': {}},
            ]},
            {'name': 'wait', 'task-uuid': 'c2', 'params': {}},
        ]}}), 1.0)
    officer.advance_tasks(1.1)
    clients[ROS].state = ActionClientState.RUNNING
    clients['/sam0/wait'].state = ActionClientState.RUNNING
    signal_task(officer, 'b', '$enough', 1.2)
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert [document(reply)['task-uuid'] for reply in published.tst_response] == ['b']
    assert [task.uuid for task in officer.executing] == ['a']
    clients[ROS].state = ActionClientState.DONE
    officer.advance_tasks(1.4)
    assert [(document(reply)['task-uuid'], document(reply)['response']) for reply in published.tst_response] == [
        ('b', 'finished'), ('a', 'finished'), ('c2', 'running')]


def test_abort_on_a_leaf_ends_its_seq_without_starting_the_next_leaf() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    seq_of_wait_then_move_to(officer)
    clients['/sam0/wait'].state = ActionClientState.RUNNING
    signal_task(officer, 'a', '$abort', 1.2)
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert clients[ROS].sent == []
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: $abort'
    assert assert_failed(published.tst_response[1], 'c', 'm') == '$abort on wait'


def test_aborting_a_direct_task_leaves_a_mission_beside_it_alone() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': 'wait', 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    start(officer, published, now=1.1, task_uuid='t1')
    officer.advance_tasks(1.2)
    clients[ROS].state = ActionClientState.RUNNING
    published.clear()
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 's', 'task-uuid': 't1', 'signal': '$abort'}), 1.3)
    clients[ROS].state = ActionClientState.CANCELLED
    officer.advance_tasks(1.4)
    assert published.tst_response == []
    assert [task.uuid for task in officer.executing] == ['a']
    clients['/sam0/wait'].state = ActionClientState.DONE
    officer.advance_tasks(1.5)
    assert document(published.tst_response[-1])['task-uuid'] == 'm'
    assert document(published.tst_response[-1])['response'] == 'finished'


def conc_of_move_to_and_wait(officer: WarapsOfficer, stop_on_first: bool) -> None:
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'conc', 'tst-uuid': 'm', 'params': {'stop-on-first': stop_on_first}, 'children': [
            {'name': NAME, 'task-uuid': 'a', 'params': {}},
            {'name': 'wait', 'task-uuid': 'b', 'params': {}},
        ]}}), 1.0)
    officer.advance_tasks(1.1)


def test_a_conc_sibling_cancelled_by_stop_on_first_ends_finished() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    conc_of_move_to_and_wait(officer, stop_on_first=True)
    clients[ROS].state = ActionClientState.DONE
    officer.advance_tasks(1.2)
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert published.tst_feedback[0].feedback == 'cancelled: stop-on-first'
    assert [document(reply)['response'] for reply in published.tst_response] == ['finished', 'finished']
    assert [document(reply)['task-uuid'] for reply in published.tst_response] == ['b', 'm']


def test_a_conc_sibling_cancelled_because_another_child_failed_ends_failed() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    conc_of_move_to_and_wait(officer, stop_on_first=False)
    clients[ROS].state = ActionClientState.ERROR
    clients[ROS].failure_reason = 'waypoint is on land'
    published.clear()
    officer.advance_tasks(1.2)
    assert any(message.feedback == 'cancelling: move-to failed' for message in published.tst_feedback)
    clients['/sam0/wait'].state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert assert_failed(published.tst_response[0], 'c', 'b') == 'cancelled: move-to failed'
    assert assert_failed(published.tst_response[1], 'c', 'm') == 'move-to: waypoint is on land'


def test_an_abort_on_a_leaf_says_so_in_its_fail_reason() -> None:
    officer, client, published = officer_with()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    officer.handle_exec_command(json.dumps({'command': 'signal-task', 'com-uuid': 's', 'task-uuid': 'a', 'signal': '$abort'}), 1.2)
    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.3)
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: $abort'
    assert assert_failed(published.tst_response[1], 'c', 'm') == '$abort on move-to'


def test_a_finished_task_ends_with_finished_not_the_servers_last_progress_line() -> None:
    officer, client, published = officer_with()
    start(officer, published)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.DONE
    client.feedback = 'Elapsed time: 2.59 seconds / 3.00 seconds'
    published.clear()
    officer.advance_tasks(1.2)
    assert published.exec_feedback[0].status == 'finished'
    assert published.exec_feedback[0].feedback == 'finished'


def test_a_server_that_gave_no_reason_is_forwarded_as_it_said() -> None:
    officer, client, published = officer_with()
    start(officer, published)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.ERROR
    client.failure_reason = 'missing reason'          # GentlerActionServer.MISSING_REASON
    published.clear()
    officer.advance_tasks(1.2)
    assert assert_failed(published.exec_response[0], 'c', 't1') == 'missing reason'


def test_pause_or_continue_on_a_stopping_task_is_refused_and_the_stop_stands() -> None:
    for stop, status in (('$abort', WaraPSTaskStates.ABORTED), ('$enough', WaraPSTaskStates.ENOUGH)):
        officer, client, published = officer_with(ActionClientState.RUNNING)
        start(officer, published)
        officer.executing[0].status = WaraPSTaskStates.RUNNING
        signal_task(officer, 't1', stop, 1.0)
        for signal in ('$pause', '$continue'):
            published.clear()
            signal_task(officer, 't1', signal, 1.1, com_uuid='p')
            assert assert_failed(published.exec_response[0], 'p', 't1') == 'task is stopping'
            assert officer.executing[0].status == status
        client.state = ActionClientState.CANCELLED
        officer.advance_tasks(1.2)
        assert officer.executing == []


def test_a_unit_pause_leaves_a_stopping_task_stopping() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    signal_task(officer, 't1', '$abort', 1.0)
    officer.handle_exec_command(json.dumps({'command': 'signal-unit', 'com-uuid': 'u', 'signal': '$pause'}), 1.1)
    assert officer.executing[0].status == WaraPSTaskStates.ABORTED


def stop_then_signal(first: str, second: str) -> tuple[Published, object]:
    """A running task gets one stop signal, then a second before the server answers the cancel.

    Then the server cancels the goal.
    """
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    signal_task(officer, 't1', first, 1.0, com_uuid='s1')
    published.clear()
    signal_task(officer, 't1', second, 1.1, com_uuid='s2')
    second_reply = published.exec_response[0]
    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.2)
    assert officer.executing == []
    return published, second_reply


def test_enough_after_abort_is_refused_and_the_end_stays_failed() -> None:
    published, reply = stop_then_signal('$abort', '$enough')
    assert assert_failed(reply, 's2', 't1') == 'task is stopping'
    assert assert_failed(published.exec_response[0], 'c', 't1') == 'cancelled: $abort'


def test_abort_after_enough_escalates_the_end_to_failed() -> None:
    published, reply = stop_then_signal('$enough', '$abort')
    assert document(reply)['response'] == 'running'
    assert assert_failed(published.exec_response[0], 'c', 't1') == 'cancelled: $abort'


def test_a_unit_enough_leaves_an_aborting_task_aborting() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    signal_task(officer, 't1', '$abort', 1.0)
    officer.handle_exec_command(json.dumps({'command': 'signal-unit', 'com-uuid': 'u', 'signal': '$enough'}), 1.1)
    assert officer.executing[0].status == WaraPSTaskStates.ABORTED
    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.2)
    assert assert_failed(published.exec_response[0], 'c', 't1') == 'cancelled: $abort'


def mission_leaf_stopped_with_enough() -> tuple[WarapsOfficer, FakeClient, Published]:
    officer, client, published = officer_with()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    signal_task(officer, 'a', '$enough', 1.2, com_uuid='s1')
    return officer, client, published


def test_abort_after_enough_on_a_mission_leaf_fails_the_mission() -> None:
    officer, client, published = mission_leaf_stopped_with_enough()
    signal_task(officer, 'a', '$abort', 1.3, com_uuid='s2')
    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.4)
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: $abort'
    assert assert_failed(published.tst_response[1], 'c', 'm') == '$abort on move-to'


def test_a_unit_abort_after_a_leafs_enough_fails_the_leaf_and_the_mission() -> None:
    officer, client, published = mission_leaf_stopped_with_enough()
    published.clear()
    officer.handle_tst_command(json.dumps({'command': 'signal-unit', 'com-uuid': 'u', 'signal': '$abort'}), 1.3)
    assert officer.executing[0].status == WaraPSTaskStates.ABORTED
    assert published.tst_feedback[0].feedback == 'cancelling: $abort'
    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.4)
    assert assert_failed(published.tst_response[0], 'c', 'a') == 'cancelled: $abort'
    assert assert_failed(published.tst_response[1], 'c', 'm') == '$abort'


def test_a_unit_enough_after_a_leafs_abort_does_not_soften_the_mission() -> None:
    officer, client, published = officer_with()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    signal_task(officer, 'a', '$abort', 1.2, com_uuid='s1')
    officer.handle_tst_command(json.dumps({'command': 'signal-unit', 'com-uuid': 'u', 'signal': '$enough'}), 1.3)
    client.state = ActionClientState.CANCELLED
    published.clear()
    officer.advance_tasks(1.4)
    assert assert_failed(published.tst_response[1], 'c', 'm') == '$abort on move-to'


def test_a_task_signal_stop_says_cancelling_until_the_server_answers() -> None:
    for signal, status in (('$abort', 'aborted'), ('$enough', 'enough')):
        officer, client, published = officer_with(ActionClientState.RUNNING)
        start(officer, published)
        officer.executing[0].status = WaraPSTaskStates.RUNNING
        published.clear()
        signal_task(officer, 't1', signal, 1.0)
        heard = [(message.feedback, message.status) for message in published.exec_feedback]
        assert heard == [(f'cancelling: {signal}', status)]


def test_abort_after_enough_on_a_task_says_cancelling_again() -> None:
    officer, client, published = officer_with(ActionClientState.RUNNING)
    start(officer, published)
    officer.executing[0].status = WaraPSTaskStates.RUNNING
    published.clear()
    signal_task(officer, 't1', '$enough', 1.0, com_uuid='s1')
    signal_task(officer, 't1', '$abort', 1.1, com_uuid='s2')
    assert [(message.feedback, message.status) for message in published.exec_feedback] == [
        ('cancelling: $enough', 'enough'),
        ('cancelling: $abort', 'aborted'),
    ]


def seq_then_conc_with_a_server_gone(
    conc_leaves: list[str],
    gone: str,
) -> tuple[WarapsOfficer, dict[str, FakeClient], Published]:
    """seq[first, conc[conc_leaves]]: the first leaf runs.

    Then one conc leaf's server stops heartbeating before the conc starts.
    """
    officer, clients, published = officer_with_clients(['/sam0/first'] + [f'/sam0/{name}' for name in conc_leaves])
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [
            {'name': 'first', 'task-uuid': 'f'},
            {'name': 'conc', 'children': [{'name': name, 'task-uuid': name} for name in conc_leaves]},
        ]}}), 0.0)
    officer.advance_tasks(0.0)
    officer.available.pop(f'/sam0/{gone}')
    clients['/sam0/first'].state = ActionClientState.DONE
    published.clear()
    officer.advance_tasks(1.0)
    return officer, clients, published


def test_a_conc_sibling_is_not_started_after_a_leaf_before_it_failed_to_start() -> None:
    officer, clients, published = seq_then_conc_with_a_server_gone(['gone', 'drive'], gone='gone')
    officer.advance_tasks(1.1)
    assert clients['/sam0/drive'].sent == []
    assert officer.executing == []
    assert [document(reply)['task-uuid'] for reply in published.tst_response] == ['f', 'gone', 'm']
    assert assert_failed(published.tst_response[-1], 'c', 'm') == 'gone: task not available'


def test_a_mission_that_ends_while_its_step_is_starting_starts_nothing_more() -> None:
    officer, clients, published = seq_then_conc_with_a_server_gone(['gone', 'drive', 'wait'], gone='gone')
    assert assert_failed(published.tst_response[-1], 'c', 'm') == 'gone: task not available'
    assert clients['/sam0/drive'].sent == [] and clients['/sam0/wait'].sent == []
    assert not any(document(reply)['response'] == 'running' for reply in published.tst_response)


def test_a_skipped_leaf_names_the_leaf_that_failed_to_whatever_it_cancels() -> None:
    # conc[seq[x, conc[b, c]], d]: b's server stops heartbeating, so b fails to start, c is
    # never sent, and the outer conc cancels d. d's cancel names b, since c never ran.
    officer, clients, published = officer_with_clients(['/sam0/x', '/sam0/b', '/sam0/c', '/sam0/d'])
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'cm', 'tst': {
        'name': 'conc', 'tst-uuid': 'm', 'children': [
            {'name': 'seq', 'children': [
                {'name': 'x', 'task-uuid': 'x'},
                {'name': 'conc', 'children': [{'name': 'b', 'task-uuid': 'b'}, {'name': 'c', 'task-uuid': 'c'}]},
            ]},
            {'name': 'd', 'task-uuid': 'd'},
        ]}}), 0.0)
    officer.advance_tasks(0.0)
    clients['/sam0/d'].state = ActionClientState.RUNNING
    officer.available.pop('/sam0/b')
    clients['/sam0/x'].state = ActionClientState.DONE
    published.clear()
    officer.advance_tasks(1.0)
    assert clients['/sam0/c'].sent == []
    to_d = [message.feedback for message in published.tst_feedback if message.task_uuid == 'd']
    assert to_d == ['cancelling: b failed']
    clients['/sam0/d'].state = ActionClientState.CANCELLED
    officer.advance_tasks(1.1)
    assert assert_failed(published.tst_response[-1], 'cm', 'm') == 'b: task not available'


# ---- WARA-PS 1.1.2 task feedback ------------------------------------------------


def test_feedback_carries_the_tasks_com_uuid_and_the_wara_ps_status_words() -> None:
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.publish_status(1.0, STAMP)
    assert document(published.exec_feedback[-1]) == {
        'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 't1', 'feedback': '', 'status': 'starting'}

    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    officer.publish_status(1.2, STAMP)
    assert document(published.exec_feedback[-1])['status'] == 'running'

    signal_task(officer, 't1', '$enough', 1.3)
    assert document(published.exec_feedback[-1])['status'] == 'finished'
    assert document(published.exec_feedback[-1])['com-uuid'] == 'c'


def test_a_failed_action_sends_failed_feedback() -> None:
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.advance_tasks(1.1)
    client.state = ActionClientState.ERROR
    officer.advance_tasks(1.2)
    assert document(published.exec_feedback[-1])['status'] == 'failed'


def test_a_leaf_that_fails_to_start_sends_failed_feedback_with_the_tsts_com_uuid() -> None:
    _, _, published = seq_then_conc_with_a_server_gone(['gone', 'drive'], gone='gone')
    to_gone = [document(message) for message in published.tst_feedback if message.task_uuid == 'gone']
    assert to_gone == [{'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 'gone', 'feedback': 'task not available',
                        'status': 'failed', 'tst-uuid': 'm'}]


def test_the_executing_rows_follow_the_task_from_planning_to_stopping() -> None:
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')

    def row() -> dict:
        officer.publish_status(1.0, STAMP)
        info = document(published.direct_execution_info[-1])['tasks-executing']
        assert info == json.loads(dumps(published.executing_tasks[-1]))
        return {key: info[0].get(key) for key in ('task-status', 'task-ttf')}

    assert row() == {'task-status': 'planning', 'task-ttf': None}
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    assert row() == {'task-status': 'running', 'task-ttf': -1}
    signal_task(officer, 't1', '$pause', 1.2)
    assert row() == {'task-status': 'paused', 'task-ttf': -1}
    signal_task(officer, 't1', '$abort', 1.3)
    assert row() == {'task-status': 'aborted', 'task-ttf': -1}


def tst_rows(published: Published) -> list[dict]:
    return document(published.tst_execution_info[-1])['tsts-executing']


def test_a_tsts_leaves_are_listed_with_the_direct_tasks_tagged_with_their_tst() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    start(officer, published, task_uuid='t1')
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': 'wait', 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    officer.publish_status(1.0, STAMP)
    rows = {row['task-uuid']: row for row in document(published.direct_execution_info[-1])['tasks-executing']}
    assert rows['a']['tst-uuid'] == 'm'
    assert 'tst-uuid' not in rows['t1']
    assert 'tasks-executing' not in document(published.tst_execution_info[-1])
    assert 'tasks-available' not in document(published.tst_execution_info[-1])
    assert tst_rows(published) == [{'tst-uuid': 'm', 'tst-status': 'running'}]


def test_a_tst_row_says_aborted_while_its_leaves_cancel_then_leaves_the_list() -> None:
    officer, client, published = officer_with()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    officer.publish_status(1.1, STAMP)
    assert tst_rows(published) == [{'tst-uuid': 'm', 'tst-status': 'running'}]
    signal_task(officer, 'a', '$abort', 1.2)
    officer.publish_status(1.2, STAMP)
    assert tst_rows(published) == [{'tst-uuid': 'm', 'tst-status': 'aborted'}]
    client.state = ActionClientState.CANCELLED
    officer.advance_tasks(1.3)
    officer.publish_status(1.3, STAMP)
    assert tst_rows(published) == []


def test_a_tst_row_says_enough_while_its_leaves_cancel_after_a_unit_enough() -> None:
    officer, client, published = officer_with()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    officer.handle_tst_command(json.dumps({'command': 'signal-unit', 'com-uuid': 'u', 'signal': '$enough'}), 1.2)
    officer.publish_status(1.2, STAMP)
    assert tst_rows(published) == [{'tst-uuid': 'm', 'tst-status': 'enough'}]


def test_enough_on_one_leaf_leaves_its_tst_running() -> None:
    officer, client, published = mission_leaf_stopped_with_enough()
    officer.publish_status(1.2, STAMP)
    assert tst_rows(published) == [{'tst-uuid': 'm', 'tst-status': 'running'}]


def test_the_tst_info_goes_out_when_the_tst_row_changes() -> None:
    officer, client, published = mission_leaf_stopped_with_enough()
    officer.publish_changed_execution_info(STAMP)
    rows_before = published.executing_tasks[-1]
    published.clear()
    # The leaf is already cancelling after its own $enough, so only the TST's row changes here.
    officer.handle_tst_command(json.dumps({'command': 'signal-unit', 'com-uuid': 'u', 'signal': '$enough'}), 1.3)
    officer.publish_changed_execution_info(STAMP)
    assert published.executing_tasks == [rows_before]
    assert tst_rows(published) == [{'tst-uuid': 'm', 'tst-status': 'enough'}]
    officer.publish_changed_execution_info(STAMP)
    assert len(published.tst_execution_info) == 1


# ---- replies to signals and queries ----------------------------------------------


def test_an_accepted_signal_task_answers_running_for_the_signalled_task() -> None:
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    for signal in ('$pause', '$continue', '$enough', '$abort'):
        published.clear()
        signal_task(officer, 't1', signal, 1.2, com_uuid=f'c{signal}')
        assert document(published.exec_response[-1]) == {
            'agent-uuid': '', 'com-uuid': f'c{signal}', 'task-uuid': 't1', 'response': 'running'}


def test_a_refused_signal_task_answers_failed_to_the_signal() -> None:
    officer, _, published = officer_with()
    signal_task(officer, 'gone', '$pause', 1.0, com_uuid='sig')
    assert assert_failed(published.exec_response[-1], 'sig', 'gone') == 'task not in current tasks'


def test_ping_query_and_signal_unit_replies_have_no_response_to() -> None:
    officer, _, published = officer_with()
    start(officer, published, task_uuid='t1')
    for command in (
        {'command': 'ping', 'com-uuid': 'p'},
        {'command': 'query-task', 'com-uuid': 'q', 'task-uuid': 't1'},
        {'command': 'signal-unit', 'com-uuid': 'u', 'signal': '$pause'},
    ):
        officer.handle_exec_command(json.dumps(command), 1.0)
        body = document(published.exec_response[-1])
        assert 'response-to' not in body
        assert body['com-uuid'] == command['com-uuid']
    assert document(published.exec_response[-2])['task-uuid'] == 't1'


def test_a_query_answers_the_task_state_in_the_feedback_word_or_says_it_is_not_found() -> None:
    officer, _, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.handle_exec_command(json.dumps({'command': 'query-task', 'com-uuid': 'q', 'task-uuid': 't1'}), 1.0)
    assert document(published.exec_response[-1])['response'] == 'starting'
    officer.handle_exec_command(json.dumps({'command': 'query-task', 'com-uuid': 'q2', 'task-uuid': 'nope'}), 1.0)
    assert document(published.exec_response[-1])['response'] == 'task not found'


def test_the_execution_infos_carry_the_stamp_they_are_given() -> None:
    officer, _, published = officer_with()
    officer.publish_status(1.0, STAMP)
    assert document(published.direct_execution_info[-1])['stamp'] == STAMP
    assert document(published.tst_execution_info[-1])['stamp'] == STAMP


def test_a_started_task_answers_running_then_feedback_starting() -> None:
    officer, _, published = officer_with()
    start(officer, published, task_uuid='t1')
    assert document(published.exec_response[-1])['response'] == 'running'
    [feedback] = published.exec_feedback
    assert document(feedback)['status'] == 'starting'
    assert document(feedback)['task-uuid'] == 't1'


def test_a_started_tst_leaf_sends_its_starting_feedback() -> None:
    officer, _, published = officer_with()
    published.clear()
    officer.handle_tst_command(json.dumps({'command': 'start-tst', 'com-uuid': 'c', 'tst': {
        'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': NAME, 'task-uuid': 'a', 'params': {}}]}}), 1.0)
    [feedback] = published.tst_feedback
    assert document(feedback)['status'] == 'starting'
    assert document(feedback)['task-uuid'] == 'a'


def test_a_refused_start_sends_failed_feedback_with_the_reason() -> None:
    officer, _, published = officer_with()
    start(officer, published, task_uuid='t1', name='no-such-task')
    [feedback] = published.exec_feedback
    assert document(feedback)['status'] == 'failed'
    assert document(feedback)['feedback'] == document(published.exec_response[-1])['fail-reason']


def test_a_start_sent_again_for_a_running_task_does_not_say_that_task_failed() -> None:
    officer, _, published = officer_with()
    start(officer, published, task_uuid='t1')
    start(officer, published, task_uuid='t1')
    assert document(published.exec_response[-1])['fail-reason'] == 'task-uuid already running'
    assert published.exec_feedback == []


def test_a_running_task_uuid_is_not_started_again_under_another_name() -> None:
    officer, clients, published = officer_with_clients([ROS, '/sam0/wait'])
    start(officer, published, task_uuid='t1')
    start(officer, published, task_uuid='t1', name='wait')
    assert document(published.exec_response[-1])['fail-reason'] == 'task-uuid already running'
    assert [task.uuid for task in officer.executing] == ['t1']


@pytest.mark.parametrize('command', ['signal-task', 'signal-unit'])
def test_pause_and_continue_send_the_new_status_at_once(command: str) -> None:
    officer, client, published = officer_with()
    start(officer, published, task_uuid='t1')
    officer.advance_tasks(1.1)
    client.state = ActionClientState.RUNNING
    for signal, status in (('$pause', 'paused'), ('$continue', 'running')):
        published.clear()
        officer.handle_exec_command(json.dumps(
            {'command': command, 'com-uuid': 's', 'task-uuid': 't1', 'signal': signal}), 1.2)
        [feedback] = published.exec_feedback
        assert document(feedback)['status'] == status
        assert document(feedback)['feedback'] == signal


def test_the_infos_go_out_when_the_rows_change_and_not_again_until_they_do() -> None:
    officer, client, published = officer_with()
    officer.publish_status(0.5, STAMP)
    published.clear()
    officer.publish_changed_execution_info(STAMP)
    assert published.direct_execution_info == []

    start(officer, published, task_uuid='t1')
    officer.publish_changed_execution_info(STAMP)
    [info] = published.direct_execution_info
    assert [row['task-status'] for row in document(info)['tasks-executing']] == ['planning']
    assert len(published.tst_execution_info) == 1
    assert len(published.executing_tasks) == 1

    officer.publish_changed_execution_info(STAMP)
    assert len(published.direct_execution_info) == 1

    officer.advance_tasks(1.1)
    officer.publish_changed_execution_info(STAMP)
    assert [row['task-status'] for row in document(published.direct_execution_info[-1])['tasks-executing']] == ['running']
