from types import SimpleNamespace

import pytest
from action_msgs.msg import GoalStatus
from rclpy.task import Future
from smarc_msgs.action import BaseAction
from std_msgs.msg import String

from smarc_action_base.gentler_action_client import GentlerActionClient
from smarc_action_base.smarc_action_base import _validate_state, ActionClientState, combine_ns_and_action


def test_invalid_state():
    with pytest.raises(ValueError):
        _validate_state(1)


def test_valid_state():
    assert ActionClientState.ERROR == _validate_state(ActionClientState.ERROR)


@pytest.mark.parametrize("input, expected", [(("/","t"), "/t"), (("/Quad", "test"),"/Quad/test") ])
def test_namespace(input ,expected):
    output = combine_ns_and_action(input[0], input[1])
    assert(output == expected)


def _accepted_goal_response() -> Future:
    """A done send-goal future holding an accepted goal handle whose result never comes."""
    response = Future()
    response.set_result(SimpleNamespace(accepted=True, get_result_async=Future))
    return response


def _feedback(text: str) -> SimpleNamespace:
    return SimpleNamespace(feedback=BaseAction.Feedback(feedback=String(data=text)))


def test_a_goal_response_moves_sent_to_accepted(ros_graph):
    client = GentlerActionClient(ros_graph('client'), 'wait')
    client.state = ActionClientState.SENT
    client._wrap_goal_response_callback(_accepted_goal_response())
    assert client.state is ActionClientState.ACCEPTED


def test_a_goal_response_after_feedback_keeps_running(ros_graph):
    client = GentlerActionClient(ros_graph('client'), 'wait')
    client.state = ActionClientState.SENT
    client._wrap_feedback_callback(_feedback('tick 1'))
    assert client.state is ActionClientState.RUNNING
    client._wrap_goal_response_callback(_accepted_goal_response())
    assert client.state is ActionClientState.RUNNING


@pytest.mark.parametrize('ended', [
    ActionClientState.DONE,
    ActionClientState.ERROR,
    ActionClientState.CANCELLED,
])
def test_feedback_after_the_result_leaves_the_goal_ended(ros_graph, ended):
    client = GentlerActionClient(ros_graph('client'), 'wait')
    client.result_callback = lambda result, status: ended
    client.state = ActionClientState.ACCEPTED
    client._wrap_feedback_callback(_feedback('tick 1'))
    done = Future()
    done.set_result(SimpleNamespace(result=BaseAction.Result(), status=GoalStatus.STATUS_SUCCEEDED))
    client._wrap_result_callback(done)
    client._wrap_feedback_callback(_feedback('tick 2'))
    assert client.state is ended
    assert client.feedback_message == 'tick 1'


def test_a_result_callback_returning_a_running_state_is_refused(ros_graph):
    client = GentlerActionClient(ros_graph('client'), 'wait')
    client.result_callback = lambda result, status: ActionClientState.RUNNING
    client.state = ActionClientState.ACCEPTED
    done = Future()
    done.set_result(SimpleNamespace(result=BaseAction.Result(), status=GoalStatus.STATUS_SUCCEEDED))
    with pytest.raises(ValueError):
        client._wrap_result_callback(done)
    assert client.state is ActionClientState.ACCEPTED
