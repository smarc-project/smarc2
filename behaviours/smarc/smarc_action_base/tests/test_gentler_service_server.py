"""GentlerServiceServer on a private domain, called the way any node would."""

import json
import time

from collections.abc import Callable

from rclpy.node import Node
from std_msgs.msg import String

from smarc_action_base.gentler_service_server import GentlerServiceServer
from smarc_msgs.msg import Topics as SmarcTopics
from smarc_msgs.srv import BaseService

SERVICE = 'fence'

# The ros_graph fixture from conftest.py: makes a node on the test's private domain.
MakeNode = Callable[..., Node]


class ScriptedService:
    """A GentlerServiceServer whose on_set_received follows a script.

    ``refusal`` is what on_set_received returns (None accepts); ``throw`` makes it raise,
    ``state_throws`` makes give_state raise, ``state_breaks_on_set`` sets it once a
    set is taken. The state is the last params it took,
    so a test can see what arrived; ``state_reads`` counts the give_state calls.
    """

    def __init__(self,
                 node: Node,
                 refusal: str | None = None,
                 throw: bool = False,
                 state_throws: bool = False,
                 state_breaks_on_set: bool = False) -> None:
        self.refusal: str | None = refusal
        self.throw: bool = throw
        self.state_throws: bool = state_throws
        self.state_breaks_on_set: bool = state_breaks_on_set
        self.sets: list[dict] = []
        self.state: str = 'idle'
        self.state_reads: int = 0
        self.server = GentlerServiceServer(
            node,
            SERVICE,
            self.on_set,
            self.give_state)

    def give_state(self) -> str:
        self.state_reads += 1
        if self.state_throws:
            raise RuntimeError('state gone')
        return self.state

    def on_set(self, params: dict) -> str | None:
        if self.throw:
            raise RuntimeError('boom')
        self.sets.append(params)
        if self.refusal is None:
            self.state = f'enabled={params.get("enabled")}'
            self.state_throws = self.state_breaks_on_set
        return self.refusal


def wait_for(predicate: Callable[[], object],
             timeout_s: float = 5.0,
             period_s: float = 0.02) -> object:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(period_s)
    return predicate()


def envelope(uuid: str, **params: object) -> str:
    return json.dumps({'task-uuid': uuid, 'name': SERVICE, 'agents': ['/sam0'], 'params': params})


def call(node: Node,
         text: str,
         service: str = f'{SERVICE}/{GentlerServiceServer.SET_SERVICE}') -> BaseService.Response:
    client = node.create_client(BaseService, service)
    assert client.wait_for_service(timeout_sec=5.0)
    future = client.call_async(BaseService.Request(envelope=String(data=text)))
    assert wait_for(future.done)
    node.destroy_client(client)
    return future.result()


def listen_to_heartbeats(node: Node) -> list[tuple[float, dict]]:
    heard: list[tuple[float, dict]] = []
    node.create_subscription(
        String,
        SmarcTopics.WARA_PS_SERVICE_HB_TOPIC,
        lambda msg: heard.append((time.monotonic(), json.loads(msg.data))),
        10)
    return heard


def test_accepted_set_reaches_the_callback_with_no_reason(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'))
    reply = call(ros_graph('client'), envelope('u1', enabled=True, ceiling=5))
    assert reply.accepted is True
    assert reply.failure_reason == ''
    assert service.sets == [{'enabled': True, 'ceiling': 5}]


def test_refused_set_replies_the_callbacks_reason(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'), refusal='ceiling below floor')
    reply = call(ros_graph('client'), envelope('u1', enabled=True))
    assert reply.accepted is False
    assert reply.failure_reason == 'ceiling below floor'
    assert service.sets == [{'enabled': True}]


def test_an_empty_refusal_still_has_a_reason(ros_graph: MakeNode) -> None:
    ScriptedService(ros_graph('server'), refusal='')
    reply = call(ros_graph('client'), envelope('u1'))
    assert reply.accepted is False
    assert reply.failure_reason == 'Refused: no reason given'


def test_bad_json_is_refused_without_calling_back(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'))
    client = ros_graph('client')
    reply = call(client, '{not json')
    assert reply.accepted is False
    assert 'not JSON' in reply.failure_reason
    assert call(client, json.dumps({'params': {}})).failure_reason == 'Refused: envelope has no task-uuid'
    assert call(client, json.dumps({'task-uuid': 'u1', 'params': [1]})).accepted is False
    assert service.sets == []
    assert call(client, envelope('u2', enabled=False)).accepted is True


def test_a_callback_exception_latches_until_restart(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'), throw=True)
    client = ros_graph('client')
    reply = call(client, envelope('u1'))
    assert reply.accepted is False
    assert 'boom' in reply.failure_reason

    service.throw = False
    reply = call(client, envelope('u2', enabled=True))
    assert reply.accepted is False
    assert reply.failure_reason == f'Refused: {GentlerServiceServer.FAILED_STATE}'
    assert service.sets == []


def test_heartbeat_names_the_service_with_state_and_last_uuid(ros_graph: MakeNode) -> None:
    ScriptedService(ros_graph('server', namespace='/sam0'))
    listener = ros_graph('listener', namespace='/sam0')
    heard = listen_to_heartbeats(listener)
    assert wait_for(lambda: heard)
    assert heard[-1][1] == {
        'name': '/sam0/fence',
        'set-service': '/sam0/fence/set',
        'state': 'idle',
        'last-set-uuid': None,
    }

    assert call(listener, envelope('u1', enabled=True)).accepted
    assert wait_for(lambda: heard[-1][1]['last-set-uuid'] == 'u1')
    assert heard[-1][1]['state'] == 'enabled=True'


def test_the_heartbeats_set_service_is_callable_as_is(ros_graph: MakeNode) -> None:
    """The officer lives in another namespace and calls the name it heard, untouched."""
    service = ScriptedService(ros_graph('server', namespace='/sam0'))
    officer = ros_graph('officer', namespace='/elsewhere')
    heard = listen_to_heartbeats(ros_graph('listener', namespace='/sam0'))
    assert wait_for(lambda: heard)
    reply = call(officer, envelope('u1', enabled=True), service=heard[-1][1]['set-service'])
    assert reply.accepted is True
    assert service.sets == [{'enabled': True}]


def test_a_refused_set_keeps_the_last_accepted_uuid(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'))
    client = ros_graph('client')
    heard = listen_to_heartbeats(client)
    assert call(client, envelope('u1')).accepted
    service.refusal = 'no'
    assert call(client, envelope('u2')).accepted is False
    time.sleep(GentlerServiceServer.HEARTBEAT_PERIOD_S * 1.5)
    assert heard[-1][1]['last-set-uuid'] == 'u1'


def test_heartbeat_is_once_a_second(ros_graph: MakeNode) -> None:
    ScriptedService(ros_graph('server'))
    heard = listen_to_heartbeats(ros_graph('listener'))
    assert wait_for(lambda: len(heard) >= 4, timeout_s=6.0)
    gaps = [later[0] - earlier[0] for earlier, later in zip(heard, heard[1:])]
    assert all(0.7 < gap < 1.3 for gap in gaps), gaps


def test_two_clients_call_the_same_service(ros_graph: MakeNode) -> None:
    """The point of a service over an action server: nobody owns it."""
    service = ScriptedService(ros_graph('server'))
    first = call(ros_graph('officer'), envelope('u1', enabled=True))
    second = call(ros_graph('someone_else'), envelope('u2', enabled=False))
    assert first.accepted and second.accepted
    assert second.failure_reason == ''
    assert service.sets == [{'enabled': True}, {'enabled': False}]


def test_a_set_does_not_ask_for_the_state(ros_graph: MakeNode) -> None:
    """The state is on the heartbeat only, so a broken give_state cannot spoil a set."""
    # Broken only from the set on, so a heartbeat before the call cannot latch first.
    service = ScriptedService(ros_graph('server'), state_breaks_on_set=True)
    client = ros_graph('client')
    heard = listen_to_heartbeats(client)
    reads_before = service.state_reads
    reply = call(client, envelope('u1', enabled=True))
    assert reply.accepted is True
    assert reply.failure_reason == ''
    assert service.state_reads == reads_before

    assert wait_for(lambda: heard and heard[-1][1]['state'] == GentlerServiceServer.FAILED_STATE)
    assert heard[-1][1]['last-set-uuid'] == 'u1'
    reply = call(client, envelope('u2'))
    assert reply.accepted is False
    assert reply.failure_reason == f'Refused: {GentlerServiceServer.FAILED_STATE}'


def test_a_latched_heartbeat_says_failed_and_stops_asking_for_state(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'), throw=True)
    client = ros_graph('client')
    heard = listen_to_heartbeats(client)
    assert call(client, envelope('u1')).accepted is False
    reads_at_latch = service.state_reads
    time.sleep(GentlerServiceServer.HEARTBEAT_PERIOD_S * 2.5)
    assert heard[-1][1]['state'] == GentlerServiceServer.FAILED_STATE
    assert service.state_reads == reads_at_latch


def test_give_state_throwing_in_the_heartbeat_is_read_once(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'), state_throws=True)
    heard = listen_to_heartbeats(ros_graph('listener'))
    assert wait_for(lambda: len(heard) >= 3, timeout_s=5.0)
    assert service.state_reads == 1
    assert all(beat['state'] == GentlerServiceServer.FAILED_STATE for _, beat in heard)
