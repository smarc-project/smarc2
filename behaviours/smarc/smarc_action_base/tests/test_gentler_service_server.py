"""GentlerServiceServer on a private domain, called the way any node would."""

import json
import time

from std_msgs.msg import String

from smarc_action_base.gentler_service_server import GentlerServiceServer
from smarc_msgs.msg import Topics as SmarcTopics
from smarc_msgs.srv import BaseService

SERVICE = 'fence'


class ScriptedService:
    """A GentlerServiceServer whose on_set_received follows a script.

    ``refusal`` is what on_set_received returns (None accepts); ``throw`` makes it raise.
    The state is the last params it took, so a test can see what arrived.
    """

    def __init__(self, node, refusal=None, throw=False):
        self.refusal = refusal
        self.throw = throw
        self.sets = []
        self.state = 'idle'
        self.server = GentlerServiceServer(
            node,
            SERVICE,
            self.on_set,
            lambda: self.state)

    def on_set(self, params):
        if self.throw:
            raise RuntimeError('boom')
        self.sets.append(params)
        if self.refusal is None:
            self.state = f'enabled={params.get("enabled")}'
        return self.refusal


def wait_for(predicate, timeout_s=5.0, period_s=0.02):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(period_s)
    return predicate()


def envelope(uuid, **params):
    return json.dumps({'task-uuid': uuid, 'name': SERVICE, 'agents': ['/sam0'], 'params': params})


def call(node, text, service=f'{SERVICE}/{GentlerServiceServer.SET_SERVICE}'):
    client = node.create_client(BaseService, service)
    assert client.wait_for_service(timeout_sec=5.0)
    future = client.call_async(BaseService.Request(request=String(data=text)))
    assert wait_for(future.done)
    node.destroy_client(client)
    return future.result()


def listen_to_heartbeats(node):
    heard = []
    node.create_subscription(
        String,
        SmarcTopics.WARA_PS_SERVICE_HB_TOPIC,
        lambda msg: heard.append((time.monotonic(), json.loads(msg.data))),
        10)
    return heard


def test_accepted_set_reaches_the_callback_and_replies_the_state(ros_graph):
    service = ScriptedService(ros_graph('server'))
    reply = call(ros_graph('client'), envelope('u1', enabled=True, ceiling=5))
    assert reply.accepted is True
    assert reply.message == 'enabled=True'
    assert service.sets == [{'enabled': True, 'ceiling': 5}]


def test_refused_set_replies_the_callbacks_reason(ros_graph):
    service = ScriptedService(ros_graph('server'), refusal='ceiling below floor')
    reply = call(ros_graph('client'), envelope('u1', enabled=True))
    assert reply.accepted is False
    assert reply.message == 'ceiling below floor'
    assert service.sets == [{'enabled': True}]


def test_bad_json_is_refused_without_calling_back(ros_graph):
    service = ScriptedService(ros_graph('server'))
    client = ros_graph('client')
    reply = call(client, '{not json')
    assert reply.accepted is False
    assert 'not JSON' in reply.message
    assert call(client, json.dumps({'params': {}})).message == 'Refused: request has no task-uuid'
    assert call(client, json.dumps({'task-uuid': 'u1', 'params': [1]})).accepted is False
    assert service.sets == []
    assert call(client, envelope('u2', enabled=False)).accepted is True


def test_a_callback_exception_latches_until_restart(ros_graph):
    service = ScriptedService(ros_graph('server'), throw=True)
    client = ros_graph('client')
    reply = call(client, envelope('u1'))
    assert reply.accepted is False
    assert 'boom' in reply.message

    service.throw = False
    reply = call(client, envelope('u2', enabled=True))
    assert reply.accepted is False
    assert 'restart' in reply.message
    assert service.sets == []


def test_heartbeat_names_the_service_with_state_and_last_uuid(ros_graph):
    ScriptedService(ros_graph('server', namespace='/sam0'))
    listener = ros_graph('listener', namespace='/sam0')
    heard = listen_to_heartbeats(listener)
    assert wait_for(lambda: heard)
    assert heard[-1][1] == {'name': '/sam0/fence', 'state': 'idle', 'last-set-uuid': None}

    assert call(listener, envelope('u1', enabled=True)).accepted
    assert wait_for(lambda: heard[-1][1]['last-set-uuid'] == 'u1')
    assert heard[-1][1] == {'name': '/sam0/fence', 'state': 'enabled=True', 'last-set-uuid': 'u1'}


def test_a_refused_set_keeps_the_last_accepted_uuid(ros_graph):
    service = ScriptedService(ros_graph('server'))
    client = ros_graph('client')
    heard = listen_to_heartbeats(client)
    assert call(client, envelope('u1')).accepted
    service.refusal = 'no'
    assert call(client, envelope('u2')).accepted is False
    time.sleep(GentlerServiceServer.HEARTBEAT_PERIOD_S * 1.5)
    assert heard[-1][1]['last-set-uuid'] == 'u1'


def test_heartbeat_is_once_a_second(ros_graph):
    ScriptedService(ros_graph('server'))
    heard = listen_to_heartbeats(ros_graph('listener'))
    assert wait_for(lambda: len(heard) >= 4, timeout_s=6.0)
    gaps = [later[0] - earlier[0] for earlier, later in zip(heard, heard[1:])]
    assert all(0.7 < gap < 1.3 for gap in gaps), gaps


def test_two_clients_call_the_same_service(ros_graph):
    """The point of a service over an action server: nobody owns it."""
    service = ScriptedService(ros_graph('server'))
    first = call(ros_graph('officer'), envelope('u1', enabled=True))
    second = call(ros_graph('someone_else'), envelope('u2', enabled=False))
    assert first.accepted and second.accepted
    assert second.message == 'enabled=False'
    assert service.sets == [{'enabled': True}, {'enabled': False}]
