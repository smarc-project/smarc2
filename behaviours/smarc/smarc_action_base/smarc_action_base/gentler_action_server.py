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
    # callback. Taking its truthiness would quietly accept the goal, and a
    # reason that is not a str would crash the reply that carries it.
    if isinstance(user_result, tuple):
        verdict, reason = user_result
        if (verdict is not None and not isinstance(verdict, bool)) or not isinstance(reason, str):
            raise TypeError(f"expected (bool, str), bool or None, got {user_result!r}")
        return verdict, reason
    if user_result is not None and not isinstance(user_result, bool):
        raise TypeError(f"expected (bool, str), bool or None, got {user_result!r}")
    return user_result, ''


class GentlerActionServer(SMARCActionServer):
    """Action server that wraps the BaseAction for gentler interactions.

    on_goal_received returns (accepted, reason): (True, '') accepts, (False,
    reason) refuses. loop_inner returns (status, reason): status None keeps
    looping, True succeeds, False fails. The reason is only sent on a refusal
    or failure, in the result's failure_reason, so the officer can tell
    WARA-PS why a task failed. A bare bool (or None from loop_inner) still
    works, and a refusal or failure without a reason is sent as
    MISSING_REASON.
    """
    # A failed callback means the server's own state can no longer be trusted.
    USER_FAILURE_REASON = 'A callback of this action server failed earlier. Fix it and restart the server.'
    SHUTDOWN_REASON = 'The action server is shutting down.'
    CANCELLED_REASON = 'Cancelled on request.'
    NOT_VALID_JSON_REASON = 'Goal data is not valid JSON:'
    NOT_A_JSON_OBJECT_REASON = 'Goal data must be a JSON object.'
    # Sent when a refusal or failure comes without a reason, so whoever reads
    # the task's fail-reason sees that the server's reason is missing.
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
        # Why an accepted goal is really refused, keyed by id() of its Goal message.
        # A ROS goal rejection carries no text, so a refusal with a reason is
        # accepted and execution_callback aborts it at once with this in the result.
        # Goal callbacks run on a reentrant group, so two requests can be between
        # accept and execute at once; rclpy hands execution_callback the same Goal
        # object as goal_callback (goal_handle.request), which keys each reason to
        # its own goal. If rclpy fails to build the goal handle after an accept, the
        # entry stays behind, and a later Goal that reuses that id would be refused.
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
            accepted, reason = split_verdict(self._on_goal_received(goal))
        except Exception as e:
            self._node.get_logger().error(f"Exception occurred in user-supplied goal callback while processing goal request:\n {e}")
            self._user_failure = True
            return self._refuse_with_reason(goal_request, f"on_goal_received raised: {e}")

        if accepted:
            return GoalResponse.ACCEPT
        # Every refusal travels with a reason, even a missing one, so that it
        # shows on the wire; a plain ROS rejection would carry no text at all.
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
            # A callback crashed. Abort, since cancel is only valid after a cancel
            # request, and refuse every goal after this one.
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
                loop_status, reason = split_verdict(self._loop_inner())
            except Exception as e:
                self._node.get_logger().error(f"Exception occurred in user-supplied loop inner callback:\n {e}")
                return abort_goal_forever(f"loop_inner raised: {e}")
            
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
