"""WarapsServices against a fake service caller: what a service command becomes, and what it answers."""

import json

from waraps_officer.replies import ServiceExecutionInfo, ServiceFeedback, ServiceRow, TaskReply, dumps
from waraps_officer.services import CancelCall, ServiceAnswer, WarapsServices

SERVICE_ROS_NAME = '/sam0/fence_keeper'
SERVICE_WARAPS_NAME = 'fence-keeper'
TIMEOUT_S = 5.0
LIVELINESS_S = 3.0


class FakeCaller:
    """Records each call's (task_uuid, params); the test answers it, or does not."""

    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, dict], ServiceAnswer]] = []
        self.released: list[str] = []

    def __call__(self, task_uuid: str, params: str, on_answer: ServiceAnswer) -> CancelCall:
        self.calls.append(((task_uuid, json.loads(params)), on_answer))

        def cancel() -> None:
            self.released.append(task_uuid)

        return cancel


class ServicesRig:
    """A WarapsServices and everything it published, as JSON documents."""

    def __init__(self) -> None:
        self.callers: dict[str, FakeCaller] = {}
        self.responses: list[dict] = []
        self.feedback: list[dict] = []
        self.info: list[dict] = []
        self.executing: list[list[str]] = []
        self.services = WarapsServices(
            caller_factory=self._make_caller,
            agent_uuid=lambda: 'agent',
            name='sam0',
            rate_hz=1.0,
            liveliness_s=LIVELINESS_S,
            answer_timeout_s=TIMEOUT_S,
            publish_response=lambda reply: self.responses.append(_doc(reply)),
            publish_feedback=lambda message: self.feedback.append(_doc(message)),
            publish_execution_info=lambda info: self.info.append(_doc(info)),
            publish_executing=lambda names: self.executing.append(names),
        )

    def _make_caller(self, ros_name: str) -> FakeCaller:
        self.callers[ros_name] = FakeCaller()
        return self.callers[ros_name]

    def command(self, now_s: float = 0.0, name: str = SERVICE_WARAPS_NAME, **task: object) -> None:
        self.services.handle_command(json.dumps({
            'com-uuid': 'c', 'task-uuid': 't', 'task': {'name': name, **task},
        }), now_s)


def _doc(record: TaskReply | ServiceFeedback | ServiceExecutionInfo) -> dict:
    return json.loads(dumps(record))


def _rig_with_one_service() -> ServicesRig:
    rig = ServicesRig()
    rig.services.track_service(SERVICE_ROS_NAME, 0.0)
    return rig


def test_a_command_calls_the_service_with_its_task_uuid_and_params():
    rig = _rig_with_one_service()
    rig.command(params={'polygon': [1, 2]}, agents=['/sam0'])
    [(sent, _)] = rig.callers[SERVICE_ROS_NAME].calls
    assert sent == ('t', {'polygon': [1, 2]})
    assert rig.responses == []


def test_a_command_without_params_calls_with_empty_params():
    rig = _rig_with_one_service()
    rig.command()
    [(sent, _)] = rig.callers[SERVICE_ROS_NAME].calls
    assert sent == ('t', {})


def test_the_caller_is_made_once_when_the_service_is_first_heard():
    rig = _rig_with_one_service()
    first = rig.callers[SERVICE_ROS_NAME]
    rig.services.track_service(SERVICE_ROS_NAME, 1.0)
    assert rig.callers[SERVICE_ROS_NAME] is first


def test_an_accepted_call_answers_finished_on_the_next_tick():
    rig = _rig_with_one_service()
    rig.command()
    [(_, answer)] = rig.callers[SERVICE_ROS_NAME].calls
    answer(True, '')
    assert rig.responses == []   # the callback only stores it
    rig.services.reply_to_calls(0.1)
    assert rig.responses == [{'agent-uuid': 'agent', 'com-uuid': 'c', 'task-uuid': 't', 'response': 'finished'}]
    rig.services.reply_to_calls(0.2)
    assert len(rig.responses) == 1


def test_a_refused_call_answers_failed_with_the_services_reason():
    rig = _rig_with_one_service()
    rig.command()
    [(_, answer)] = rig.callers[SERVICE_ROS_NAME].calls
    answer(False, 'polygon is not closed')
    rig.services.reply_to_calls(0.1)
    assert rig.responses == [{
        'agent-uuid': 'agent',
        'com-uuid': 'c',
        'task-uuid': 't',
        'response': 'failed',
        'fail-reason': 'polygon is not closed',
        'response-to': 'c',
    }]


def test_a_service_that_never_answers_fails_after_the_timeout_and_a_late_answer_is_dropped():
    rig = _rig_with_one_service()
    rig.command(now_s=10.0)
    [(_, answer)] = rig.callers[SERVICE_ROS_NAME].calls
    rig.services.reply_to_calls(10.0 + TIMEOUT_S)
    assert rig.responses == []
    rig.services.reply_to_calls(10.0 + TIMEOUT_S + 0.1)
    assert rig.responses[-1]['response'] == 'failed'
    assert rig.responses[-1]['fail-reason'] == 'service did not answer'
    answer(True, '')
    rig.services.reply_to_calls(20.0)
    assert len(rig.responses) == 1


def test_an_unknown_service_and_a_malformed_command_answer_failed():
    rig = _rig_with_one_service()
    rig.command(name='nope')
    assert rig.responses[-1]['fail-reason'] == 'service not available'
    assert rig.responses[-1]['task-uuid'] == 't'
    rig.services.handle_command(json.dumps({'com-uuid': 'c2', 'task-uuid': 't2'}), 0.0)
    assert rig.responses[-1] == {
        'agent-uuid': 'agent',
        'com-uuid': 'c2',
        'task-uuid': 't2',
        'response': 'failed',
        'fail-reason': "a service command needs 'task-uuid' and a 'task' with a 'name'",
        'response-to': 'c2',
    }
    rig.services.handle_command('not json', 0.0)
    assert rig.responses[-1]['response'] == 'failed'
    assert rig.callers[SERVICE_ROS_NAME].calls == []


def test_a_silent_service_fails_the_call_that_was_waiting():
    rig = _rig_with_one_service()
    rig.command(now_s=0.0)
    rig.services.publish_status(LIVELINESS_S + 0.1)
    assert rig.info[-1]['services-available'] == []
    rig.services.reply_to_calls(LIVELINESS_S + 0.1)
    assert rig.responses[-1]['response'] == 'failed'
    assert rig.responses[-1]['fail-reason'] == 'service not available'
    assert rig.callers[SERVICE_ROS_NAME].released == ['t']
    [(_, answer)] = rig.callers[SERVICE_ROS_NAME].calls
    answer(True, '')
    rig.services.reply_to_calls(LIVELINESS_S + 1.0)
    assert len(rig.responses) == 1


def test_a_reply_that_arrived_beats_a_service_that_went_silent():
    rig = _rig_with_one_service()
    rig.command(now_s=0.0)
    [(_, answer)] = rig.callers[SERVICE_ROS_NAME].calls
    rig.services.publish_status(LIVELINESS_S + 0.1)
    answer(True, '')
    rig.services.reply_to_calls(LIVELINESS_S + 0.1)
    assert rig.responses[-1]['response'] == 'finished'
    assert rig.callers[SERVICE_ROS_NAME].released == []


def test_a_silent_service_is_forgotten():
    rig = _rig_with_one_service()
    rig.services.publish_status(LIVELINESS_S)
    assert [row['name'] for row in rig.info[-1]['services-available']] == [SERVICE_WARAPS_NAME]
    rig.services.publish_status(LIVELINESS_S + 0.1)
    assert rig.info[-1]['services-available'] == []
    rig.command(now_s=LIVELINESS_S + 0.1)
    assert rig.responses[-1]['fail-reason'] == 'service not available'


def test_the_running_heartbeat_is_services_executing_until_it_stops():
    rig = _rig_with_one_service()
    rig.services.track_running_service(SERVICE_ROS_NAME, 1.0)
    rig.services.publish_status(1.0)
    row = {'name': SERVICE_WARAPS_NAME, 'last_seen': 1.0, 'ros_name': SERVICE_ROS_NAME}
    assert rig.info[-1]['services-executing'] == [row]
    assert rig.executing[-1] == [SERVICE_WARAPS_NAME]
    assert rig.info[-1]['type'] == 'ServiceExecutionInfo'
    rig.services.publish_status(1.0 + LIVELINESS_S + 0.1)
    assert rig.info[-1]['services-executing'] == []
    assert rig.executing[-1] == []


def test_service_feedback_is_forwarded_with_its_task_uuid_and_name():
    rig = ServicesRig()
    rig.services.forward_feedback(json.dumps({
        'service': SERVICE_ROS_NAME,
        'task-uuid': 't',
        'feedback': 'fence up',
    }))
    assert rig.feedback == [{
        'agent-uuid': 'agent',
        'task-uuid': 't',
        'name': SERVICE_WARAPS_NAME,
        'feedback': 'fence up',
    }]
    rig.services.forward_feedback('not json')
    rig.services.forward_feedback(json.dumps({'service': SERVICE_ROS_NAME}))
    assert len(rig.feedback) == 1


def test_service_rows_have_no_signals():
    assert ServiceRow(SERVICE_WARAPS_NAME, 1.0, SERVICE_ROS_NAME).document() == {
        'name': SERVICE_WARAPS_NAME,
        'last_seen': 1.0,
        'ros_name': SERVICE_ROS_NAME,
    }
