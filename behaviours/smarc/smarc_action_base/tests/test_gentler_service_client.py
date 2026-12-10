"""GentlerServiceClient against a real GentlerServiceServer on a private domain."""

import json
import time

import pytest
from rclpy.node import Node

from smarc_action_base.gentler_service_client import GentlerServiceClient, ServiceClientState
from smarc_action_base.testing import MakeNode, wait_for
from smarc_msgs.srv import BaseService

from test_gentler_service_server import ScriptedService

SERVICE = 'fence'


def test_server_alive_is_false_without_a_server(ros_graph: MakeNode) -> None:
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.state is ServiceClientState.DISCONNECTED
    assert client.call({'enabled': True}) is False
    assert client.server_alive(timeout_s=0.3) is False
    assert client.state is ServiceClientState.DISCONNECTED
    assert client.call({'enabled': True}) is False


def test_accepted_call_returns_the_reply(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'), answer=(True, ''))
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.server_alive()
    assert client.call({'ceiling': 5}, task_uuid='u1')
    assert client.call({'ceiling': 9}) is False

    assert wait_for(lambda: client.poll().answered)
    report = client.poll()
    assert report.accepted
    assert report.failure_reason == ''
    assert service.sets == [{'ceiling': 5}]


def test_refused_call_keeps_the_reason(ros_graph: MakeNode) -> None:
    ScriptedService(ros_graph('server'), answer=(False, 'too small'))
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.server_alive()
    assert client.call({'waypoints': []})

    assert wait_for(lambda: client.poll().answered)
    report = client.poll()
    assert report.accepted is False
    assert report.failure_reason == 'too small'


def test_get_ready_lets_the_next_call_through(ros_graph: MakeNode) -> None:
    service = ScriptedService(ros_graph('server'))
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.server_alive()
    assert client.call({'n': 1})
    assert wait_for(lambda: client.poll().answered)

    assert client.call({'n': 2}) is False
    client.get_ready()
    assert client.poll().answered is False
    assert client.call({'n': 2})
    assert wait_for(lambda: client.poll().answered)
    assert service.sets == [{'n': 1}, {'n': 2}]


def test_a_reply_after_get_ready_is_ignored(ros_graph: MakeNode) -> None:
    node = ros_graph('server')
    first = {'slow': True}

    def on_call(request: BaseService.Request, response: BaseService.Response) -> BaseService.Response:
        if json.loads(request.params) == first:
            time.sleep(0.4)
            response.accepted = False
            response.failure_reason = 'slow'
            return response
        response.accepted = True
        return response

    node.create_service(BaseService, SERVICE, on_call)
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.server_alive()
    assert client.call(first)
    client.get_ready()
    assert client.call({'slow': False})

    assert wait_for(lambda: client.poll().answered)
    time.sleep(0.6)
    report = client.poll()
    assert report.accepted
    assert report.failure_reason == ''


def test_a_value_that_will_not_encode_leaves_the_client_ready(ros_graph: MakeNode) -> None:
    ScriptedService(ros_graph('server'))
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.server_alive()
    with pytest.raises(TypeError):
        client.call({'nope': object()})
    assert client.state is ServiceClientState.READY
    assert client.call({'ceiling': 1})
    assert wait_for(lambda: client.poll().answered)


def test_params_have_to_be_a_dict(ros_graph: MakeNode) -> None:
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    with pytest.raises(TypeError):
        client.call(['nope'])  # type: ignore[arg-type]


def test_task_uuid_and_params_reach_the_server(ros_graph: MakeNode) -> None:
    node: Node = ros_graph('server')
    seen: list[BaseService.Request] = []

    def on_call(request: BaseService.Request, response: BaseService.Response) -> BaseService.Response:
        seen.append(request)
        response.accepted = True
        return response

    node.create_service(BaseService, SERVICE, on_call)
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.server_alive()
    assert client.call({'ceiling': 1}, task_uuid='u1')
    assert wait_for(lambda: client.poll().answered)
    assert seen[0].task_uuid == 'u1'
    assert json.loads(seen[0].params) == {'ceiling': 1}


def test_a_server_that_leaves_ends_the_call(ros_graph: MakeNode) -> None:
    hold = {'open': True}

    def on_call(request: BaseService.Request, response: BaseService.Response) -> BaseService.Response:
        while hold['open']:
            time.sleep(0.02)
        response.accepted = True
        return response

    node: Node = ros_graph('server')
    service = node.create_service(BaseService, SERVICE, on_call)
    client = GentlerServiceClient(ros_graph('client'), SERVICE)
    assert client.server_alive()
    assert client.call({'n': 1})
    node.destroy_service(service)
    assert wait_for(lambda: client.poll().state is ServiceClientState.DISCONNECTED)
    hold['open'] = False
    time.sleep(0.3)
    assert client.poll().state is ServiceClientState.DISCONNECTED
    node.create_service(BaseService, SERVICE, on_call)
    assert client.call({'n': 2})
