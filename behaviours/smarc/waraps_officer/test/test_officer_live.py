"""Ros2WarapsOfficer on a private graph, with a GentlerActionServer as the task and a GentlerServiceServer as the service."""

import json
import time

import pytest
from rclpy.parameter import Parameter
from smarc_action_base.gentler_action_server import GentlerActionServer
from smarc_action_base.gentler_service_server import GentlerServiceServer
from smarc_msgs.msg import Topics
from smarc_utilities.testing import wait_for
from std_msgs.msg import Int8, String

from waraps_officer.ros2waraps_officer import Ros2WarapsOfficer

ROOT = '/sam0'


class Heard:
    def __init__(self, node, topics):
        self.last = {}
        for topic in topics:
            node.create_subscription(String, topic, self._cb(topic), 10)

    def _cb(self, topic):
        def cb(msg):
            self.last[topic] = json.loads(msg.data)
        return cb


def _officer(ros_graph, **params):
    overrides = [Parameter('robot_name', value='sam0'), Parameter('pulse_rate', value=10.0),
                 Parameter('tick_rate', value=20.0), Parameter('health_timeout_s', value=5.0)]
    overrides += [Parameter(name, value=value) for name, value in params.items()]
    node = ros_graph('waraps_officer', ROOT, parameter_overrides=overrides)
    Ros2WarapsOfficer(node)
    return node


def test_robot_name_is_required(ros_graph):
    with pytest.raises(ValueError, match='robot_name'):
        Ros2WarapsOfficer(ros_graph('waraps_officer', ROOT))


def test_health_error_rejects_the_start(ros_graph):
    _officer(ros_graph)
    commander = ros_graph('commander', ROOT)
    health = commander.create_publisher(Int8, Topics.VEHICLE_HEALTH_TOPIC, 10)
    command = commander.create_publisher(String, Topics.WARA_PS_EXEC_COMMAND_TOPIC, 10)
    heard = Heard(ros_graph('listener', ROOT), [Topics.WARA_PS_EXEC_RESPONSE_TOPIC])

    def send():
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_ERROR))
        command.publish(String(data=json.dumps({
            'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't',
            'task': {'name': 'wait', 'params': {}},
        })))
        return heard.last.get(Topics.WARA_PS_EXEC_RESPONSE_TOPIC)

    response = wait_for(send)
    assert response['response'] == 'failed'
    assert response['fail-reason'] == 'vehicle health status is not ok'
    assert response['response-to'] == 'c'
    assert response['task-uuid'] == 't'


def test_a_task_runs_and_the_executing_list_empties(ros_graph):
    ticks = 0

    def loop() -> tuple[bool | None, str]:
        nonlocal ticks
        ticks += 1
        return (True, '') if ticks >= 3 else (None, '')

    server = ros_graph('wait_server', ROOT)
    GentlerActionServer(server,
                        'wait',
                        lambda goal: (True, ''),
                        lambda: True,
                        lambda: None,
                        loop,
                        lambda: 'working',
                        20.0)
    _officer(ros_graph)

    commander = ros_graph('commander', ROOT)
    health = commander.create_publisher(Int8, Topics.VEHICLE_HEALTH_TOPIC, 10)
    heartbeats = commander.create_publisher(String, Topics.WARA_PS_ACTION_SERVER_HB_TOPIC, 10)
    command = commander.create_publisher(String, Topics.WARA_PS_EXEC_COMMAND_TOPIC, 10)
    heard = Heard(ros_graph('listener', ROOT), [
        Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC,
        Topics.WARA_PS_EXEC_RESPONSE_TOPIC,
        Topics.WARA_PS_EXEC_FEEDBACK_TOPIC,
        Topics.WARA_PS_SENSOR_EXECUTING_TASKS_TOPIC,
    ])
    def advertise():
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
        heartbeats.publish(String(data='/sam0/wait'))
        info = heard.last.get(Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC) or {}
        return any(task['name'] == 'wait' for task in info.get('tasks-available', []))

    wait_for(advertise)

    def start():
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
        command.publish(String(data=json.dumps({
            'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't',
            'task': {'name': 'wait', 'params': {}},
        })))
        response = heard.last.get(Topics.WARA_PS_EXEC_RESPONSE_TOPIC) or {}
        return response if response.get('response') == 'running' else None

    started = wait_for(start)
    assert started['task-uuid'] == 't'
    feedback = wait_for(lambda: heard.last.get(Topics.WARA_PS_EXEC_FEEDBACK_TOPIC))
    assert feedback['task-uuid'] == 't'
    assert feedback['com-uuid'] == 'c'
    assert wait_for(lambda: heard.last.get(Topics.WARA_PS_SENSOR_EXECUTING_TASKS_TOPIC) == [])
    assert wait_for(lambda: (heard.last.get(Topics.WARA_PS_EXEC_RESPONSE_TOPIC) or {}).get('response') == 'finished')
    assert heard.last[Topics.WARA_PS_EXEC_RESPONSE_TOPIC] == {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 't', 'response': 'finished'}


def test_a_tasks_timeout_param_reaches_the_server_and_the_task_runs_past_it(ros_graph):
    goals = []
    ticks = 0

    def loop() -> tuple[bool | None, str]:
        nonlocal ticks
        ticks += 1
        return (True, '') if ticks >= 30 else (None, '')

    def take_goal(goal: dict) -> tuple[bool, str]:
        goals.append(goal)
        return True, ''

    # 30 ticks at 20 Hz is about 1.5 s, three times the task's own timeout of 0.5 s.
    server = ros_graph('wait_server', ROOT)
    GentlerActionServer(server,
                        'wait',
                        take_goal,
                        lambda: True,
                        lambda: None,
                        loop,
                        lambda: 'working',
                        20.0)
    _officer(ros_graph)

    commander = ros_graph('commander', ROOT)
    health = commander.create_publisher(Int8, Topics.VEHICLE_HEALTH_TOPIC, 10)
    heartbeats = commander.create_publisher(String, Topics.WARA_PS_ACTION_SERVER_HB_TOPIC, 10)
    command = commander.create_publisher(String, Topics.WARA_PS_EXEC_COMMAND_TOPIC, 10)
    heard = Heard(ros_graph('listener', ROOT), [
        Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC,
        Topics.WARA_PS_EXEC_RESPONSE_TOPIC,
        Topics.WARA_PS_EXEC_FEEDBACK_TOPIC,
    ])

    def advertise() -> bool:
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
        heartbeats.publish(String(data='/sam0/wait'))
        info = heard.last.get(Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC) or {}
        return any(task['name'] == 'wait' for task in info.get('tasks-available', []))

    wait_for(advertise)

    def start() -> dict | None:
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
        command.publish(String(data=json.dumps({
            'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't',
            'task': {'name': 'wait', 'params': {'timeout': 0.5}},
        })))
        response = heard.last.get(Topics.WARA_PS_EXEC_RESPONSE_TOPIC) or {}
        return response if response.get('response') == 'running' else None

    wait_for(start)

    def ended() -> dict | None:
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
        feedback = heard.last.get(Topics.WARA_PS_EXEC_FEEDBACK_TOPIC) or {}
        return feedback if feedback.get('status') in ('finished', 'failed', 'aborted') else None

    assert (wait_for(ended, timeout_s=8.0) or {}).get('status') == 'finished'
    assert goals == [{'timeout': 0.5}]
    assert ticks >= 30


def test_a_failed_action_reaches_the_response_with_the_servers_reason(ros_graph):
    server = ros_graph('wait_server', ROOT)
    GentlerActionServer(server,
                        'wait',
                        lambda goal: (True, ''),
                        lambda: True,
                        lambda: None,
                        lambda: (False, 'waypoint is on land'),
                        lambda: 'working',
                        20.0)
    _officer(ros_graph)

    commander = ros_graph('commander', ROOT)
    health = commander.create_publisher(Int8, Topics.VEHICLE_HEALTH_TOPIC, 10)
    heartbeats = commander.create_publisher(String, Topics.WARA_PS_ACTION_SERVER_HB_TOPIC, 10)
    command = commander.create_publisher(String, Topics.WARA_PS_EXEC_COMMAND_TOPIC, 10)
    heard = Heard(ros_graph('listener', ROOT), [
        Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC,
        Topics.WARA_PS_EXEC_RESPONSE_TOPIC,
    ])

    def advertise() -> bool:
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
        heartbeats.publish(String(data='/sam0/wait'))
        info = heard.last.get(Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC) or {}
        return any(task['name'] == 'wait' for task in info.get('tasks-available', []))

    wait_for(advertise)
    health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
    command.publish(String(data=json.dumps({
        'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't',
        'task': {'name': 'wait', 'params': {}},
    })))

    def failed() -> dict | None:
        health.publish(Int8(data=Topics.VEHICLE_HEALTH_READY))
        response = heard.last.get(Topics.WARA_PS_EXEC_RESPONSE_TOPIC) or {}
        return response if response.get('response') == 'failed' else None

    response = wait_for(failed, timeout_s=8.0)
    assert response['fail-reason'] == 'waypoint is on land'
    assert response['response-to'] == 'c'
    assert response['task-uuid'] == 't'


SERVICE = 'fence_keeper'
SERVICE_WARAPS_NAME = 'fence-keeper'


class ServiceRig:
    """The officer, a commander that sends service commands, and a listener on every service output."""

    def __init__(self, ros_graph, **params) -> None:
        _officer(ros_graph, **params)
        commander = ros_graph('commander', ROOT)
        self.command = commander.create_publisher(String, Topics.WARA_PS_SRV_COMMAND_TOPIC, 10)
        self.heard = Heard(ros_graph('listener', ROOT), [
            Topics.WARA_PS_SRV_EXECUTION_INFO_TOPIC,
            Topics.WARA_PS_SRV_RESPONSE_TOPIC,
            Topics.WARA_PS_SRV_FEEDBACK_TOPIC,
            Topics.WARA_PS_SENSOR_EXECUTING_SERVICES_TOPIC,
        ])

    def advertised(self, name: str = SERVICE_WARAPS_NAME) -> bool:
        info = self.heard.last.get(Topics.WARA_PS_SRV_EXECUTION_INFO_TOPIC) or {}
        return any(row['name'] == name for row in info.get('services-available', []))

    def call(self, name: str = SERVICE_WARAPS_NAME, timeout_s: float = 5.0, **params) -> dict | None:
        """One command, once the officer hears the topic."""
        assert wait_for(lambda: self.command.get_subscription_count() > 0)
        self.command.publish(String(data=json.dumps({
            'com-uuid': 'c', 'task-uuid': 't', 'task': {'name': name, 'params': params},
        })))
        return wait_for(lambda: self.heard.last.get(Topics.WARA_PS_SRV_RESPONSE_TOPIC), timeout_s=timeout_s)


def _service(ros_graph, on_set_received) -> GentlerServiceServer:
    return GentlerServiceServer(ros_graph('fence_keeper', ROOT), SERVICE, on_set_received)


def test_a_service_is_advertised_apart_from_tasks_and_an_accepted_call_answers_finished(ros_graph):
    sets = []

    def on_set(params: dict) -> tuple[bool, str]:
        sets.append(params)
        return True, ''

    _service(ros_graph, on_set)
    rig = ServiceRig(ros_graph)
    assert wait_for(rig.advertised)
    info = rig.heard.last[Topics.WARA_PS_SRV_EXECUTION_INFO_TOPIC]
    assert info['services-available'][0]['ros_name'] == '/sam0/fence_keeper'
    assert rig.call(polygon=[1, 2]) == {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 't', 'response': 'finished'}
    assert sets == [{'polygon': [1, 2]}]


def test_a_second_call_while_the_first_is_out_is_refused(ros_graph):
    sets = []

    def on_set(params: dict) -> tuple[bool, str]:
        sets.append(params)
        if params['n'] == 1:
            time.sleep(0.3)
        return True, ''

    _service(ros_graph, on_set)
    rig = ServiceRig(ros_graph)
    assert wait_for(rig.advertised)
    heard: list[dict] = []
    ros_graph('responses', ROOT).create_subscription(
        String,
        Topics.WARA_PS_SRV_RESPONSE_TOPIC,
        lambda msg: heard.append(json.loads(msg.data)),
        10,
    )
    assert wait_for(lambda: rig.command.get_subscription_count() > 0)
    for task_uuid, n in (('t1', 1), ('t2', 2)):
        rig.command.publish(String(data=json.dumps({
            'com-uuid': task_uuid,
            'task-uuid': task_uuid,
            'task': {'name': SERVICE_WARAPS_NAME, 'params': {'n': n}},
        })))
    assert wait_for(lambda: len(heard) >= 2, timeout_s=5.0)
    by_task = {row['task-uuid']: row for row in heard}
    assert by_task['t2']['response'] == 'failed'
    assert by_task['t2']['fail-reason'] == 'service is busy'
    assert by_task['t1']['response'] == 'finished'
    assert sets == [{'n': 1}]


def test_a_refused_call_answers_failed_with_the_services_reason(ros_graph):
    _service(ros_graph, lambda params: (False, 'polygon is not closed'))
    rig = ServiceRig(ros_graph)
    assert wait_for(rig.advertised)
    assert rig.call() == {'agent-uuid': '', 'com-uuid': 'c', 'task-uuid': 't', 'response': 'failed',
                          'fail-reason': 'polygon is not closed', 'response-to': 'c'}


def test_a_bare_false_answers_missing_reason(ros_graph):
    _service(ros_graph, lambda params: False)
    rig = ServiceRig(ros_graph)
    assert wait_for(rig.advertised)
    assert rig.call()['fail-reason'] == GentlerActionServer.MISSING_REASON


def test_an_unknown_service_answers_not_available(ros_graph):
    rig = ServiceRig(ros_graph)
    response = rig.call(name='nope')
    assert response['response'] == 'failed'
    assert response['fail-reason'] == 'service not available'


def test_a_timed_out_call_does_not_block_the_next(ros_graph):
    def on_set(params: dict) -> tuple[bool, str]:
        if params.get('slow'):
            time.sleep(0.6)
        return True, ''

    _service(ros_graph, on_set)
    rig = ServiceRig(ros_graph, service_answer_timeout_s=0.4)
    assert wait_for(rig.advertised)
    assert wait_for(lambda: rig.command.get_subscription_count() > 0)
    rig.command.publish(String(data=json.dumps({
        'com-uuid': 'slow', 'task-uuid': 'slow',
        'task': {'name': SERVICE_WARAPS_NAME, 'params': {'slow': True}},
    })))

    def timed_out() -> dict | None:
        response = rig.heard.last.get(Topics.WARA_PS_SRV_RESPONSE_TOPIC) or {}
        return response if response.get('task-uuid') == 'slow' else None

    assert wait_for(timed_out, timeout_s=3.0)['fail-reason'] == 'service did not answer'
    rig.command.publish(String(data=json.dumps({
        'com-uuid': 'next', 'task-uuid': 'next',
        'task': {'name': SERVICE_WARAPS_NAME, 'params': {}},
    })))

    def finished() -> dict | None:
        response = rig.heard.last.get(Topics.WARA_PS_SRV_RESPONSE_TOPIC) or {}
        return response if response.get('task-uuid') == 'next' else None

    response = wait_for(finished, timeout_s=5.0)
    assert response['response'] == 'finished', response


def test_a_service_that_heartbeats_but_has_no_server_is_not_ready(ros_graph):
    # A heartbeat with no service behind it. The call is not queued.
    rig = ServiceRig(ros_graph, service_answer_timeout_s=0.5)
    heartbeats = ros_graph('ghost', ROOT).create_publisher(String, Topics.WARA_PS_SERVICE_HB_TOPIC, 10)

    def advertise() -> bool:
        heartbeats.publish(String(data='/sam0/ghost'))
        return rig.advertised('ghost')

    assert wait_for(advertise)
    response = rig.call(name='ghost')
    assert response['response'] == 'failed'
    assert response['fail-reason'] == 'service is not ready'


def test_a_running_service_is_in_services_executing_and_its_feedback_is_forwarded(ros_graph):
    def on_set(params: dict) -> tuple[bool, str]:
        server.set_running(True)
        server.send_feedback('fence up')
        return True, ''

    server = _service(ros_graph, on_set)
    rig = ServiceRig(ros_graph)
    assert wait_for(rig.advertised)
    assert wait_for(lambda: rig.heard.last.get(Topics.WARA_PS_SENSOR_EXECUTING_SERVICES_TOPIC) == [])
    assert rig.call()['response'] == 'finished'
    assert wait_for(lambda: rig.heard.last.get(Topics.WARA_PS_SRV_FEEDBACK_TOPIC)) == {
        'agent-uuid': '', 'task-uuid': 't', 'name': SERVICE_WARAPS_NAME, 'feedback': 'fence up'}

    def executing() -> list:
        return rig.heard.last.get(Topics.WARA_PS_SENSOR_EXECUTING_SERVICES_TOPIC) or []

    assert wait_for(lambda: executing() == [SERVICE_WARAPS_NAME])
    info = rig.heard.last[Topics.WARA_PS_SRV_EXECUTION_INFO_TOPIC]
    assert [row['name'] for row in info['services-executing']] == [SERVICE_WARAPS_NAME]


def test_execution_info_stamps_are_wall_clock_while_the_node_runs_on_sim_time(ros_graph, sim_clock):
    """In the sim the ROS clock is sim time; WARA-PS stamps are UTC epoch seconds."""
    node = _officer(ros_graph, use_sim_time=True)
    heard = Heard(ros_graph('listener', ROOT), [Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC])
    info = wait_for(lambda: heard.last.get(Topics.WARA_PS_DIRECT_EXECUTION_INFO_TOPIC))
    assert node.get_clock().now().nanoseconds * 1e-9 < 10000
    assert info['stamp'] == pytest.approx(time.time(), abs=5.0)
