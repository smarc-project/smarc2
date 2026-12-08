# smarc_action_base
# How do I use this?

That question is better answered by `behaviours/go_to_geopoint` than in this README. Unless you intend to make additions to the abstract base classes it is recommended to review the implementation shown there to understand how to use `smarc_action_base`.

## GentlerActionServer and GentlerActionClient

Both sides of `smarc_msgs/action/BaseAction`. The goal is a JSON string, the feedback is a string, and the result is `success` and a `failure_reason`.

### GentlerActionServer

```python
from smarc_action_base.gentler_action_server import GentlerActionServer

server = GentlerActionServer(node, 'move_to',
                             on_goal_received, on_cancel_received,
                             prepare_loop, loop_inner, give_feedback,
                             loop_frequency=5.0)
```

On a node in namespace `/evolo`, this sends it a goal:

```bash
ros2 action send_goal /evolo/move_to smarc_msgs/action/BaseAction \
  "{goal: {data: '{\"waypoint\": {\"latitude\": 58.840, \"longitude\": 17.651}, \"speed\": \"fast\"}'}}" --feedback
```

and the server calls your functions like this:

- `on_goal_received(goal)` gets the goal as a dict, `{'waypoint': {'latitude': 58.840, 'longitude': 17.651}, 'speed': 'fast'}`, and returns `(True, '')` to accept it or `(False, 'why not')` to refuse it.
- `prepare_loop()` runs once after you accept.
- `loop_inner()` then runs `loop_frequency` times a second. It returns `(None, '')` to keep going, `(True, '')` when the goal has succeeded, or `(False, 'why')` when it has failed.
- `give_feedback()` runs after each `loop_inner()` that keeps going, and returns the feedback string the client sees.
- `on_cancel_received()` runs when the client asks to cancel. Return `True` to stop the loop, `False` to keep going.

The client gets the reason from a refusal or a failure in the result's `failure_reason`. A refused goal reaches the client as `ERROR` with that reason, not as a ROS rejection, because a ROS rejection can't carry text. If one of your functions raises, every later goal is refused until the node restarts. `behaviours/evolo/evolo_deploy_at` is a full example.

### GentlerActionClient

```python
from smarc_action_base.gentler_action_client import GentlerActionClient

client = GentlerActionClient(node, 'move_to', timeout_s=120.0)

if client.server_alive() and client.send(json.dumps({'waypoint': {'latitude': 58.840, 'longitude': 17.651}, 'speed': 'fast'})):
    report = client.poll()
    while report.running:
        node.get_logger().info(report.feedback)
        ...                       # spin, sleep, whatever your loop does
        report = client.poll()
    print(report.succeeded, report.failure_reason)

client.get_ready()                # forget this goal, so send() works again
```

- `server_alive()` waits up to a second for the server. It returns `True` and the client is `READY`, or `False` and it is `DISCONNECTED`.
- `send(goal_json)` only works when the client is `READY`, and returns `False` otherwise.
- `cancel()` asks the server to stop. If the server refuses, the goal keeps running and the next report has `cancel_refused` set.
- `poll()` returns a `ClientReport` with `state`, `feedback`, `elapsed_s`, `timed_out`, `cancel_refused` and `failure_reason`, plus `running`, `finished` and `succeeded`. `failure_reason` is the server's reason once the goal has failed, been refused or been cancelled. With `timeout_s` set, `poll()` cancels the goal once it has run that long.
- If your loop checks the state itself, `GentlerActionClient.RUNNING_STATES`, `GentlerActionClient.FAILURE_STATES` and `GentlerActionClient.States.DONE` are the states to compare against.

`A_ActionClient` in `bt_action_client_action.py` wraps this client as a py_trees behaviour for the trees that still use one.

## GentlerServiceServer

A `smarc_msgs/srv/BaseService` server. The request is a `task_uuid` and the `params` as a JSON object, and the reply is `accepted` and a `failure_reason`.

```python
from smarc_action_base.gentler_service_server import GentlerServiceServer

server = GentlerServiceServer(node, 'smarc/srv/geofence', on_set_received)
```

On a node in namespace `/sam`, this sets a geofence:

```bash
ros2 service call /sam/smarc/srv/geofence smarc_msgs/srv/BaseService \
  "{task_uuid: '1234', params: '{\"waypoints\": [{\"latitude\": 58.840, \"longitude\": 17.651}, {\"latitude\": 58.841, \"longitude\": 17.653}, {\"latitude\": 58.839, \"longitude\": 17.654}], \"ceiling-altitude\": 0.0, \"floor-altitude\": -20.0}'}"
```

`task_uuid` is the task-uuid of the WARA-PS command the call answers, and may be empty. `on_set_received(params)` gets the params as a dict:

```python
{'waypoints': [{'latitude': 58.840, 'longitude': 17.651},
               {'latitude': 58.841, 'longitude': 17.653},
               {'latitude': 58.839, 'longitude': 17.654}],
 'ceiling-altitude': 0.0,
 'floor-altitude': -20.0}
```

and returns `(True, '')` to accept the request, or `(False, 'why not')` to refuse it. The caller gets `accepted=True`, or `accepted=False` with the reason in `failure_reason`. If `on_set_received` raises, that call and every later one is refused until the node restarts.

- `set_running(True)` while the service is doing something (a geofence is set), and `set_running(False)` when it stops. While running, the server publishes its name, `/sam/smarc/srv/geofence`, on `Topics.WARA_PS_SERVICE_RUNNING_HB_TOPIC` once a second. It starts out not running.
- `send_feedback('fence is up')` publishes `{"service": "/sam/smarc/srv/geofence", "task-uuid": "1234", "feedback": "fence is up"}` on `Topics.WARA_PS_SERVICE_FEEDBACK_TOPIC`. Called from inside `on_set_received`, the task-uuid is the call being answered; any other time, the last accepted call's.

### GentlerServiceClient

```python
from smarc_action_base.gentler_service_client import GentlerServiceClient, ServiceClientState

client = GentlerServiceClient(node, 'smarc/srv/geofence')
params = {
    'waypoints': [{'latitude': 58.840, 'longitude': 17.651},
                  {'latitude': 58.841, 'longitude': 17.653},
                  {'latitude': 58.839, 'longitude': 17.654}],
    'ceiling-altitude': 0.0,
    'floor-altitude': -20.0,
}
if client.server_alive() and client.call(params, task_uuid='1234'):
    report = client.poll()
    while report.waiting:
        ...                       # spin, sleep, whatever your loop does
        report = client.poll()
    if report.state is ServiceClientState.DISCONNECTED:
        print('the server left')
    elif report.answered and not report.accepted:
        print(report.failure_reason)
client.get_ready()                # forget this reply, so call() works again
```

- The client starts `DISCONNECTED`. `server_alive()` waits up to a second. True if the server is there: `DISCONNECTED` becomes `READY`, and `WAITING` or `ANSWERED` stays. False and `DISCONNECTED` if it is not, unless a call is already in flight or a reply is waiting to be read.
- `call(params, task_uuid='')` sends `params` as the JSON object. It returns `False` while a call is out or a reply has not been taken, and when the server is not on the graph. A `DISCONNECTED` client looks for the server once, without waiting. `task_uuid` may be empty.
- `poll()` returns a `ServiceReport` with `state`, `accepted` and `failure_reason`. `accepted` and `failure_reason` are the reply, and they stay empty until `answered`. `waiting` is true while the call is out. If the server leaves the graph while the call is out, the state goes back to `DISCONNECTED` and a late reply is ignored.
- `get_ready()` forgets the reply so `call()` works again. A reply that arrives after that is ignored. `DISCONNECTED` stays `DISCONNECTED`.

Tests live in `tests/` and run against a real server on a private `ROS_DOMAIN_ID`: `python3 -m pytest` from this directory, or `colcon test --packages-select smarc_action_base`. The `ros_graph` fixture that gives each test that private graph is `smarc_action_base.testing`; another package's tests use it with `from smarc_action_base.testing import ros_graph` in their `conftest.py`.

# Library that enforces ROS2 action-client interfaces be implemented using Python Abstract Base Class.
The library intends to abstract and simplify the registering of callbacks and hide some of the async complexity from the user. 

## Abstractions
### Action Type
This is a simple wrapper around ROS2 action type. It enables type based access to empty `Goal`, `Feedback`, `Result` with type hinting which should enable faster development.

    - ROS type will be validated on instantiation with clarifying message added onto ROS's error message

Additionally, ROS type error messages with Action Types were improved to help the user understand that they are passing in the incorrect ROS type.

### ActionXXX Types
These are completely hollow types to appease the type linter in Python. They all technically inherit from `Protocol` and `Msg` but it is safe to ignore these unless there are issues with type hints.

## Method
Async callback functions are wrapped in a simplified decorator like pattern preventing user callbacks from being called directly. Instead they are called through a nested function that enables `Future`'s to be unpacked and abstracted away from the user. Example of this is shown below:

```python

    def _wrap_result_callback(self, future: Future):
        """Simplifies result response callback extracting values from future."""
        result: ActionType.Result = future.result().result
        status: GoalStatus = future.result().status
        self.result_callback(result, status)
```

Additionally type hints have been added to improve LSP integration for all downstream and prevent large amounts of doc searching.

When necessary values are extracted and saved in private variables to store for usage later which may require duplicate checking of values and conditionals. An example of this is extracting goal handles before the user checks if the goal is accepted.

```python
    def _wrap_goal_response_callback(self, future: Future):
        """Simplifies goal response callback extracting values from future."""
        self._goal_handle = future.result()
        if self._goal_handle.accepted:
            self._get_result()
        # calling inheritors function
        self.goal_response_callback(self._goal_handle)
```

# Useful Docs

These examples are very useful in seeing how ROS recommends doing this stuff.
- [Link for Action Client Examples](https://github.com/ros2/examples/tree/master/rclpy/actions/minimal_action_client/examples_rclpy_minimal_action_client)
- [Link for Action Server Examples](https://github.com/ros2/examples/tree/humble/rclpy/actions/minimal_action_server/examples_rclpy_minimal_action_server)

CancelGoal Relevant Docs:

-[CancelGoal Underlying Message](https://docs.ros2.org/foxy/api/action_msgs/srv/CancelGoal.html) 
