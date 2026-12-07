"""Send a goal to a smarc_msgs/action/BaseAction server and check on it from your own loop.

    client = GentlerActionClient(node, 'move_to', timeout_s=120.0)
    if client.server_alive() and client.send(json.dumps({'waypoint': {'latitude': 58.840, 'longitude': 17.651}, 'speed': 'fast'})):
        report = client.poll()
        while report.running:
            print(report.feedback)
            ...                       # spin, sleep, whatever your loop does
            report = client.poll()
        if not report.succeeded:
            print(report.failure_reason)
    client.get_ready()                # forget this goal, so send() works again

poll() returns a ClientReport. With timeout_s set, poll() cancels the goal once it
has run that long.
"""

from dataclasses import dataclass

from action_msgs.msg import GoalStatus
from action_msgs.srv import CancelGoal
from rclpy.node import Node
from rclpy.time import Time
from smarc_msgs.action import BaseAction

from smarc_action_base.smarc_action_base import ActionClientState, ActionType, SMARCActionClient


@dataclass(frozen=True)
class ClientReport:
    """What poll() returns."""
    state: ActionClientState
    feedback: str
    elapsed_s: float
    timed_out: bool
    # True when the server refused the last cancel(). The goal is still running.
    cancel_refused: bool = False
    # The server's reason once the goal has failed, been refused or cancelled.
    # None while the goal runs, or when the server sent no reason (a busy server
    # rejects a goal without one).
    failure_reason: str | None = None

    @property
    def running(self) -> bool:
        return self.state in SMARCActionClient.RUNNING_STATES

    @property
    def finished(self) -> bool:
        """Nothing more will happen to this goal, for better or worse."""
        return self.state is ActionClientState.DONE or self.state in SMARCActionClient.FAILURE_STATES

    @property
    def succeeded(self) -> bool:
        return self.state is ActionClientState.DONE


class GentlerActionClient(SMARCActionClient):
    def __init__(self, node: Node, action_name: str, timeout_s: float | None = None):
        super().__init__(node, action_name, ActionType(BaseAction))
        self._timeout_s = timeout_s
        self.feedback_message = ''
        self._sent_at: Time | None = None
        self._timed_out = False
        self._cancel_pending = False
        self._cancel_refused = False
        self._cancel_open = False
        self._result_seen = False
        self._failure_reason: str | None = None

    def server_alive(self, timeout_s: float = 1.0) -> bool:
        """Wait up to timeout_s for the server. True and READY if it is there, False and DISCONNECTED if not.

        The wait is wall time, so it ends while the sim clock is paused.
        """
        # rclpy's wait_for_server counts this timeout with Python's time.sleep.
        return self._setup(num_iters=1, timeout=timeout_s)

    def get_ready(self) -> None:
        """Forget the last goal so a new one can be sent."""
        self.feedback_message = ''
        self._sent_at = None
        self._timed_out = False
        self._cancel_pending = False
        self._cancel_refused = False
        self._cancel_open = False
        self._result_seen = False
        self._failure_reason = None
        self.state = ActionClientState.READY

    def send(self, goal_json: str) -> bool:
        """Send a goal. False when the client is not READY."""
        if self.state is not ActionClientState.READY:
            self._logerr(f'Not sending a goal while {self.state}.')
            return False
        goal = self.action_type.Goal
        goal.goal.data = goal_json
        self.feedback_message = ''
        self._timed_out = False
        self._cancel_pending = False
        self._cancel_refused = False
        self._cancel_open = False
        self._result_seen = False
        self._failure_reason = None
        self._goal_handle = None        # the previous goal's handle must not be cancelled by mistake
        self._sent_at = self._node.get_clock().now()
        self.send_goal(goal)
        return True

    def cancel(self) -> None:
        """Ask the server to stop the goal.

        Calling it again before the server answers does nothing. If the server
        refuses, the goal keeps running and the next poll() has cancel_refused
        set. If it agrees, the state is CANCELLING until the result arrives.
        A cancel() before the server has accepted the goal is sent once it does.
        """
        if self._cancel_open:
            return
        if self.state not in self.RUNNING_STATES or self.state is ActionClientState.CANCELLING:
            return
        self._cancel_refused = False
        if self._goal_handle is None:
            self._cancel_pending = True
            return
        self._cancel_open = True
        self.cancel_goal(self._on_cancel_response)

    def _on_cancel_response(self, response) -> None:
        """The server's answer to cancel().

        An answer that arrives after send() or get_ready() is for an older goal
        and is ignored. The base client marks an accepted cancel CANCELLED before
        the result arrives; that is put back to CANCELLING until result_callback.
        A result that has already landed is not put back to CANCELLING.
        """
        if not self._cancel_open:
            return
        if response is not None and len(response.goals_canceling) > 0:
            # The result can land on another thread between this check and the
            # write, so both happen under the lock.
            with self._state_lock:
                if not self._result_seen:
                    self.state = ActionClientState.CANCELLING
            return
        # Jazzy answers a user REJECT with ERROR_NONE and an empty list.
        # ERROR_GOAL_TERMINATED means the goal had already ended.
        refused = (
            CancelGoal.Response.ERROR_NONE,
            CancelGoal.Response.ERROR_REJECTED,
        )
        if response is None or response.return_code not in refused:
            return
        self._cancel_open = False
        self._cancel_refused = True
        with self._state_lock:
            if self.state is ActionClientState.CANCELLING:
                self.state = ActionClientState.RUNNING

    def poll(self) -> ClientReport:
        """Current state and feedback. Cancels the goal if the timeout has passed."""
        elapsed = 0.0 if self._sent_at is None else self._elapsed_s()
        if (self._timeout_s is not None and elapsed > self._timeout_s
                and self.state in self.RUNNING_STATES and not self._timed_out):
            self._logerr(f'No result after {elapsed:.1f} s, cancelling.')
            self._timed_out = True
            self.cancel()
        return ClientReport(
            self.state,
            self.feedback_message,
            elapsed,
            self._timed_out,
            self._cancel_refused,
            self._failure_reason)

    def _elapsed_s(self) -> float:
        return (self._node.get_clock().now() - self._sent_at).nanoseconds * 1e-9

    # SMARCActionClient callbacks. Users of this class do not see these.

    def feedback_callback(self, feedback_msg):
        self.feedback_message = feedback_msg.feedback.data

    def goal_response_callback(self, goal_handle):
        if self._cancel_pending:
            self._cancel_pending = False
            self.cancel()

    def result_callback(self, result, status) -> ActionClientState:
        self._result_seen = True
        if result.success:
            return ActionClientState.DONE
        # An empty reason is a server that gave none, so the caller writes its own.
        self._failure_reason = result.failure_reason or None
        if status == GoalStatus.STATUS_CANCELED:
            return ActionClientState.CANCELLED
        return ActionClientState.ERROR
