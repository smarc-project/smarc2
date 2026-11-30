import pytest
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



def _accepted_goal_response():
    """A done send-goal future holding an accepted goal handle whose result never comes."""
    from types import SimpleNamespace
    from rclpy.task import Future
    response = Future()
    response.set_result(SimpleNamespace(accepted=True, get_result_async=Future))
    return response


def _feedback(text):
    from types import SimpleNamespace
    from smarc_msgs.action import BaseAction
    from std_msgs.msg import String
    return SimpleNamespace(feedback=BaseAction.Feedback(feedback=String(data=text)))


def test_a_goal_response_moves_sent_to_accepted(ros_graph):
    from smarc_action_base.gentler_action_client import GentlerActionClient
    client = GentlerActionClient(ros_graph('client'), 'wait')
    client.state = ActionClientState.SENT
    client._wrap_goal_response_callback(_accepted_goal_response())
    assert client.state is ActionClientState.ACCEPTED


def test_a_goal_response_after_feedback_keeps_running(ros_graph):
    from smarc_action_base.gentler_action_client import GentlerActionClient
    client = GentlerActionClient(ros_graph('client'), 'wait')
    client.state = ActionClientState.SENT
    client._wrap_feedback_callback(_feedback('tick 1'))
    assert client.state is ActionClientState.RUNNING
    client._wrap_goal_response_callback(_accepted_goal_response())
    assert client.state is ActionClientState.RUNNING
