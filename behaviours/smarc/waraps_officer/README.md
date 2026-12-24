# waraps_officer

WARA-PS agent nodes for a SMaRC vehicle. `waraps_vehicle` is level 1. `waraps_officer` is levels 2 and 3: it runs tasks and TSTs on the vehicle's action servers, one task per server at a time. `waraps_agents_to_ros` republishes other agents' sensors as `latlon` and `odom`.

Everything is plain `std_msgs/String` carrying JSON, for `str_json_mqtt_bridge` to put on the broker.

The MQTT API these nodes speak is specified in [WARA-PS API](../../../documentation/WARA-PS%20API.md).

## waraps_vehicle

Runs in the robot namespace, and the bringups launch it.

```bash
ros2 launch waraps_officer waraps_vehicle.launch robot_name:=sam0 agent_type:=subsurface pulse_rate:=1.0 use_sim_time:=true
```

### Subscribes

All relative to the robot namespace, all from `smarc_msgs/msg/Topics`.

| Constant | Type | Becomes |
|---|---|---|
| `POS_LATLON_TOPIC` | `geographic_msgs/GeoPoint` | `sensor/position`, `{latitude, longitude, altitude, rostype: "GeoPoint", type: "GeoPoint"}`. `altitude` is the GeoPoint's own field, relative to the water surface. `rostype` is WARA-PS 1.1.2's key; `type` stays until the QGIS plugin reads `rostype`. |
| `ALTITUDE_TOPIC` | `std_msgs/Float32` | `sensor/altitude`, height above whatever is directly below (sea floor, water surface or ground), a JSON number |
| `HEADING_TOPIC`, `COURSE_TOPIC`, `SPEED_TOPIC`, `DEPTH_TOPIC` | `std_msgs/Float32` | `sensor/heading`, `sensor/course`, `sensor/speed`, `sensor/depth`, each a JSON number |
| `ODOM_TOPIC` | `nav_msgs/Odometry` | `sensor/roll`, `sensor/pitch` (degrees, from the orientation quaternion; roll positive starboard down, pitch positive nose down) |
| `VEHICLE_HEALTH_TOPIC` | `std_msgs/Int8` | `sensor/health`, the JSON string `"ready"`, `"waiting"` or `"error"`. A value that is not a `VEHICLE_HEALTH_*` is not published (logged once). |
| `OFFICER_HEALTH_TOPIC` | `std_msgs/Int8` | `direct execution` and `tst execution` in the heartbeat's `levels`, while one arrived in the last `stale_after_s` (any value: an officer in ERROR still answers commands) |

### Publishes (once per pulse)

| Constant | Payload |
|---|---|
| `WARA_PS_HEARTBEAT_TOPIC` | `{"agent-type", "agent-uuid", "levels", "name", "rate", "stamp", "type": "HeartBeat"}` |
| `WARA_PS_SENSOR_*_TOPIC` | one per reading that is finite and younger than `stale_after_s`. A publisher is created the first time a reading qualifies, so a vehicle with no depth sensor never advertises `sensor/depth`. |
| `WARA_PS_SENSOR_INFO_TOPIC` | `{"name", "rate", "sensor-data-provided": [...], "stamp", "type": "SensorInfo"}` |

`sensor-data-provided` is read off the graph: every `std_msgs/String` topic that a node under `/<robot_name>` publishes under `WARA_PS_SENSOR_PREFIX` (`waraps/sensor`), by the part of the name after the prefix. This node's own sensors are in it, and so is anything another node adds (a stick publishing `waraps/sensor/acoustic`). The scan is `smarc_utilities.topic_utils.node_string_topics_under`.

`levels` is `["sensor"]`, plus `"direct execution"` and `"tst execution"` (WARA-PS 1.1.2's words, with a space) if the officer published on `OFFICER_HEALTH_TOPIC` in the last `stale_after_s` seconds.

### Parameters

| Name | Default | |
|---|---|---|
| `robot_name` | required | `name` in heartbeat and sensor_info; the node refuses to start without it |
| `agent_type` | `air` | `agent-type` in the heartbeat. It should be the same word as the base topic's `<domain>` (`subsurface`, `surface`, `air`, ...) |
| `pulse_rate` | `1.0` | Hz; one heartbeat, sensor sweep and sensor_info per pulse |
| `agent_uuid` | `""` → random uuid4 | fixed id if the WARA-PS side needs one |
| `stale_after_s` | `10.0` | a reading older than this, counted from when it arrived, is not published, and an officer health older than this takes the execution levels out of the heartbeat |
| `use_sim_time` | | staleness follows the ROS clock. `stamp` is always the wall clock, UTC epoch seconds, as WARA-PS wants |

## waraps_officer

Runs WARA-PS tasks and TSTs on the vehicle's action servers, one task per server at a time: a `start-task` for a server that is already running a task is refused. In a TST, a `seq` starts its next child when the current one finishes.

```bash
ros2 launch waraps_officer waraps_officer.launch robot_name:=sam0 use_sim_time:=true
```

The node lives in the robot namespace, next to `waraps_vehicle`. It reads `agent-uuid` from the first `waraps/heartbeat` and then drops that subscription.

### Subscribes

| Constant | Type | |
|---|---|---|
| `WARA_PS_ACTION_SERVER_HB_TOPIC` | `std_msgs/String` | the ROS action name. The task name is its last segment, `_` written as `-`. A server that goes quiet for `task_liveliness_timeout` is dropped. |
| `WARA_PS_EXEC_COMMAND_TOPIC` | `std_msgs/String` | JSON: `ping`, `start-task`, `signal-task`, `query-task`, `signal-unit` |
| `WARA_PS_TST_COMMAND_TOPIC` | `std_msgs/String` | JSON: `start-tst`, `signal-unit` |
| `WARA_PS_ABORT_TOPIC` | `std_msgs/String` | ask every task to cancel, and publish `ABORT_TOPIC` |
| `WARA_PS_HEARTBEAT_TOPIC` | `std_msgs/String` | one `agent-uuid`, then unsubscribed |
| `VEHICLE_HEALTH_TOPIC` | `std_msgs/Int8` | last value and its stamp |

What the officer does with each command, and every reply, is in the [WARA-PS API page](../../../documentation/WARA-PS%20API.md): refusals in [4.6](../../../documentation/WARA-PS%20API.md#46-a-task-that-is-refused), vehicle health in [4.7](../../../documentation/WARA-PS%20API.md#47-vehicle-health-smarc-extension), signals in [5](../../../documentation/WARA-PS%20API.md#5-signals), `signal-unit` in [5.4](../../../documentation/WARA-PS%20API.md#54-signal-unit-smarc-extension), TSTs in [6](../../../documentation/WARA-PS%20API.md#6-level-3-tsts-smarc-extension). The ROS side:

- Bad vehicle health (`VEHICLE_HEALTH_TOPIC` not `VEHICLE_HEALTH_READY`, or older than `health_timeout_s`) cancels every executing task. It does not publish `ABORT_TOPIC`.
- `signal-unit` `$abort` and `WARA_PS_ABORT_TOPIC` also publish `ABORT_TOPIC` (`smarc/abort`, `Empty`). The captain decides what that does to the actuators. `signal-task` `$abort`, `$enough` and `signal-unit` `$enough` do not publish it.
- `$cancel_abort` is refused: the officer has no emergency state to clear.
- A ROS action cannot pause, so `$pause` cancels the task's goal and `$continue` sends it again with the same params.
- `OFFICER_HEALTH_TOPIC` is an `Int8` with the same values as vehicle health: `VEHICLE_HEALTH_READY` when no cancel is waiting for an answer, `VEHICLE_HEALTH_WAITING` while one is, and `VEHICLE_HEALTH_ERROR` when a server refused a cancel and its action is still running. It does not say which server.

### Publishes

| Constant | When |
|---|---|
| `WARA_PS_DIRECT_EXECUTION_INFO_TOPIC` | every pulse, and within a tick when the `tasks-executing` rows or the TST's row differ from the last ones sent. `tasks-available`, `tasks-executing` |
| `WARA_PS_TST_EXEC_INFO_TOPIC` | with the direct one, and within a tick when the TST's row changes. `tsts-executing`, `type: TSTExecutionInfo`, no task lists |
| `WARA_PS_EXEC_RESPONSE_TOPIC`, `WARA_PS_TST_RESPONSE_TOPIC` | one per command, and one when a task ends ([4.2](../../../documentation/WARA-PS%20API.md#42-responses)) |
| `WARA_PS_EXEC_FEEDBACK_TOPIC`, `WARA_PS_TST_FEEDBACK_TOPIC` | every pulse per executing task, and right away on changes ([4.3](../../../documentation/WARA-PS%20API.md#43-feedback)) |
| `WARA_PS_SENSOR_EXECUTING_TASKS_TOPIC` | with the execution info. The `tasks-executing` rows as a bare list |
| `ABORT_TOPIC` | unit abort only |
| `OFFICER_HEALTH_TOPIC` | every tick and every pulse. `VEHICLE_HEALTH_READY`, `WAITING`, or `ERROR` |

A TST's leaves are tasks like any other, so they are in `tasks-executing` too, with a `tst-uuid` key naming their TST; a direct task's row has none (the swarm spec tags a Sub-Task with `parent-task-uuid` the same way). A `tsts-executing` row is `{tst-uuid, tst-status}`, for the TST whose final response has not gone out yet. The list holds at most one row, since a second start-tst is refused while a TST runs. `tst-status` is `running`, then `aborted` or `enough` while its leaves answer their cancels, by whether it will end failed or finished ([6.4](../../../documentation/WARA-PS%20API.md#64-tst_execution_info): a leaf failing in a `conc` does not by itself turn it `aborted`). WARA-PS 1.1.2 defines neither the `tst-uuid` row key nor `tsts-executing`.

The messages themselves are defined on the page: responses in [4.2](../../../documentation/WARA-PS%20API.md#42-responses), feedback in [4.3](../../../documentation/WARA-PS%20API.md#43-feedback), `tasks-executing` rows in [4.4](../../../documentation/WARA-PS%20API.md#44-direct_execution_info), TST replies in [6.2](../../../documentation/WARA-PS%20API.md#62-responses-and-feedback), `tsts-executing` rows in [6.4](../../../documentation/WARA-PS%20API.md#64-tst_execution_info), `ping` and `query-task` in [8](../../../documentation/WARA-PS%20API.md#8-ping-and-query-task-smarc-extension).

A goal sent to an action server is the task's `params` re-encoded with `json.dumps`: duplicate keys keep the last value, decimals beyond double precision are rounded, `1e400` becomes `Infinity`, and `NaN` and `Infinity` pass on as bare words. The officer sets no time limit on a task: a task's `params.timeout` goes to its server inside the goal like any other param, and that server decides what to do with it. A TST does have one: `params.timeout` on the TST root (1800 s if missing), timed by the officer, aborts the TST's leaves. A direct task running beside the TST keeps running, unless the TST was sent with a `null` `tst-uuid` ([6.1](../../../documentation/WARA-PS%20API.md#61-start-tst)).

```json
{"command": "start-task", "com-uuid": "c1", "task-uuid": "t1", "task": {"name": "move-to", "params": {"waypoint": {"latitude": 58.85, "longitude": 17.67, "altitude": 0.0}}}}
```

### Parameters

| Name | Default | |
|---|---|---|
| `robot_name` | required | `name` in the execution info; the node refuses to start without it |
| `pulse_rate` | `1.0` | Hz; execution info, feedback, `tasks-executing`, sent again even when nothing changed |
| `tick_rate` | `10.0` | Hz; `advance_tasks()` polls the action clients |
| `task_liveliness_timeout` | `10.0` | seconds without an action-server or service heartbeat before it is forgotten, and without a running heartbeat before a service leaves `services-executing` |
| `health_timeout_s` | `10.0` | a health sample older than this means the vehicle is not ready |
| `service_answer_timeout_s` | `5.0` | seconds a service call may go unanswered before it answers `failed` with `service did not answer` |
| `use_sim_time` | | liveliness and timeouts follow the ROS clock. `stamp` is always the wall clock, UTC epoch seconds |

### Services

A service is a `GentlerServiceServer` (`smarc_action_base`, or `smarc_action_base_cpp` in C++). WARA-PS has no services, so they have their own topics and are not listed in `tasks-available`. A service that publishes its name on `WARA_PS_SERVICE_HB_TOPIC` is listed in `services-available`, and dropped after `task_liveliness_timeout` without one. Its WARA-PS name is the last part of its ROS name, with `_` written as `-`: `/sam/smarc/srv/geofence` is `geofence`.

A service command on `WARA_PS_SRV_COMMAND_TOPIC` has a `start-task`'s shape, without the `command` word:

```json
{"com-uuid": "c1", "task-uuid": "t1", "task": {"name": "geofence", "params": {"reset-geofence": true, "reset-islands": true}}}
```

The officer calls the service through `GentlerServiceClient`, with the command's `task-uuid` and the task's `params` (`{}` if there are none), and does not wait for the answer. When the answer arrives, the officer publishes a task response on `WARA_PS_SRV_RESPONSE_TOPIC`: `finished` if the service accepted, or `failed` with the service's `failure_reason` as `fail-reason`. A service answers once, so an accepted call is `finished` even if the service keeps doing something; that shows in `services-executing`.

The officer also answers `failed` with `service not available` when no service has that name, or when the client reports that the server has left the graph during a call. It answers `service is busy` while a call waits for its answer, `service is not ready` when the server is not on the graph yet, and `service did not answer` after `service_answer_timeout_s` without an answer (a later answer is dropped). A service that only misses a heartbeat stays available until `task_liveliness_timeout`, and that does not end a call. A missing service is not an officer health failure. Vehicle health does not stop a service call, since any node on the ROS graph can call the service directly anyway.

| Constant | |
|---|---|
| `WARA_PS_SERVICE_HB_TOPIC` | subscribed. The ROS service name, 1 Hz. |
| `WARA_PS_SERVICE_RUNNING_HB_TOPIC` | subscribed. The ROS service name while the service says it is running. |
| `WARA_PS_SERVICE_FEEDBACK_TOPIC` | subscribed. `{service, task-uuid, feedback}`, from `send_feedback` |
| `WARA_PS_SRV_COMMAND_TOPIC` | subscribed. The service command above. |
| `WARA_PS_SRV_RESPONSE_TOPIC` | one per command |
| `WARA_PS_SRV_FEEDBACK_TOPIC` | each service feedback, as `{agent-uuid, task-uuid, name, feedback}` |
| `WARA_PS_SRV_EXECUTION_INFO_TOPIC` | every pulse. `{name, rate, type: ServiceExecutionInfo, stamp, services-available, services-executing}`, each row `{name, last_seen, ros_name}` |
| `WARA_PS_SENSOR_EXECUTING_SERVICES_TOPIC` | every pulse. A JSON list of the names in `services-executing`, e.g. `["geofence"]`: services whose running heartbeat is fresh. |

## waraps_agents_to_ros

The bridge mirrors another agent's sensors onto `<agent>/waraps/sensor/*`. This node reads those strings and publishes `<agent>/smarc/latlon` (`GeoPoint`) and `<agent>/smarc/odom` (`Odometry`) in the frame `<robot_name>/odom`, the same topics our own vehicles use.

The node stays at `/`. The agent name is already the topic namespace. Our own robot is skipped. So is any agent whose `smarc/latlon` has a publisher other than a `waraps_agents_to_ros` node: that agent is a vehicle on this graph. This is checked every round, so an agent mirrored before its vehicle showed up on the graph is dropped. Latlon becomes a pose in `<robot_name>/odom` through `smarc_georef_cpp`, and that transform is cached. Heading is preferred over course. A heading of 0 (north) is ENU yaw pi/2. Speed is along the course, written into the body frame: when the course and the heading differ it has a `linear.y`. The covariance diagonal is the ellipse squared.

```bash
ros2 launch waraps_officer waraps_agents_to_ros.launch broker_addr:=20.240.40.232 broker_port:=1884 robot_name:=evolo mqtt_agent_name:=aldo_evolo domain:=surface ellipse_x_m:=1.0 ellipse_y_m:=0.5
```

`mqtt_agent_name` is the agent the bridge mirrors. The node picks up every mirrored agent on the graph.

This launch starts a second bridge that also carries the vehicle's own topics, so the vehicle can show up twice or answer every command twice: see [WARA-PS API 2.8](../../../documentation/WARA-PS%20API.md#28-bridges).

| Name | Default | |
|---|---|---|
| `robot_name` | `evolo` | odom frame is `<robot_name>/odom` |
| `use_sim_time` | `false` | the launch passes it through; set it when `/clock` is the sim |
| `odom_link` | `odom` | TF frame under `robot_name` |
| `base_link` | `base_link` | child frame under the agent |
| `publish_rate_hz` | `1.0` | |
| `transform_timeout_s` | `10.0` | how long to wait for the UTM to odom transform |
| `prefer_heading` | `true` | use heading, and course when heading has not arrived |
| `angle_unit` | `deg` | `rad`, `radian`, or `radians` pass through |
| `position_covariance.ellipse_x_m` | `5.0` | squared onto the covariance diagonal |
| `position_covariance.ellipse_y_m` | `5.0` | |
| `position_covariance.ellipse_z_m` | `0.0` | |
| `utm_frame_override` | empty | use this frame instead of `utm_<zone>_<band>` |

## Tests

```bash
cd behaviours/smarc/waraps_officer && python3 -m pytest -q
```
