"""GentlerActionClient against a real GentlerActionServer on a private domain."""

import json
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace

import pytest
from action_msgs.msg import GoalStatus
from rclpy.node import Node

from smarc_action_base.gentler_action_client import GentlerActionClient
from smarc_action_base.gentler_action_server import GentlerActionServer, split_verdict
from smarc_action_base.smarc_action_base import ActionClientState
from smarc_action_base.testing import wait_for
from smarc_msgs.action import BaseAction

ACTION = 'wait'


class ScriptedServer:
    """A GentlerActionServer whose loop_inner follows a script.

    ``ticks_to_finish`` loop calls return (None, ''), then (``outcome``,
    ``failure_reason``) is returned (True = succeed, False = fail, None = run
    until cancelled; an exception as ``outcome`` is raised). The goal callback
    returns (``accept_goals``, ``refusal_reason``).
    ``accept_delay_s`` holds the goal response, so a test can act while the
    client is still SENT.
    """

    def __init__(self,
                 node: Node,
                 ticks_to_finish: int = 3,
                 outcome: bool | None | Exception = True,
                 failure_reason: str = '',
                 accept_goals: bool = True,
                 refusal_reason: str = '',
                 accept_cancels: bool = True,
                 accept_delay_s: float = 0.0):
        self.ticks_to_finish = ticks_to_finish
        self.outcome = outcome
        self.failure_reason = failure_reason
        self.accept_goals = accept_goals
        self.refusal_reason = refusal_reason
        self.accept_cancels = accept_cancels
        self.accept_delay_s = accept_delay_s
        self.goals = []
        self.cancels = 0
        self.ticks = 0
        self.server = GentlerActionServer(
            node, ACTION,
            self.on_goal, self.on_cancel, self.prepare, self.loop, self.feedback,
            loop_frequency=20.0)

    def on_goal(self, goal: dict) -> tuple[bool, str]:
        time.sleep(self.accept_delay_s)
        self.goals.append(goal)
        return self.accept_goals, self.refusal_reason

    def on_cancel(self) -> bool:
        self.cancels += 1
        return self.accept_cancels

    def prepare(self) -> None:
        self.ticks = 0

    def loop(self) -> tuple[bool | None, str]:
        self.ticks += 1
        if self.ticks < self.ticks_to_finish:
            return None, ''
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome, self.failure_reason

    def feedback(self) -> str:
        return f'tick {self.ticks}'


def finished(client):
    return client.poll().finished


def test_server_alive_is_false_without_a_server(ros_graph):
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive(timeout_s=0.3) is False
    assert client.state is ActionClientState.DISCONNECTED


def test_goal_runs_to_done_with_feedback(ros_graph):
    server = ScriptedServer(ros_graph('server'), ticks_to_finish=4, outcome=True)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.state is ActionClientState.READY

    assert client.send(json.dumps({'seconds': 1})) is True
    assert wait_for(lambda: finished(client))

    report = client.poll()
    assert report.succeeded
    assert report.state is ActionClientState.DONE
    assert report.failure_reason is None
    assert report.feedback.startswith('tick ')
    assert report.timed_out is False
    assert report.elapsed_s > 0
    assert server.goals == [{'seconds': 1}]


def test_malformed_goal_is_refused_and_the_next_goal_runs(ros_graph):
    server = ScriptedServer(ros_graph('server'), ticks_to_finish=2, outcome=True)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    expected_reasons = {
        '{not json': GentlerActionServer.NOT_VALID_JSON_REASON,
        '42': GentlerActionServer.NOT_A_JSON_OBJECT_REASON,
    }
    for bad_goal, expected_reason in expected_reasons.items():
        client.get_ready()
        assert client.send(bad_goal)
        assert wait_for(lambda: finished(client))
        report = client.poll()
        # Refused with a reason, so accepted and aborted at once: ERROR, not REJECTED.
        assert report.state is ActionClientState.ERROR
        assert report.failure_reason.startswith(expected_reason)

    client.get_ready()
    assert client.send(json.dumps({'n': 1}))
    assert wait_for(lambda: finished(client))
    assert client.poll().succeeded
    assert server.goals == [{'n': 1}]


def test_failed_goal_is_error(ros_graph):
    ScriptedServer(ros_graph('server'), ticks_to_finish=2, outcome=False)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    assert client.poll().state is ActionClientState.ERROR


def test_refusal_with_a_reason_reaches_the_client(ros_graph):
    """ROS goal rejection carries no text, so the server accepts and aborts at once."""
    server = ScriptedServer(ros_graph('server'),
                            accept_goals=False,
                            refusal_reason='No AUV position yet.')
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason == 'No AUV position yet.'
    assert server.ticks == 0                                    # the loop never ran


def test_a_refused_goal_does_not_refuse_the_next_one(ros_graph):
    server = ScriptedServer(ros_graph('server'),
                            ticks_to_finish=2,
                            outcome=True,
                            accept_goals=False,
                            refusal_reason='Not yet.')
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    assert client.poll().failure_reason == 'Not yet.'

    server.accept_goals = True
    server.refusal_reason = ''
    client.get_ready()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.succeeded
    assert report.failure_reason is None


def test_refusal_reasons_stay_with_their_own_goal(ros_graph):
    """Two goal requests can both be between accept and execute, since goal
    callbacks run on a reentrant group. The goal accepted plainly must run its
    loop, and the refused one must get its own reason, whatever order they
    execute in."""
    server = ScriptedServer(ros_graph('server'), ticks_to_finish=1, outcome=True)
    refused_goal = BaseAction.Goal()
    refused_goal.goal.data = json.dumps({'n': 1})
    accepted_goal = BaseAction.Goal()
    accepted_goal.goal.data = json.dumps({'n': 2})

    server.accept_goals = False
    server.refusal_reason = 'Not this one.'
    server.server.goal_callback(refused_goal)
    server.accept_goals = True
    server.refusal_reason = ''
    server.server.goal_callback(accepted_goal)

    def handle_for(goal):
        calls = []
        return SimpleNamespace(
            request=goal,
            is_cancel_requested=False,
            calls=calls,
            succeed=lambda: calls.append('succeed'),
            abort=lambda: calls.append('abort'),
            canceled=lambda: calls.append('canceled'),
            publish_feedback=lambda feedback: None,
        )

    accepted_handle = handle_for(accepted_goal)
    refused_handle = handle_for(refused_goal)
    accepted_result = server.server.execution_callback(accepted_handle)
    refused_result = server.server.execution_callback(refused_handle)

    assert accepted_handle.calls == ['succeed']
    assert accepted_result.success is True
    assert accepted_result.failure_reason == ''
    assert refused_handle.calls == ['abort']
    assert refused_result.failure_reason == 'Not this one.'
    assert server.ticks == 1                    # only the accepted goal looped


def test_loop_failure_reason_reaches_the_client(ros_graph):
    ScriptedServer(ros_graph('server'),
                   ticks_to_finish=2,
                   outcome=False,
                   failure_reason='Lost the buoy.')
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason == 'Lost the buoy.'


def test_a_crashed_loop_says_why_and_later_goals_are_refused_with_a_reason(ros_graph):
    ScriptedServer(ros_graph('server'), ticks_to_finish=2,
                   outcome=RuntimeError('sensor unplugged'))
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert 'sensor unplugged' in report.failure_reason

    client.get_ready()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert 'restart' in report.failure_reason


def test_a_loop_returning_none_keeps_looping(ros_graph):
    server = ScriptedServer(ros_graph('server'), ticks_to_finish=10**6, outcome=True)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: server.ticks >= 5)
    report = client.poll()
    assert report.state is ActionClientState.RUNNING
    assert report.feedback.startswith('tick ')
    client.cancel()
    assert wait_for(lambda: finished(client))


def test_refusal_with_an_empty_reason_says_missing_reason(ros_graph):
    """A missing reason still shows on the wire, so this is no plain ROS rejection."""
    ScriptedServer(ros_graph('server'), accept_goals=False, refusal_reason='')
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason == GentlerActionServer.MISSING_REASON


def test_failure_with_an_empty_reason_says_missing_reason(ros_graph):
    ScriptedServer(ros_graph('server'), ticks_to_finish=2, outcome=False, failure_reason='')
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason == GentlerActionServer.MISSING_REASON


def bare_server(node: Node, accept: bool, loop_results: list[bool | None]) -> Callable[[], int]:
    """A server whose callbacks return bare bools and None, the way unswept ones do.

    The loop returns ``loop_results`` one by one, then repeats the last.
    Returns a function giving the tick count, so a test can watch it.
    """
    ticks = 0

    def loop() -> bool | None:
        nonlocal ticks
        ticks += 1
        return loop_results[min(ticks, len(loop_results)) - 1]

    GentlerActionServer(node,
                        ACTION,
                        lambda goal: accept,
                        lambda: True,
                        lambda: None,
                        loop,
                        lambda: f'tick {ticks}',
                        loop_frequency=20.0)
    return lambda: ticks


def test_bare_true_accepts_bare_none_keeps_looping_and_bare_true_succeeds(ros_graph):
    ticks = bare_server(ros_graph('server'), accept=True, loop_results=[None, None, None, True])
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.succeeded
    assert report.failure_reason is None
    assert ticks() == 4


def test_bare_false_refusal_says_missing_reason(ros_graph):
    ticks = bare_server(ros_graph('server'), accept=False, loop_results=[True])
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason == GentlerActionServer.MISSING_REASON
    assert ticks() == 0


def test_bare_false_from_the_loop_says_missing_reason(ros_graph):
    bare_server(ros_graph('server'), accept=True, loop_results=[None, False])
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason == GentlerActionServer.MISSING_REASON


def test_a_busy_server_still_rejects_plainly(ros_graph):
    """The one refusal with no reason: a second goal while one is running."""
    ScriptedServer(ros_graph('server'), outcome=None)
    first = GentlerActionClient(ros_graph('first'), ACTION)
    second = GentlerActionClient(ros_graph('second'), ACTION)
    assert first.server_alive() and second.server_alive()
    assert first.send('{}')
    assert wait_for(lambda: first.poll().state is ActionClientState.RUNNING)
    assert second.send('{}')
    assert wait_for(lambda: finished(second))
    report = second.poll()
    assert report.state is ActionClientState.REJECTED
    assert report.failure_reason is None
    first.cancel()
    assert wait_for(lambda: finished(first))


def test_a_callback_returning_something_else_fails_where_the_caller_sees_it(ros_graph):
    GentlerActionServer(ros_graph('server'),
                        ACTION,
                        lambda goal: [False, 'a list, not a tuple'],
                        lambda: True,
                        lambda: None,
                        lambda: (True, ''),
                        lambda: '')
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason.startswith('on_goal_received returned the wrong type: expected (bool, str), bool or None')


def test_a_loop_returning_something_else_says_the_return_was_wrong(ros_graph):
    GentlerActionServer(ros_graph('server'),
                        ACTION,
                        lambda goal: True,
                        lambda: True,
                        lambda: None,
                        lambda: ['nope'],
                        lambda: '')
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.ERROR
    assert report.failure_reason.startswith('loop_inner returned the wrong type: expected (bool, str), bool or None')


def test_cancel_mid_run(ros_graph):
    server = ScriptedServer(ros_graph('server'), outcome=None)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: client.poll().state is ActionClientState.RUNNING)

    client.cancel()
    assert wait_for(lambda: finished(client))
    report = client.poll()
    assert report.state is ActionClientState.CANCELLED
    assert report.cancel_refused is False
    assert report.failure_reason == GentlerActionServer.CANCELLED_REASON
    assert server.cancels == 1


def test_refused_cancel_leaves_the_goal_running(ros_graph):
    server = ScriptedServer(ros_graph('server'), outcome=None, accept_cancels=False)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: client.poll().state is ActionClientState.RUNNING)

    client.cancel()
    assert wait_for(lambda: client.poll().cancel_refused)
    report = client.poll()
    assert report.state is ActionClientState.RUNNING
    assert report.running is True
    assert report.finished is False
    assert server.cancels == 1


def test_a_late_cancel_response_is_not_this_goal(ros_graph):
    from action_msgs.srv import CancelGoal
    client = GentlerActionClient(ros_graph('client'), ACTION)
    refused = SimpleNamespace(goals_canceling=[], return_code=CancelGoal.Response.ERROR_NONE)
    ended = SimpleNamespace(goals_canceling=[], return_code=CancelGoal.Response.ERROR_GOAL_TERMINATED)

    client.state = ActionClientState.RUNNING
    client._on_cancel_response(refused)
    assert client.poll().cancel_refused is False

    client._cancel_open = True
    client.state = ActionClientState.RUNNING
    client._on_cancel_response(refused)
    report = client.poll()
    assert report.cancel_refused is True
    assert report.state is ActionClientState.RUNNING

    client.get_ready()
    client._on_cancel_response(refused)
    assert client.poll().cancel_refused is False

    client._cancel_open = True
    client.state = ActionClientState.CANCELLING
    client._on_cancel_response(ended)
    report = client.poll()
    assert report.cancel_refused is False
    assert report.state is ActionClientState.CANCELLING


def test_an_open_cancel_is_not_sent_again(ros_graph):
    client = GentlerActionClient(ros_graph('client'), ACTION)
    client._cancel_open = True
    client.state = ActionClientState.RUNNING
    client._goal_handle = object()
    client.cancel()
    assert client._cancel_open is True
    assert client.state is ActionClientState.RUNNING
    assert client._cancel_pending is False


def test_an_accepted_cancel_waits_for_the_result(ros_graph):
    from action_msgs.srv import CancelGoal
    client = GentlerActionClient(ros_graph('client'), ACTION)
    accepted = SimpleNamespace(goals_canceling=[object()], return_code=CancelGoal.Response.ERROR_NONE)

    client._cancel_open = True
    client._result_seen = False
    client.state = ActionClientState.CANCELLED
    client._on_cancel_response(accepted)
    assert client.state is ActionClientState.CANCELLING
    assert client._cancel_open is True
    assert client.poll().cancel_refused is False

    client._result_seen = True
    client.state = ActionClientState.CANCELLED
    client._on_cancel_response(accepted)
    assert client.state is ActionClientState.CANCELLED


def _result_future(success: bool, status: int):
    from rclpy.task import Future
    future = Future()
    future.set_result(SimpleNamespace(
        result=SimpleNamespace(success=success, failure_reason=''),
        status=status))
    return future


def _accepted_cancel_future():
    from action_msgs.msg import GoalInfo
    from action_msgs.srv import CancelGoal
    from rclpy.task import Future
    response = CancelGoal.Response()
    response.goals_canceling = [GoalInfo()]
    future = Future()
    future.set_result(response)
    return future


def _cancelling(node) -> GentlerActionClient:
    client = GentlerActionClient(node, ACTION)
    client.state = ActionClientState.CANCELLING
    client._cancel_open = True
    client._goal_handle = object()
    return client


@pytest.mark.parametrize('success, status, ended', [
    (True, GoalStatus.STATUS_SUCCEEDED, ActionClientState.DONE),
    (False, GoalStatus.STATUS_ABORTED, ActionClientState.ERROR),
])
def test_a_cancel_response_after_the_result_leaves_the_goal_ended(ros_graph, success, status, ended):
    client = _cancelling(ros_graph('client'))
    client._wrap_result_callback(_result_future(success, status))
    assert client.state is ended
    client._wrap_cancel_callback(client._on_cancel_response, client._goal_handle, _accepted_cancel_future())
    assert client.state is ended


def test_an_old_cancel_response_leaves_the_next_goal_sent(ros_graph):
    """The result, then get_ready and a new send, then the previous goal's cancel response."""
    client = _cancelling(ros_graph('client'))
    cancelled = client._goal_handle
    client._wrap_result_callback(_result_future(True, GoalStatus.STATUS_SUCCEEDED))
    client.get_ready()
    assert client.send('{}')
    assert client.state is ActionClientState.SENT
    client._wrap_cancel_callback(client._on_cancel_response, cancelled, _accepted_cancel_future())
    assert client.state is ActionClientState.SENT
    from rclpy.task import Future
    empty = Future()
    empty.set_result(None)
    client._wrap_cancel_callback(client._on_cancel_response, cancelled, empty)
    assert client.state is ActionClientState.SENT


def test_a_result_beside_the_cancel_response_is_not_overwritten(ros_graph):
    """The result is handled on another thread while the cancel response is handled."""
    client = _cancelling(ros_graph('client'))
    start = threading.Barrier(2)

    def land_the_result() -> None:
        start.wait()
        client._wrap_result_callback(_result_future(True, GoalStatus.STATUS_SUCCEEDED))

    for _ in range(30):
        client.state = ActionClientState.CANCELLING
        client._cancel_open = True
        client._result_seen = False
        other = threading.Thread(target=land_the_result)
        other.start()
        start.wait()
        client._wrap_cancel_callback(
            client._on_cancel_response, client._goal_handle, _accepted_cancel_future())
        other.join()
        assert client.state is ActionClientState.DONE
        start.reset()


def test_cancel_is_asked_once_and_the_next_goal_sends(ros_graph):
    server = ScriptedServer(ros_graph('server'), outcome=None)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert wait_for(lambda: client.poll().state is ActionClientState.RUNNING)

    client.cancel()
    for _ in range(10):
        client.cancel()
        time.sleep(0.02)
    assert wait_for(lambda: finished(client))
    assert server.cancels == 1
    assert client.poll().cancel_refused is False

    client.get_ready()
    assert client.send(json.dumps({'n': 2})) is True
    assert wait_for(lambda: client.poll().state is ActionClientState.RUNNING)


def test_cancel_right_after_send_still_cancels(ros_graph):
    """The server has not answered yet, so there is no goal handle to cancel.
    The cancel must be kept and sent once the goal is accepted."""
    server = ScriptedServer(ros_graph('server'), outcome=None, accept_delay_s=0.3)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send('{}')
    assert client.state is ActionClientState.SENT
    client.cancel()
    assert client.state is ActionClientState.SENT               # nothing to cancel yet

    assert wait_for(lambda: finished(client))
    assert client.poll().state is ActionClientState.CANCELLED
    assert server.cancels == 1


def test_cancel_right_after_a_second_send_cancels_the_second_goal(ros_graph):
    """After one finished goal the client still holds that goal's handle.
    A cancel during the next SENT must wait for the new handle, not fire on
    the old one."""
    server = ScriptedServer(ros_graph('server'), ticks_to_finish=2, outcome=True,
                            accept_delay_s=0.3)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()
    assert client.send(json.dumps({'n': 1}))
    assert wait_for(lambda: finished(client))
    assert client.poll().succeeded

    server.outcome = None
    client.get_ready()
    assert client.send(json.dumps({'n': 2}))
    client.cancel()

    assert wait_for(lambda: finished(client))
    assert client.poll().state is ActionClientState.CANCELLED
    assert server.goals == [{'n': 1}, {'n': 2}]
    assert server.cancels == 1


def test_timeout_cancels_from_the_client_side(ros_graph):
    server = ScriptedServer(ros_graph('server'), outcome=None)
    client = GentlerActionClient(ros_graph('client'), ACTION, timeout_s=0.5)
    assert client.server_alive()
    assert client.send('{}')

    assert wait_for(lambda: finished(client), timeout_s=5.0)
    report = client.poll()
    assert report.timed_out is True
    assert report.state is ActionClientState.CANCELLED
    assert report.elapsed_s >= 0.5
    assert server.cancels == 1


def test_timeout_follows_the_ros_clock(ros_graph):
    """Wall time passing does not expire a goal while the sim clock is held."""
    from rclpy.parameter import Parameter
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy.time_source import CLOCK_TOPIC
    from rosgraph_msgs.msg import Clock

    client_node = ros_graph(
        'client',
        parameter_overrides=[Parameter('use_sim_time', Parameter.Type.BOOL, True)],
    )
    clock_pub = ros_graph('clock').create_publisher(
        Clock, CLOCK_TOPIC, QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))

    def clock_reached(seconds):
        msg = Clock()
        msg.clock.sec = int(seconds)
        msg.clock.nanosec = int(round((seconds - int(seconds)) * 1e9))
        clock_pub.publish(msg)
        return client_node.get_clock().now().nanoseconds * 1e-9 >= seconds - 0.01

    server = ScriptedServer(ros_graph('server'), outcome=None)
    assert wait_for(lambda: clock_reached(100.0), timeout_s=2.0)
    client = GentlerActionClient(client_node, ACTION, timeout_s=10.0)
    assert client.server_alive()
    assert client.send('{}')
    time.sleep(0.4)
    report = client.poll()
    assert report.timed_out is False
    assert report.elapsed_s < 1.0

    assert wait_for(lambda: clock_reached(111.0), timeout_s=2.0)
    assert wait_for(
        lambda: client.poll().timed_out and client.poll().state is ActionClientState.CANCELLED,
        timeout_s=2.0,
    )
    assert client.poll().elapsed_s >= 10.0
    assert wait_for(lambda: server.cancels == 1, timeout_s=2.0)


def test_send_is_refused_unless_ready(ros_graph):
    ScriptedServer(ros_graph('server'), outcome=None)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.send('{}') is False                       # DISCONNECTED
    assert client.server_alive()
    assert client.send('{}') is True
    assert client.send('{}') is False                       # already running
    client.cancel()
    assert wait_for(lambda: finished(client))
    assert client.send('{}') is False                       # finished, not reset


def test_get_ready_allows_a_second_goal(ros_graph):
    server = ScriptedServer(ros_graph('server'), ticks_to_finish=2, outcome=True)
    client = GentlerActionClient(ros_graph('client'), ACTION)
    assert client.server_alive()

    assert client.send(json.dumps({'n': 1}))
    assert wait_for(lambda: finished(client))
    assert client.poll().succeeded

    client.get_ready()
    report = client.poll()
    assert report.state is ActionClientState.READY
    assert report.feedback == ''
    assert report.elapsed_s == 0.0

    assert client.send(json.dumps({'n': 2}))
    assert wait_for(lambda: finished(client))
    assert client.poll().succeeded
    assert server.goals == [{'n': 1}, {'n': 2}]


def test_one_import_gives_states_and_sets():
    """A user of the client needs no second import for the state enum or sets."""
    assert GentlerActionClient.States is ActionClientState
    assert GentlerActionClient.RUNNING_STATES == {
        ActionClientState.SENT, ActionClientState.ACCEPTED,
        ActionClientState.RUNNING, ActionClientState.CANCELLING}
    assert GentlerActionClient.FAILURE_STATES == {
        ActionClientState.DISCONNECTED, ActionClientState.ERROR,
        ActionClientState.REJECTED, ActionClientState.CANCELLED}
    assert not GentlerActionClient.RUNNING_STATES & GentlerActionClient.FAILURE_STATES
    assert ActionClientState.DONE not in GentlerActionClient.RUNNING_STATES | GentlerActionClient.FAILURE_STATES


@pytest.mark.parametrize('state, running, done', [
    (ActionClientState.READY, False, False),
    (ActionClientState.SENT, True, False),
    (ActionClientState.RUNNING, True, False),
    (ActionClientState.CANCELLING, True, False),
    (ActionClientState.DONE, False, True),
    (ActionClientState.ERROR, False, True),
    (ActionClientState.REJECTED, False, True),
    (ActionClientState.CANCELLED, False, True),
    (ActionClientState.DISCONNECTED, False, True),
])
def test_report_classifies_states(state, running, done):
    from smarc_action_base.gentler_action_client import ClientReport
    report = ClientReport(state, '', 0.0, False)
    assert report.running is running
    assert report.finished is done
    assert report.succeeded is (state is ActionClientState.DONE)


def test_behaviour_leaf_ticks_to_success(ros_graph):
    """The behaviour trees tick A_ActionClient. That tick goes through poll()."""
    from py_trees.common import Status
    from py_trees.trees import BehaviourTree
    from smarc_action_base.bt_action_client_action import A_ActionClient

    server = ScriptedServer(ros_graph('server'), ticks_to_finish=3, outcome=True)
    leaf = A_ActionClient(ros_graph('leaf'), ACTION)
    assert leaf.setup() is None
    assert leaf.state is ActionClientState.READY
    assert isinstance(leaf._ac, GentlerActionClient)
    leaf.set_goal(json.dumps({'n': 1}))
    tree = BehaviourTree(leaf)
    running_feedback = []

    def succeeded():
        tree.tick()
        if leaf.status == Status.RUNNING and str(leaf.feedback_message).startswith('tick '):
            running_feedback.append(leaf.feedback_message)
        return leaf.status == Status.SUCCESS

    assert wait_for(succeeded)
    assert running_feedback
    assert leaf.status == Status.SUCCESS
    assert leaf.feedback_message == 'Action finished. Ready for next run.'
    assert server.goals == [{'n': 1}]


def test_behaviour_leaf_ticks_to_failure(ros_graph):
    from py_trees.common import Status
    from py_trees.trees import BehaviourTree
    from smarc_action_base.bt_action_client_action import A_ActionClient

    ScriptedServer(ros_graph('server'), ticks_to_finish=2, outcome=False)
    leaf = A_ActionClient(ros_graph('leaf'), ACTION)
    assert leaf.setup() is None
    leaf.set_goal('{}')
    tree = BehaviourTree(leaf)

    def failed():
        tree.tick()
        return leaf.status == Status.FAILURE

    assert wait_for(failed)
    assert leaf.status == Status.FAILURE
    assert leaf.feedback_message == 'Action failed. Action Client state: ERROR'


@pytest.mark.parametrize('answer, verdict', [
    ((True, ''), (True, '')),
    ((False, 'blocked'), (False, 'blocked')),
    ((None, ''), (None, '')),
    (True, (True, '')),
    (False, (False, '')),
    (None, (None, '')),
])
def test_split_verdict_reads_tuples_and_bare_values(answer: object,
                                                    verdict: tuple[bool | None, str]) -> None:
    assert split_verdict(answer) == verdict


@pytest.mark.parametrize('answer', ['yes', [True, ''], ('no', ''), (False,), (False, 5), (1, '')])
def test_split_verdict_refuses_anything_else(answer: object) -> None:
    """Its truthiness would quietly accept, and a non-str reason would crash the reply."""
    with pytest.raises(TypeError):
        split_verdict(answer)
