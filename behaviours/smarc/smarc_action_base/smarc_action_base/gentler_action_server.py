import rclpy
import json

from collections.abc import Callable

from rclpy.action import CancelResponse, GoalResponse
from rclpy.action.server import ServerGoalHandle
from rclpy.node import Node

from smarc_action_base.smarc_action_base import (
    ActionResult,
    ActionType,
    SMARCActionServer,
)
from smarc_msgs.action import BaseAction
from smarc_msgs.msg import Topics as SmarcTopics


def split_verdict(user_result: tuple[bool | None, str] | bool | None) -> tuple[bool | None, str]:
    """(verdict, reason) from a callback that may still return a bare bool or None."""
    # Anything else (a list, a string, a tuple holding them) is a bug in the
    # callback. Taking its truthiness would quietly accept it, and a
    # reason that is not a str would crash the reply that carries it.
    if isinstance(user_result, tuple):
        if len(user_result) != 2:
            raise TypeError(f"expected (bool, str), bool or None, got {user_result!r}")
        verdict, reason = user_result
        if (verdict is not None and not isinstance(verdict, bool)) or not isinstance(reason, str):
            raise TypeError(f"expected (bool, str), bool or None, got {user_result!r}")
        return verdict, reason
    if user_result is not None and not isinstance(user_result, bool):
        raise TypeError(f"expected (bool, str), bool or None, got {user_result!r}")
    return user_result, ''


def _wrong_return_reason(callback: str, error: TypeError) -> str:
    """Failure reason for a callback whose return value split_verdict rejected."""
    return f'{callback} returned the wrong type: {error}'


class GentlerActionServer(SMARCActionServer):
    r"""A smarc_msgs/action/BaseAction server that runs your functions. The goal is a JSON string.

    On a node in namespace /evolo:

        server = GentlerActionServer(node, 'move_to',
                                     on_goal_received, on_cancel_received,
                                     prepare_loop, loop_inner, give_feedback,
                                     loop_frequency=5.0)

    is sent a goal with:

        ros2 action send_goal /evolo/move_to smarc_msgs/action/BaseAction \
          "{goal: {data: '{\"waypoint\": {\"latitude\": 58.840, \"longitude\": 17.651}, \"speed\": \"fast\"}'}}" --feedback

    and calls your functions like this:

    on_goal_received(goal) gets the goal as a dict,

        {'waypoint': {'latitude': 58.840, 'longitude': 17.651}, 'speed': 'fast'}

    and returns (True, '') to accept it or (False, 'why not') to refuse it.

    prepare_loop() runs once after you accept.

    loop_inner() then runs loop_frequency times a second. It returns (None, '') to keep
    going, (True, '') when the goal has succeeded, or (False, 'why') when it has failed.

    give_feedback() runs after each loop_inner() that keeps going, and returns the
    feedback string the client sees.

    on_cancel_received() runs when the client asks to cancel. Return True to stop the
    loop, False to keep going.

    The client gets the reason from a refusal or a failure in the result's failure_reason.
    If one of your functions raises, every later goal is refused until the node restarts.
    """
    # A failed callback means the server's own state can no longer be trusted.
    USER_FAILURE_REASON = 'A callback of this action server failed earlier. Fix it and restart the server.'
    SHUTDOWN_REASON = 'The action server is shutting down.'
    CANCELLED_REASON = 'Cancelled on request.'
    NOT_VALID_JSON_REASON = 'Goal data is not valid JSON:'
    NOT_A_JSON_OBJECT_REASON = 'Goal data must be a JSON object.'
    # Sent as failure_reason when your function refuses or fails with an empty reason.
    MISSING_REASON = 'missing reason'

    def __init__(self,
                 node: Node,
                 action_name : str,
                 on_goal_received : Callable[[dict], tuple[bool, str] | bool],
                 on_cancel_received : Callable[[], bool],
                 prepare_loop : Callable[[], None],
                 loop_inner: Callable[[], tuple[bool | None, str] | bool | None],
                 give_feedback: Callable[[], str],
                 loop_frequency: float = 5.0):
        
        super().__init__(
            node,
            action_name,
            ActionType(BaseAction),
            SmarcTopics.WARA_PS_ACTION_SERVER_HB_TOPIC)
        
        self._on_goal_received: Callable[[dict], tuple[bool, str] | bool] = on_goal_received
        self._on_cancel_received: Callable[[], bool] = on_cancel_received
        self._prepare_loop: Callable[[], None] = prepare_loop
        self._loop_inner: Callable[[], tuple[bool | None, str] | bool | None] = loop_inner
        self._give_feedback: Callable[[], str] = give_feedback
        self._loop_frequency: float = loop_frequency

        self._user_failure = False # will be set to true if a user-given callback fails
        # A ROS goal rejection carries no text. To send a reason, goal_callback
        # accepts the goal, stores the reason here, and execution_callback aborts
        # it at once with that reason in the result. Keyed by id() of the Goal
        # message: rclpy passes the same object to both callbacks, and two goals
        # can be between them at once. If rclpy fails to create the goal handle
        # after the accept, the entry is never removed, and a later goal whose
        # message gets the same id() would be refused with it.
        self._refusal_reasons : dict[int, str] = {}


    def goal_callback(self, goal_request: BaseAction.Goal) -> GoalResponse:
        if self._user_failure:
            self._node.get_logger().error("User-supplied callback previously failed, refusing the new goal with that as the reason. Fix your stuff first and restart!")
            return self._refuse_with_reason(goal_request, self.USER_FAILURE_REASON)
        
        # A malformed goal is the sender's fault, not the user callback's,
        # so it must not set _user_failure and lock out every later goal.
        try:
            goal = json.loads(goal_request.goal.data)
        except json.JSONDecodeError as e:
            reason = f"{self.NOT_VALID_JSON_REASON} {e}"
            self._node.get_logger().warning(f"Refusing goal: {reason}")
            return self._refuse_with_reason(goal_request, reason)
        if not isinstance(goal, dict):
            self._node.get_logger().warning(f"Refusing goal: {self.NOT_A_JSON_OBJECT_REASON} Got: {goal_request.goal.data}")
            return self._refuse_with_reason(goal_request, self.NOT_A_JSON_OBJECT_REASON)

        try:
            user_result = self._on_goal_received(goal)
        except Exception as e:
            self._node.get_logger().error(f"Exception occurred in user-supplied goal callback while processing goal request:\n {e}")
            self._user_failure = True
            return self._refuse_with_reason(goal_request, f"on_goal_received raised: {e}")
        try:
            accepted, reason = split_verdict(user_result)
        except TypeError as error:
            self._node.get_logger().error(f"on_goal_received returned the wrong type:\n {error}")
            self._user_failure = True
            return self._refuse_with_reason(goal_request, _wrong_return_reason('on_goal_received', error))

        if accepted:
            return GoalResponse.ACCEPT
        # Refused with MISSING_REASON rather than a plain ROS rejection, which
        # would reach the client with no text at all.
        return self._refuse_with_reason(goal_request, reason or self.MISSING_REASON)


    def _refuse_with_reason(self, goal_request: BaseAction.Goal, reason: str) -> GoalResponse:
        self._refusal_reasons[id(goal_request)] = reason
        return GoalResponse.ACCEPT


    def cancel_callback(self, goal_handle: ServerGoalHandle) -> CancelResponse:
        try:
            user_result = self._on_cancel_received()
        except Exception as e:
            self._node.get_logger().error(f"Exception occurred in user-supplied cancel callback while processing cancel request for goal:\n {e}")
            self._user_failure = True
            return CancelResponse.REJECT
        return  CancelResponse.ACCEPT if user_result else CancelResponse.REJECT
        
        

    def execution_callback(self, goal_handle: ServerGoalHandle) -> ActionResult:
        result_msg = BaseAction.Result()
        feedback_msg = BaseAction.Feedback()

        def abort_goal(failure_reason: str) -> ActionResult:
            result_msg.success = False
            result_msg.failure_reason = failure_reason
            goal_handle.abort()
            return result_msg

        def abort_goal_forever(failure_reason: str) -> ActionResult:
            # One of the user's functions raised. Abort (canceled() is only allowed
            # after a cancel request) and refuse every goal after this one.
            self._user_failure = True
            return abort_goal(failure_reason)

        def end_stopped_goal() -> ActionResult:
            # The loop also ends when ROS shuts down, and then nobody asked to cancel.
            if not goal_handle.is_cancel_requested:
                return abort_goal(self.SHUTDOWN_REASON)
            result_msg.success = False
            result_msg.failure_reason = self.CANCELLED_REASON
            goal_handle.canceled()
            return result_msg

        refusal_reason = self._refusal_reasons.pop(id(goal_handle.request), None)
        if refusal_reason is not None:
            return abort_goal(refusal_reason)

        try:
            self._prepare_loop()
        except Exception as e:
            self._node.get_logger().error(f"Exception occurred in user-supplied prepare_loop callback while preparing for goal execution:\n {e}")
            return abort_goal_forever(f"prepare_loop raised: {e}")

        try:
            rate = self._node.create_rate(self._loop_frequency)
        except:
            self._node.get_logger().error(f"Exception occurred while creating rate, user-supplied loop_frequency: {self._loop_frequency}")
            return abort_goal_forever(f"Could not loop at {self._loop_frequency} Hz.")

        while rclpy.ok() and not goal_handle.is_cancel_requested:
            try:
                user_result = self._loop_inner()
            except Exception as e:
                self._node.get_logger().error(f"Exception occurred in user-supplied loop inner callback:\n {e}")
                return abort_goal_forever(f"loop_inner raised: {e}")
            try:
                loop_status, reason = split_verdict(user_result)
            except TypeError as error:
                self._node.get_logger().error(f"loop_inner returned the wrong type:\n {error}")
                return abort_goal_forever(_wrong_return_reason('loop_inner', error))
            
            if loop_status is None:
                # loop continues, not successful or failed yet
                try:
                    feedback_msg.feedback.data = self._give_feedback()
                    goal_handle.publish_feedback(feedback_msg)
                except Exception as e:
                    self._node.get_logger().error(f"Exception occurred in user-supplied give_feedback callback:\n {e}")
                    return abort_goal_forever(f"give_feedback raised: {e}")
            elif loop_status:
                rate.destroy()
                result_msg.success = True
                goal_handle.succeed()
                return result_msg
            else:
                rate.destroy()
                return abort_goal(reason or self.MISSING_REASON)
            
            rate.sleep()
        
        return end_stopped_goal()
