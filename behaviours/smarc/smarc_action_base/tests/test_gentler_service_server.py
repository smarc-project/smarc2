"""GentlerServiceServer on a private domain, called the way any node would."""

import json
import time

import pytest
from rclpy.node import Node
from std_msgs.msg import String

from smarc_action_base.gentler_action_server import GentlerActionServer
from smarc_action_base.gentler_service_server import GentlerServiceServer
from smarc_action_base.testing import MakeNode, wait_for
from smarc_msgs.msg import Topics as SmarcTopics
from smarc_msgs.srv import BaseService

SERVICE = 'fence'


class ScriptedService:
    """A GentlerServiceServer whose on_set_received follows a script.

    ``answer`` is what on_set_received returns, typed ``object`` so a test can
    hand back a wrong type too; ``throw`` makes it raise.
    ``sets`` holds the params it was given, so a test can see what arrived.
    """

    def __init__(self,
                 node: Node,
                 answer: object = (True, ''),
                 throw: bool = False) -> None:
        self.answer: object = answer
        self.throw: bool = throw
        self.sets: list[dict] = []
        self.server = GentlerServiceServer(
            node,
            SERVICE,
            self.on_set)

    def on_set(self, params: dict) -> object:
        if self.throw:
            raise RuntimeError('boom')
        self.sets.append(params)
        return self.answer


def request(uuid: str, **params: object) -> BaseService.Request:
    return BaseService.Request(task_uuid=uuid, params=json.dumps(params))


def call(node: Node,
         req: BaseService.Request,
         service: str = SERVICE) -> BaseService.Response:
    client = node.create_client(BaseService, service)
    assert client.wait_for_service(timeout_sec=5.0)
    future = client.call_async(req)
    assert wait_for(future.done)
    node.destroy_client(client)
    return future.result()


def listen(node: Node,
           topic: str) -> list[tuple[float, str]]:
    """Every String heard on ``topic``, with the wall time it arrived."""
    heard: list[tuple[float, str]] = []
    node.create_subscription(
        String,
        topic,
        lambda msg: heard.append((time.monotonic(), msg.data)),
        10)
    return heard


@pytest.mark.parametrize('answer', [(True, ''), True])
def test_accepted_set_reaches_the_callback_with_no_reason(ros_graph: MakeNode,
                                                          answer: tuple[bool, str] | bool) -> None:
    service = ScriptedService(ros_graph('server'), answer=answer)
    reply = call(ros_graph('client'), request('u1', enabled=True, ceiling=5))
    assert reply.accepted is True
    assert reply.failure_reason == ''
    assert service.sets == [{'enabled': True, 'ceiling': 5}]


def test_refused_set_replies_the_callbacks_reason(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'), answer=(False, 'ceiling below floor'))
    reply = call(ros_graph('client'), request('u1', enabled=True))
    assert reply.accepted is False
    assert reply.failure_reason == 'ceiling below floor'
    assert service.sets == [{'enabled': True}]


@pytest.mark.parametrize('answer', [False, (False, ''), None, (None, '')])
def test_a_refusal_without_a_reason_is_sent_as_missing(ros_graph: MakeNode,
                                                       answer: tuple[bool | None, str] | bool | None) -> None:
    """An empty reason and None both come back as MISSING_REASON."""
    ScriptedService(ros_graph('server'), answer=answer)
    reply = call(ros_graph('client'), request('u1'))
    assert reply.accepted is False
    assert reply.failure_reason == GentlerActionServer.MISSING_REASON


@pytest.mark.parametrize('answer', ['yes', ('no', ''), (False, 5)])
def test_a_wrong_answer_type_fails_loudly_and_latches(ros_graph: MakeNode,
                                                      answer: object) -> None:
    """A return value that is not (bool, str), bool or None is reported as the wrong type."""
    service = ScriptedService(ros_graph('server'), answer=answer)
    client = ros_graph('client')
    reply = call(client, request('u1'))
    assert reply.accepted is False
    assert reply.failure_reason.startswith('on_set_received returned the wrong type: expected')

    service.answer = (True, '')
    reply = call(client, request('u2'))
    assert reply.accepted is False
    assert reply.failure_reason == GentlerServiceServer.FAILED_REASON


def test_bad_json_is_refused_without_calling_back(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'))
    client = ros_graph('client')
    for not_json in ('{not json', ''):
        reply = call(client, BaseService.Request(task_uuid='u1', params=not_json))
        assert reply.accepted is False
        assert reply.failure_reason.startswith(f'{GentlerServiceServer.NOT_VALID_JSON_REASON} ')
    for not_an_object in ([1], 'x'):
        reply = call(client, BaseService.Request(task_uuid='u1', params=json.dumps(not_an_object)))
        assert reply.accepted is False
        assert reply.failure_reason == GentlerServiceServer.PARAMS_NOT_A_JSON_OBJECT_REASON
    assert service.sets == []
    assert call(client, request('u2', enabled=False)).accepted is True


def test_an_empty_task_uuid_is_accepted_and_tags_feedback_empty(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'))
    client = ros_graph('client')
    feedback = listen(client, SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC)
    assert wait_for(lambda: client.count_publishers(SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC) > 0)
    assert call(client, request('', enabled=True)).accepted is True
    assert service.sets == [{'enabled': True}]
    service.server.send_feedback('fence is up')
    assert wait_for(lambda: feedback)
    assert json.loads(feedback[-1][1])['task-uuid'] == ''


def test_a_callback_exception_latches_and_says_so_once(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'), throw=True)
    client = ros_graph('client')
    feedback = listen(client, SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC)
    heartbeats = listen(client, SmarcTopics.WARA_PS_SERVICE_HB_TOPIC)
    # The one feedback goes out once; a subscriber that has not matched yet would miss it.
    assert wait_for(lambda: client.count_publishers(SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC) > 0)
    reply = call(client, request('u1'))
    assert reply.accepted is False
    assert reply.failure_reason == 'on_set_received raised: boom'

    service.throw = False
    for uuid in ('u2', 'u3'):
        reply = call(client, request(uuid, enabled=True))
        assert reply.accepted is False
        assert reply.failure_reason == GentlerServiceServer.FAILED_REASON
    assert service.sets == []

    beats_at_latch = len(heartbeats)
    time.sleep(GentlerServiceServer.HEARTBEAT_PERIOD_S * 2.5)
    assert [json.loads(data)['feedback'] for _, data in feedback] == [GentlerServiceServer.FAILED_REASON]
    assert len(heartbeats) >= beats_at_latch + 2


def test_heartbeat_is_the_name_a_caller_calls(ros_graph: MakeNode) -> None:
    """A node in another namespace calls the service by the name it heard on the heartbeat."""
    service = ScriptedService(ros_graph('server', namespace='/sam0'))
    officer = ros_graph('officer', namespace='/elsewhere')
    heard = listen(ros_graph('listener', namespace='/sam0'), SmarcTopics.WARA_PS_SERVICE_HB_TOPIC)
    assert wait_for(lambda: heard)
    assert heard[-1][1] == '/sam0/fence'

    reply = call(officer, request('u1', enabled=True), service=heard[-1][1])
    assert reply.accepted is True
    assert service.sets == [{'enabled': True}]


def test_heartbeat_is_once_a_second(ros_graph: MakeNode) -> None:
    ScriptedService(ros_graph('server'))
    heard = listen(ros_graph('listener'), SmarcTopics.WARA_PS_SERVICE_HB_TOPIC)
    assert wait_for(lambda: len(heard) >= 4, timeout_s=6.0)
    gaps = [later[0] - earlier[0] for earlier, later in zip(heard, heard[1:])]
    assert all(0.7 < gap < 1.3 for gap in gaps), gaps


def test_running_heartbeat_only_between_set_running_true_and_false(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server', namespace='/sam0'))
    listener = ros_graph('listener', namespace='/sam0')
    running = listen(listener, SmarcTopics.WARA_PS_SERVICE_RUNNING_HB_TOPIC)
    # Matched first, so hearing nothing means nothing was sent.
    assert wait_for(lambda: listener.count_publishers(SmarcTopics.WARA_PS_SERVICE_RUNNING_HB_TOPIC) > 0)
    time.sleep(GentlerServiceServer.HEARTBEAT_PERIOD_S * 2.5)
    assert running == []

    service.server.set_running(True)
    assert wait_for(lambda: len(running) >= 2, timeout_s=4.0)
    assert all(data == '/sam0/fence' for _, data in running)

    service.server.set_running(False)
    count = len(running)
    time.sleep(GentlerServiceServer.HEARTBEAT_PERIOD_S * 2.5)
    # A beat already being published when the timer stopped may still land; no more after it.
    assert len(running) <= count + 1


def test_feedback_carries_the_last_accepted_sets_uuid(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server', namespace='/sam0'))
    client = ros_graph('client', namespace='/sam0')
    feedback = listen(client, SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC)
    assert wait_for(lambda: client.count_publishers(SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC) > 0)
    assert call(client, request('u1')).accepted
    service.answer = (False, 'no')
    assert call(client, request('u2')).accepted is False

    service.server.send_feedback('fence is up')
    assert wait_for(lambda: feedback)
    assert json.loads(feedback[-1][1]) == {
        'service': '/sam0/fence',
        'task-uuid': 'u1',
        'feedback': 'fence is up',
    }


def test_two_clients_call_the_same_service(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'))
    first = call(ros_graph('officer'), request('u1', enabled=True))
    second = call(ros_graph('someone_else'), request('u2', enabled=False))
    assert first.accepted and second.accepted
    assert second.failure_reason == ''
    assert service.sets == [{'enabled': True}, {'enabled': False}]


def test_feedback_sent_while_taking_a_set_carries_that_sets_uuid(ros_graph: MakeNode) -> None:
    """send_feedback called inside on_set_received carries the uuid of the request being answered."""
    server_node = ros_graph('server', namespace='/sam0')
    server: GentlerServiceServer | None = None

    def report_on_set(params: dict) -> tuple[bool, str]:
        server.send_feedback('fence is up')
        return True, ''

    server = GentlerServiceServer(server_node, SERVICE, report_on_set)
    client = ros_graph('client', namespace='/sam0')
    feedback = listen(client, SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC)
    assert wait_for(lambda: client.count_publishers(SmarcTopics.WARA_PS_SERVICE_FEEDBACK_TOPIC) > 0)
    assert call(client, request('u1')).accepted
    assert wait_for(lambda: feedback)
    assert json.loads(feedback[-1][1])['task-uuid'] == 'u1'
