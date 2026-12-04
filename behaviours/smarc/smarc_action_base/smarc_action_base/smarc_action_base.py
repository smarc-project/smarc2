import abc
import traceback
from functools import partial
import enum
import threading
from typing import Any, Callable

from action_msgs.msg import GoalStatus
from action_msgs.srv import CancelGoal

# ROS Imports
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.action.client import ClientGoalHandle
from rclpy.action.server import ServerGoalHandle
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node
from rclpy.task import Future
from rclpy.type_support import check_for_type_support
from rosidl_parser.definition import Action
from std_msgs.msg import String

from smarc_action_base.smarc_ros_types import ActionFeedback, ActionGoal, ActionResult


class ActionClientState(enum.Enum):
    DISCONNECTED = "DISCONNECTED"
    READY = "READY"
    SENT = "SENT"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    RUNNING = "RUNNING"
    DONE = "DONE"
    CANCELLED = "CANCELLED"
    CANCELLING = "CANCELLING"
    ERROR = "ERROR"

    def __str__(self):
        return self.name


def _validate_state(input_state: Any) -> ActionClientState:
    """Validates if provided state is correct

    Args:
        input_state: value to change the state too

    Returns:
        Validated ActionClientState

    Raises:
        ValueError: error message to help debug
    """
    if isinstance(input_state, (ActionClientState,)):
        return input_state
    else:
        err_str = f"Expected type {type(ActionClientState).__name__}, but received {type(input_state).__name__}"
        raise ValueError(err_str)


def combine_ns_and_action(namespace: str, action_name: str):
    """Constructs heartbeat message with proper namespace.

        Some documentation that maybe useful: <https://design.ros2.org/articles/actions.html>
    Returns:
        heartbeat message prepended with namespace
    """
    if namespace == "/":
        namespace = ""
    msg_str = f"{namespace}/{action_name}"
    return msg_str


class ActionType:
    """Wrapper around ROS Action Type to provide easy dot completion.

    Attributes:
        Result: empty result message
        Feedback: empty feedback message
        Goal: empty goal message
    """

    def __init__(self, action_type):
        self._action_type = action_type
        self.validate_type()

    def validate_type(self):
        """Evaluates whether provided action type is a valid ROS action type.

        Raises:
            AttributeError: Provides additional context to user to help debug ROS error.
        """
        try:
            check_for_type_support(self._action_type)
        except AttributeError as err:
            err_str = "Provided action_type is not a valid ROS action type.\n"
            err_str += "Action types generally should be of type `from some_interface.action import MyAction"
            raise AttributeError(err_str) from err

    @property
    def ros_type(self):
        """Underlying ROS type.

        Returns:
            action: ROS action type
        """
        return self._action_type

    @property
    def Result(self) -> ActionResult:
        """Empty results message."""
        return self._action_type.Result()

    @property
    def Feedback(self) -> ActionFeedback:
        """Empty feedback message."""
        return self._action_type.Feedback()

    @property
    def Goal(self) -> ActionGoal:
        """Empty goal message."""
        return self._action_type.Goal()


class SMARCActionServer(abc.ABC):
    """Action Server base class

    Attributes:
        action_type: Action type for retrieving empty Goal, Feedback, and Result messages
    """

    def __init__(
        self,
        node: Node,
        action_name: str,
        action_type: ActionType,
        heartbeat_topic: str,
        heartbeat_period: float = 1,
        **kwargs,
    ):
        """Action Server base class initialization function

        Args:
            node: ros2 node
            action_name: name of action client/server in ros
            action_type: ros2 message action type
            heartbeat_topic: Wara-PS heartbeat topic (can be found in smarc_msgs Topics.msg file)
            heartbeat_period: period in seconds of heartbeat timer
        """
        self._node: Node = node
        self.action_type = action_type
        self._action_name: str = action_name
        self._parsed_action_name: str | None = None
        self._server = ActionServer(
            self._node,
            self.action_type.ros_type,
            action_name,
            self.execution_callback,
            callback_group=ReentrantCallbackGroup(),
            **kwargs,
        )
        self._heartbeat_topic = heartbeat_topic
        self._server.register_goal_callback(self._wrap_goal_callback)
        self._server.register_cancel_callback(self._wrap_cancel_callback)
        self._server.register_handle_accepted_callback(self._handle_accepted_callback)
        self._hb_timer = self._node.create_timer(heartbeat_period, self._heartbeat_cb)
        self._hb_pub = self._node.create_publisher(String, heartbeat_topic, 5)
        self._hb_msg = String()
        self._hb_msg.data = self.parsed_action_name

        # Multiple goal handling
        self._goal_lock = threading.Lock()
        self._base_goal_handle: None | ServerGoalHandle = None

    def _heartbeat_cb(self):
        """Sends out topic to Wara-PS on specified heartbeat timer cadence."""
        self._hb_pub.publish(self._hb_msg)

    @property
    def parsed_action_name(self):
        """Action name with namespace included."""
        if self._parsed_action_name is None:
            self._parsed_action_name = self._construct_hb_msg()
        return self._parsed_action_name

    @property
    def is_valid_goal(self) -> bool:
        """Returns valid goal status. If goal is None, returns False."""

        self._node.get_logger().debug(f"[action-base] Checking goal validity (trying lock)")
        # blocking threads from writing as goal is checked
        with self._goal_lock:
            return self._no_lock_is_valid_goal

    @property
    def _no_lock_is_valid_goal(self) -> bool:
        """Returns valid goal status. If goal is None, returns False.

        No lock exists otherwise you are recursively calling a lock creating a *deadlock*

        **If you don't know how locks work or why we need them DON'T use this property**

        """
        if self._base_goal_handle is None:
            return False
        # TODO: (Tim) Validate this OR versus AND
        if (
            not self._base_goal_handle.is_active
            or self._base_goal_handle.is_cancel_requested
        ):
            return False
        return True

    def _construct_hb_msg(self) -> str:
        """Constructs heartbeat message with proper namespace.

            Some documentation that maybe useful: <https://design.ros2.org/articles/actions.html>
        Returns:
            heartbeat message prepended with namespace
        """
        namespace = self._node.get_namespace()
        msg_str = combine_ns_and_action(namespace, self._action_name)
        self._node.get_logger().info(
            f"[action-base] Parsed out action server name for Wara-PS: {msg_str}"
        )
        return msg_str

    def _handle_accepted_callback(self, goal_handle: ServerGoalHandle):
        """Handles multithreaded goal acceptance.

        Acquires lock and adds goal into accepted list. It will abort any old goals it is running if a new one comes in.

        Best reference for this: https://github.com/ros2/examples/blob/master/rclpy/actions/minimal_action_server/examples_rclpy_minimal_action_server/server_single_goal.py
        """

        self._node.get_logger().debug(f"[action-base] Accepted goal validity (trying lock)")
        with self._goal_lock:
            self._node.get_logger().debug(f"[action-base] Accepted goal validity (has lock)")
            # This server only allows one goal at a time
            self._base_goal_handle = goal_handle
            if not self._no_lock_is_valid_goal:
                self._node.get_logger().info("[action-base] Aborting previous goal")

                # TODO: (Tim) If there are issues with goals not canceling correctly you may need to 
                # call some form of cancel of callback here on the user end to cancel this goal
                # TLDR from previous warning:
                # How does this need to cancel the current goal if a new goal comes in. It might not
                # Overwriting this goal handle immediately will do what to the old execution callback?

                # Abort the existing goal
                self._base_goal_handle.abort()
            self._base_goal_handle = goal_handle
        self._base_goal_handle.execute()
        return

    def _wrap_cancel_callback(self, goal_handle:ServerGoalHandle) -> CancelResponse:
        """Wraps user callback in try and except to prevent failed cancellation requests due to exceptions."""
        try:
            usr_return = self.cancel_callback(goal_handle)
            return usr_return
        except Exception as err:
            logger = self._node.get_logger()
            trace = traceback.format_exc()
            err_str = f"[action-base] User provided callback failed with exception. See exception below:\n{err}\n"
            logger.error(err_str + trace)
            return CancelResponse.REJECT

    def _wrap_goal_callback(self, goal_request) -> GoalResponse:
        """Wraps user callback in try and except to prevent failed goal requests not responding due to exceptions."""
        if self.is_valid_goal:
            self._node.get_logger().debug(f"[action-base] Rejecting goal request as current goal is running")
            return GoalResponse.REJECT

        try:
            return self.goal_callback(goal_request)
        except Exception as err:
            logger = self._node.get_logger()
            trace = traceback.format_exc()
            err_str = f"[action-base] User provided callback failed with exception. See exception below:\n{err}\n"
            logger.error(err_str + str(trace))
            return GoalResponse.REJECT

    @abc.abstractmethod
    def goal_callback(self, goal_request) -> GoalResponse:
        """
        Implement goal acceptance or rejection logic in this callback method.

        Return:
            goal_response: GoalResponse.ACCEPT or GoalResponse.REJECT
        """
        pass

    @abc.abstractmethod
    def execution_callback(self, goal_handle: ServerGoalHandle) -> ActionResult:
        """
        Primary execution callback.

        Here your action server will do most of the heavy lifting of computing whatever it needs to.

        WARN: Ensure every iteration in the execution callback and feedback loop you check if the is_valid_goal()
            ROS does not natively cancel these execution callbacks

        Returns:
            result: A populated `self.action_type.Result` or more generically a ROS ActionType.Result()
        """
        pass

    @abc.abstractmethod
    def cancel_callback(self, goal_handle) -> CancelResponse:
        """
        Implement goal cancel logic in this method.

        Return:
            cancel_response: CancelResponse.ACCEPT or CancelResponse.REJECT
        """
        pass


class SMARCActionClient(abc.ABC):
    """Action client base class.


    Attributes:
        action_type: Action type for retrieving empty Goal, Feedback, and Result messages
        _goal_handle: internal handle to goal to help register callbacks as user needs them
        States: the ActionClientState enum, so a user of a subclass needs one import
        RUNNING_STATES: a goal is in flight
        FAILURE_STATES: no goal will finish from here; callers treat these as failure
    """

    States = ActionClientState

    RUNNING_STATES = frozenset({
        ActionClientState.SENT,
        ActionClientState.ACCEPTED,
        ActionClientState.RUNNING,
        ActionClientState.CANCELLING,
    })

    FAILURE_STATES = frozenset({
        ActionClientState.DISCONNECTED,
        ActionClientState.ERROR,
        ActionClientState.REJECTED,
        ActionClientState.CANCELLED,
    })

    def __init__(self, node: Node, action_name: str, action_type: ActionType, num_iters: int = 10, **kwargs):
        self._node: Node = node
        self.action_type = action_type
        self._client: ActionClient = ActionClient(
            self._node,
            self.action_type.ros_type,
            action_name,
            **kwargs,
        )
        self._action_name = action_name
        self._goal_handle: ClientGoalHandle | None = None
        self._state: ActionClientState = ActionClientState.DISCONNECTED
        # The goal response runs as an executor task with no callback group, so under a
        # MultiThreadedExecutor it can run beside the feedback, the result, the cancel
        # response or a cancel_goal() call. Each of them sets the state under this lock.
        self._state_lock = threading.Lock()
        # self._setup(num_iters=num_iters)

    @property
    def state(self):
        return self._state
    
    def _loginfo(self, msg: str):
        self._node.get_logger().info(f"[action-base:{self._action_name}] {msg}")

    def _logerr(self, msg: str):
        self._node.get_logger().error(f"[action-base:{self._action_name}] {msg}")

    @state.setter
    def state(self, val):
        try:
            # saving previous state for logger output
            prev_state = self._state
            self._state = _validate_state(val)
            
            # if the action_name is not an absolute path, prepend the namespace
            if not self._action_name.startswith("/"):
                name = combine_ns_and_action(self._node.get_namespace(), self._action_name)
            else:
                name = self._action_name
            if prev_state != self._state:
                self._loginfo(
                    f"Client State ({name}) transitioned from {prev_state} to {self._state}"
                )
        except ValueError as err:
            self._state = ActionClientState.ERROR
            err_str = traceback.format_exc()
            self._logerr(err_str)

    def _setup(self, num_iters: int = 3, timeout: float = 1.0) -> bool:
        server_status = False
        iters = 0
        preserve_state = self._state in self.RUNNING_STATES
        while not server_status and iters < num_iters:
            iters += 1
            self._loginfo("Waiting for server to start.")
            server_status = self._client.wait_for_server(timeout_sec=timeout)
        
        if server_status:
            self._loginfo("Server found.")
            if not preserve_state:
                self.state = ActionClientState.READY
        else:
            self._logerr(f"Server not found. Cannot send goals to {self._action_name}.")
            if not preserve_state:
                self.state = ActionClientState.DISCONNECTED
        
        return server_status

    def get_goal_success(self) -> ActionClientState:
        """Success response for proper client state updating."""
        return ActionClientState.DONE

    def get_goal_error(self) -> ActionClientState:
        """Error response for proper client state updating."""
        return ActionClientState.ERROR

    def _wrap_feedback_callback(self, feedback):
        """Simplifies feedback callback by extracting values from future."""
        # Feedback can arrive after the result. A goal that has ended stays ended.
        with self._state_lock:
            if self.state not in self.RUNNING_STATES:
                return
            self.state = ActionClientState.RUNNING
        feedback: ActionFeedback = feedback.feedback
        self.feedback_callback(feedback)

    def _wrap_result_callback(self, future: Future):
        """Simplifies result response callback extracting values from future."""
        raw_result: ActionResult = future.result()
        if raw_result is None:
            # NOTE: these values should not be none to my understanding as they are guaranteed to by complete
            # otherwise the callback would not be called
            self._logerr(f"Result or status is none and should not be ({raw_result})")
            with self._state_lock:
                self.state = ActionClientState.ERROR
            return
        result: ActionResult = raw_result.result
        status: GoalStatus = raw_result.status
        response = self.result_callback(result, status)
        allowed = (ActionClientState.DONE, ActionClientState.ERROR, ActionClientState.CANCELLED)
        if response in allowed:
            with self._state_lock:
                self.state = response
        else:
            err_str = "Provided return value from result callback must be one of "
            err_str += f"{', '.join(str(state) for state in allowed)}.\n"
            err_str += f"Provided value is {response}"
            raise ValueError(err_str)

    def _wrap_goal_response_callback(self, future: Future):
        """Simplifies goal response callback extracting values from future.

        Does preemptive checking on goal success to setup future callbacks.
        """
        self._goal_handle = future.result()
        if self._goal_handle is None:
            with self._state_lock:
                self.state = ActionClientState.ERROR
            return
        self._loginfo(f"Recieved Goal Response Callback in Client Accepted:{self._goal_handle.accepted}")
        if self._goal_handle.accepted:
            # Feedback can arrive before this response and set RUNNING, and a
            # cancel can start as soon as the handle is set above. ACCEPTED is
            # only news while the goal is still SENT; a later state stays.
            with self._state_lock:
                if self.state is ActionClientState.SENT:
                    self.state = ActionClientState.ACCEPTED
            self._get_result()
        else:
            with self._state_lock:
                self.state = ActionClientState.REJECTED
        # calling inheritors function
        self.goal_response_callback(self._goal_handle)

    @abc.abstractmethod
    def feedback_callback(self, feedback_msg: ActionFeedback):
        """Called for feedback while the goal is in flight.

        Feedback that arrives after the result is dropped.
        """
        pass

    @abc.abstractmethod
    def goal_response_callback(self, goal_handle: ClientGoalHandle):
        """Implement handing of two goal scenarios.

        GoalResponse.ACCEPT: acceptance of the goal by action server
        GoalResponse.REJECT: rejection of the goal by action server
        """
        pass

    @abc.abstractmethod
    def result_callback(
        self,
        result: ActionResult,
        status: GoalStatus,
    ) -> ActionClientState:
        """Implement callback to parse out the result of an action server task.

        Returns:
            Must return ActionClientState.DONE, ERROR or CANCELLED for higher level state management
            **Values can be accessed via `self.get_goal_success()` and `self.get_goal_error()`**
            Return values are checked at runtime.
        """
        pass

    def _get_result(self):
        """Send request to get result.

        Args:
            goal_handle: handle provided in `goal_response_callback`.

        """
        if self._goal_handle is not None:
            self._result_future = self._goal_handle.get_result_async()
        else:
            raise ValueError(
                "Goal handle is of type None. This should not be the case."
            )
        self._result_future.add_done_callback(self._wrap_result_callback)

    def _wrap_cancel_callback(self,
                              user_callback: Callable[..., Any],
                              cancelled_handle: ClientGoalHandle,
                              future: Future):
        """Wrapper for user's provided callback function.

        Formulated based off buried ROS documentation.
            ROS Buried Docs:
                Response from CancelGoal is a Cancel Response with fields:
                    - goals_canceling
                    - return_code

        Sources:
        - https://github.com/ros2/examples/blob/master/rclpy/actions/minimal_action_client/examples_rclpy_minimal_action_client/client_cancel.py
        Cancel Goal Documentation Link
        - https://docs.ros2.org/foxy/api/action_msgs/srv/CancelGoal.html
        """
        result: ActionResult | None = future.result()
        if result is None:
            # NOTE: these values should not be none to my understanding as they are guaranteed to by complete
            # otherwise the callback would not be called
            self._logerr("Future result is None which should not occur with callback setup.")
            with self._state_lock:
                if self._goal_handle is cancelled_handle and self.state in self.RUNNING_STATES:
                    self.state = ActionClientState.ERROR
            return
        # checking before user to see if goal got cancelled already (duplicate check but necessary)
        self._loginfo(f"{result}")
        if len(result.goals_canceling) > 0:
            # The response belongs to the handle cancel_goal cancelled.
            with self._state_lock:
                if self._goal_handle is cancelled_handle and self.state in self.RUNNING_STATES:
                    self.state = ActionClientState.CANCELLED
        else:
            self._loginfo("Goal failed to cancel.")
        user_callback(result)

    def cancel_goal(self, usr_callback: Callable[..., Any]):
        """Sends goal cancellation and setups up cancellation callback for caller.

        The callback function provided accepts the CancelGoal Response object.
            - Docs on Structure: https://docs.ros2.org/foxy/api/action_msgs/srv/CancelGoal.html
        """
        if self._goal_handle is not None:
            self._loginfo("Cancelling goal in smarc_action_base.")
            with self._state_lock:
                self.state = ActionClientState.CANCELLING
            cancelled = self._goal_handle
            future = cancelled.cancel_goal_async()
            func = partial(self._wrap_cancel_callback, usr_callback, cancelled)
            future.add_done_callback(func)
        else:
            self._loginfo("No goal present to cancel. Skipping cancellation.")

    def send_goal(self, goal_msg: ActionGoal):
        """Send goal to action server via an asynchronous callback.

        Args:
            goal_msg: a populated ActionGoal message that will be sent to action server

        **Lower Level Details**
        Establishes hooks to `self.goal_response_callback` and `self.feedback_callback` for the user.

        Args:
            goal_msg: a filled out goal message to request the server to complete
        """

        self.state = ActionClientState.SENT
        self._send_goal_future = self._client.send_goal_async(
            goal_msg, feedback_callback=self._wrap_feedback_callback
        )

        self._send_goal_future.add_done_callback(self._wrap_goal_response_callback)

    def get_action_name(self) -> str:
        """Returns the action name of the client."""
        return self._action_name
