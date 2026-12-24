# WARA-PS API on SMaRC vehicles

This page is the spec for how SMaRC vehicles talk to commanders over MQTT. It is based on the [WARA-PS API 1.1.2](https://waraps.org/api/). You do not need to open the WARA-PS files to read this page: everything our vehicles send and take is defined here, except each task's and each service's own params ([4.1](#41-start-task), [7.2](#72-topics-and-messages)) and the payloads of sensors other programs add ([3.3](#33-sensors)). Parts that WARA-PS 1.1.2 does not have are marked *SMaRC extension*. A commander that speaks WARA-PS 1.1.2 can talk to our vehicles once it has read [section 9](#9-if-you-already-speak-wara-ps-112), which lists everything we add to it and every place we depart from it.

The officer nodes' topics and parameters are in the [waraps_officer README](../behaviours/smarc/waraps_officer/README.md).

**Contents**

1. [Words used on this page](#1-words-used-on-this-page)
2. [Topics](#2-topics)
3. [Level 1: heartbeat and sensors](#3-level-1-heartbeat-and-sensors)
4. [Level 2: tasks](#4-level-2-tasks)
5. [Signals](#5-signals)
6. [Level 3: TSTs](#6-level-3-tsts-smarc-extension)
7. [Services](#7-services-smarc-extension)
8. [ping and query-task](#8-ping-and-query-task-smarc-extension)
9. [If you already speak WARA-PS 1.1.2](#9-if-you-already-speak-wara-ps-112)

## 1. Words used on this page

- **Commander**: whatever sends commands to a vehicle and reads its replies, such as the QGIS mission planner.
- **ROS node**: one program running on the vehicle.
- **ROS topic**: a named stream of messages inside the vehicle.
- **ROS clock**: the vehicle's own clock. On a real vehicle it is the wall clock. In a simulator it is sim time, which can run faster or slower than the wall clock.
- **ROS 2 Humble, ROS 2 Jazzy**: the two ROS 2 releases SMaRC builds for. Humble runs Python 3.10 and Jazzy Python 3.12. The JSON depth limits in [2.7](#27-inputs-that-crash-the-officer-or-the-bridge) differ between the two.
- **Bringup**: the script that starts all of a vehicle's programs with their settings. **Launch**: the ROS command a bringup uses to start one program with its settings. Facts on this page about what the bringups do are read from their scripts.
- **Action server**: a program on the vehicle that does one kind of job, such as `move_to`. It takes a goal, sends feedback, can be asked to cancel, and ends with a result. A ROS 2 action has no pause.
- **Service**: something a vehicle does with one call, such as setting a geofence. *SMaRC extension.*
- **ROS name**: the full name of a topic, action server or service inside the vehicle, such as `/sam0/move_to`. It starts with the vehicle's namespace, `/<robot_name>`, which the vehicle's programs run under.
- **Bridge**: a running copy of the bridge program, `str_json_mqtt_bridge`. It carries messages between the vehicle's ROS topics and the MQTT broker ([2.8](#28-bridges)).
- **`waraps_vehicle` and the officer**: a vehicle that takes commands runs two ROS nodes that speak this API, plus the vehicle's bridges (next entry). `waraps_vehicle` sends the heartbeat and the sensors. `waraps_officer`, "the officer", takes the commands and runs them on the vehicle's action servers.
- **The vehicle's bridges**: every bridge started on the vehicle from `str_json_mqtt_bridge`'s `waraps_bridge.launch`, and any started from `waraps_officer`'s `waraps_agents_to_ros.launch` with the vehicle's `robot_name` ([2.8](#28-bridges)). This page does not cover `evolo_private`'s own `waraps_bridge.launch` (a package this repository does not hold).
- **paho-mqtt**: the Python MQTT library the bridge program uses.
- **Server heartbeat**: inside the vehicle, each action server and service built on SMaRC's action base (below) publishes its ROS name once a second. The officer learns from that what the vehicle offers. It is not the `heartbeat` topic of [3.1](#31-heartbeat).
- **Running heartbeat**: a service that is on also publishes its ROS name once a second on another topic, the running heartbeat.
- **SMaRC's action base**: the two packages our action servers and services can be built on, `smarc_action_base` for Python and `smarc_action_base_cpp` for C++. Both send the same heartbeats, and the same `missing reason` and `A callback of this service failed earlier…` texts.
- **Task**: one job for one action server, started with `start-task`.
- **TST** (task specification tree): a mission, a tree of tasks run in order or together. A **leaf** is one task in the tree. *SMaRC extension.*
- **The infos**: `direct_execution_info`, `tst_execution_info` and `srv_execution_info`, the lists of what a vehicle offers and runs.
- **Agent**: anything with its own base topic on the broker ([2.1](#21-base-topic)). Each of our vehicles is one.
- **Acoustic relay**: the relay bringup starts two sensor-only agents, `relay_sam` and `relay_lolo`. Each publishes one vehicle's position received over the acoustic link, and runs its own `waraps_vehicle` and bridge but no officer.
- **Pulse**: one period of the heartbeat's `rate`. Most messages go out once a pulse. The programs default to 1 Hz. The shipped bringups set 0.5 Hz for sam, lolo, evolo and the acoustic relays, and 2 Hz for the DJI drones.
- **Vehicle health**: the value `sensor/health` shows ([4.7](#47-vehicle-health-smarc-extension)). **Bad health** is health that is not `ready`, or not heard for 10 s.
- **Stop**: anything that asks a task to end before its goal is done: `$abort`, `$enough`, `signal-unit` `$abort` or `$enough`, a message on `abort`, bad vehicle health, the TST timeout, or a TST cancelling one of its leaves. A TST cancels a leaf when a sibling fails in its `conc` (a TST node that runs its children together, [6.1](#61-start-tst)), when a sibling finishes first under `stop-on-first` (a `conc` that ends with its first child to finish), or on `$abort` on another leaf of the same TST. A stop cancels the goal, if one was sent, and waits for the server's answer. [5.3](#53-stopping) has every stop in one table.
- **Stopping as finished, being aborted**: a task stopped by `$enough`, `signal-unit` `$enough` or `stop-on-first` is stopping as finished: its row says `enough` and its feedback `finished`. A task stopped by any other stop is being aborted: its row and feedback say `aborted`.
- **Executing task**: a task that is planning, running, paused or stopping. Every task in `tasks-executing` is executing.
- **Timer step**: the officer checks its tasks every 0.1 s (its `tick_rate` default, 10 Hz). One such check is a timer step. It applies bad health and the TST timeout, sends goals and the pause's cancel, and notices how goals ended. A stop's cancel goes out as soon as the stop arrives, with the exceptions in [5.3](#53-stopping).
- **Held goal**: the goal of a task paused before its goal was sent, on a connected server. The task shows `paused`, and `$continue` sends the goal.
- **Connected server**: a server the officer has connected to. That happens at the first timer step at which the server is up while a task on it waits to send its goal, or when a task on it ends, whichever comes first. A server stays connected until the officer restarts, even if it goes away.
- **UTM**: the flat map grid vehicles use, cut into numbered zones. A vehicle's **UTM frame** is the frame named for its zone in the vehicle's ROS transform tree (TF), the tree of coordinate frames its programs share.

## 2. Topics

### 2.1 Base topic

Our bridge launch gives every vehicle that uses it a base topic on the broker, `<context>/unit/<domain>/<realsim>/<user>_<robot_name>`, e.g. `isee/unit/subsurface/real/<user>_sam0`. `<base>` on this page stands for that whole base topic.

| Part | Meaning |
|---|---|
| `<context>` | the project, `waraps` by default |
| `<domain>` | `air`, `ground`, `surface`, `subsurface`, `space` or `virtual` |
| `<realsim>` | `real` or `simulation` |
| `<user>` | the login of whoever starts the bridge (`$USER`) |
| `<robot_name>` | the vehicle's name |

- Most bringups set `<context>` for their project.
- `<user>` is `nouser` when `$USER` is unset.
- The `name` in the heartbeat and the infos is plain `<robot_name>`, e.g. `sam0`.

The bridge ([1](#1-words-used-on-this-page)) runs on the vehicle and is drawn on its own in the diagrams. It connects `<base>/<topic>` on the broker with `/<robot_name>/waraps/<topic>` in ROS. [2.8](#28-bridges) has the details: brokers, several bridges, and what can break one.

### 2.2 Topic list

| From the vehicle | To the vehicle | Section |
|---|---|---|
| `heartbeat`, `sensor_info`, `sensor/*` | | [3](#3-level-1-heartbeat-and-sensors) |
| `direct_execution_info`, `exec/response`, `exec/feedback` | `exec/command` | [4](#4-level-2-tasks), [5](#5-signals), [8](#8-ping-and-query-task-smarc-extension) |
| `tst_execution_info`, `tst/response`, `tst/feedback` (*SMaRC extension*) | `tst/command` (*SMaRC extension*) | [6](#6-level-3-tsts-smarc-extension) |
| `srv_execution_info`, `srv/response`, `srv/feedback` (*SMaRC extension*) | `srv/command` (*SMaRC extension*) | [7](#7-services-smarc-extension) |
| | `abort` (*SMaRC extension*) | [5.5](#55-abort-smarc-extension) |

### 2.3 How a message travels

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant O as Officer
        participant A as Action server
    end
    C->>B: <base>/exec/command
    B->>Br: <base>/exec/command
    Br->>O: /<robot_name>/waraps/exec/command
    O->>A: ROS goal
    A-->>O: ROS feedback, result
    O-->>Br: /<robot_name>/waraps/exec/response
    Br-->>B: <base>/exec/response
    B-->>C: <base>/exec/response
```

The diagrams below draw a message as one arrow between the commander and the officer or `waraps_vehicle`. It still goes through the broker and the bridge as above. Solid arrows are commands, dashed arrows are replies, feedback and infos. Arrows between the officer and an action server are ROS messages inside the vehicle. Each diagram shows the order the vehicle sends in.

### 2.4 Delivery

- **Send UTF-8 JSON without a byte-order mark.** A byte-order mark makes the command fail to parse ([4.6](#46-a-task-that-is-refused)), and a payload that is not UTF-8 stops the bridge that receives it (the Warning in [2.8](#28-bridges)).
- **Ignore `com-uuid`s you did not send.** Other commanders' replies, feedback and refusals reach every commander on the broker.
- **Only the order of messages on one topic is guaranteed**, and only with one bridge per broker ([2.8](#28-bridges)). A response and a feedback sent together can arrive in either order.
- **Never send a command retained.** The bridge runs a retained message again each time it subscribes, after every reconnect. A retained `abort` aborts at every reconnect.
- **A message can be lost.** The bridge sends and subscribes at MQTT QoS 0, and nothing is retained. The heartbeat, `sensor_info`, the infos, `sensor/executing_tasks`, `sensor/executing_services` and `waraps_vehicle`'s fresh sensors are sent again every pulse. Responses are sent once, and so is `srv/feedback`. Task and leaf feedback is sent again every pulse while the task is executing.
- **A missed reply.** A commander that missed a reply can send `query-task` ([8](#8-ping-and-query-task-smarc-extension)), which only knows tasks and leaves still executing. To send a command again, give it a new `com-uuid` ([4.8](#48-how-to-read-a-failed-response)).

### 2.5 Clocks and limits

- Every `stamp` is the wall clock, UTC epoch seconds with a fraction, also when the vehicle runs in a simulator.
- These durations (the 10 s limits on health, stale readings and heartbeats, the 5 s service answer limit, the TST timeout, the timer step and the pulse) count on the vehicle's ROS clock, as the officer and `waraps_vehicle` keep it. A bridge from `str_json_mqtt_bridge`'s `waraps_bridge.launch` always runs on the wall clock, its once-a-second scan for new sensors included: that launch takes no `use_sim_time`, so the `use_sim_time` that sam's, lolo's, evolo's and the relays' bringups pass is ignored. A second bridge from `waraps_agents_to_ros.launch` runs on sim time when that launch's `use_sim_time` is set (it is off by default). Each server's and service's own timers, such as its heartbeat, its running heartbeat and the geofence's 5 s polygons, run on that program's clock.
- The 10 s limits on servers, services and the officer are checked once a pulse: something counts as gone at the first pulse after more than 10 s without it.
- A ROS clock that jumps backwards, or forwards far enough, makes every reading count as old until a new one arrives. Health then counts as silent, so a timer step in that gap aborts every executing task with `vehicle health silent`. `waraps_vehicle` drops the execution levels and stops sending its sensors until new readings arrive.
  - **Backwards**, such as a simulator restarted under a running vehicle: a running TST's timeout and the 5 s service answer limit are pushed back by the jump. A server or service that dies stays listed for the jump plus 10 s.
  - **Forwards**, such as a real vehicle's clock stepped by network time (NTP) or GPS: a reading, health and the server lists count the jump plus the reading's age against their limit. So a jump a little under a limit can trip it, for example a 4.5 s step against the DJI officer's 5 s health limit with health sent once a second. A TST timeout and the 5 s service answer limit (`service did not answer`) come early by the size of any forward jump. A server or service not heard between the jump and the next pulse can drop out at that pulse, busy services included, so `services-executing` can empty. A server busy with one of our tasks stays. They come back with their next server heartbeat.
- The 10 s and 5 s limits are defaults that a bringup can change: the DJI bringup sets the officer's health limit to 5 s. The page gives the defaults.

### 2.6 Finding vehicles

Subscribe to `<context>/unit/+/+/+/heartbeat` to hear every vehicle in a project, or `+/unit/+/+/+/heartbeat` for every project on the broker. A vehicle whose `levels` holds only `"sensor"` has not heard its officer in the last 10 s, or not yet since `waraps_vehicle` started, or its ROS clock just jumped ([2.5](#25-clocks-and-limits)), and may not answer commands. A vehicle that runs no officer, as the acoustic relays do, always shows only `"sensor"` and never answers commands. Right after `waraps_vehicle` starts, the levels can show only `"sensor"` even while the officer is up. The levels lag an officer that dies by up to 10 s plus one pulse.

### 2.7 Inputs that crash the officer or the bridge

These inputs stop the officer. The heartbeat then drops to `["sensor"]` within 10 s plus a pulse ([2.6](#26-finding-vehicles)), and the vehicle takes no commands until the officer restarts. Goals already sent keep running on their servers, nothing cancels them, and a message on `abort` reaches nothing until the officer restarts. The restarted officer does not know those goals either: they are not in `tasks-executing` and no signal reaches them. After the officer restarts, a `signal-unit` `$abort` or a message on `abort` reaches the vehicle only as a message on `smarc/abort`. The vehicle's own control decides what that does. A new start on such a server goes to a server that is still busy, and what happens then is up to that server.

- On `exec/command`, `tst/command` or `srv/command`: a whole number longer than 4300 digits (Python's default int digit limit, read from the code), or JSON nested too deep. The limit depends on the Python version: measured outside a node, JSON fails past about 990 levels on ROS 2 Humble (Python 3.10.12, the `ros:humble` image) and past about 10 000 on ROS 2 Jazzy (Python 3.12.3). Inside the officer it is a little lower.
- A `start-tst` whose `params.timeout` is a JSON number written as a whole number beyond the largest double, about ±1.8 × 10^308, either sign. Measured outside a node on Humble (Python 3.10.12) and Jazzy (Python 3.12.3): turning it into a float raises an error, which the officer does not catch (read from the code).
- A `start-tst` with a leaf `task-uuid` that is a list or an object. It crashes only when the TST passes every refusal in [6.1](#61-start-tst) except `<leaf name> would run twice at once`, which is checked after it.
- A `start-tst` whose tree is nested too deep. It can crash the officer when the TST starts, or later, mid-mission, when a leaf ends. Measured outside a node, on Humble (Python 3.10.12) and Jazzy (Python 3.12.3), with one leaf at the bottom; inside the officer the limits are a little lower:
  - nested `seq`, or nested `conc` whose leaf finishes: fails past 495 levels on Humble and 498 on Jazzy;
  - nested `conc` whose leaf fails, or `stop-on-first` `conc` whose leaf finishes: fails past 165 levels on Humble and 199 on Jazzy.
- Read from the code: an id or `description` nested close to the JSON limit. The command parses, but the officer sends it back as deep or up to two levels deeper, inside replies, feedback and the infos. Its own JSON writing can then crash it at once, while it answers the command, or at a later timer step, after the goal went out. If the officer gets it out, the bridge can fail to read it (the last bridge input below).
- An `srv/command` whose `task-uuid` is not a string, when the named service is in `services-available`.
- A `start-task` whose `task-uuid` is a list or an object. It runs, but crashes the officer when it ends while a TST is running and not yet stopping, or when a running TST's `conc` cancels its leaves while it executes.

Five inputs break the bridge:

- A payload that is not UTF-8 kills the receiving bridge's MQTT loop (the Warning in [2.8](#28-bridges)).
- On a bridge that reads other agents' sensors, an agent id or sensor name that is not a valid ROS name stops its MQTT loop the same way ([2.8](#28-bridges)).
- A sensor from a program on the vehicle whose text nests `[` or `{"key":` past the JSON limit above, even when it is not valid JSON. It can end the process of the vehicle's bridges, with either paho-mqtt version, so nothing goes either way until they restart. That includes the sensors of another agent whose broker id equals our `<robot_name>` ([2.8](#28-bridges)). The error was measured outside a node on Humble and Jazzy; that the process ends is read from the code.
- A sensor whose text is a long chain of operators, from a program on the vehicle or from another agent whose broker id equals our `<robot_name>`. It ends the process of the vehicle's bridges, with either paho-mqtt version. Measured outside a node: a unary minus chain of 6000 characters (`--…-1`) raises an uncaught `MemoryError` on Humble (Python 3.10.12) and Jazzy (Python 3.12.3). A sum or attribute chain of 10 000 terms (`1+1+…`, `x.y.y…`) raises an uncaught `RecursionError` on Jazzy and is dropped on Humble, where a 200 000-term sum crashes Python itself. That the bridge process then ends is read from the code.
- Read from the code: an id or `description` the officer sends back nested past the JSON limit, as above, also ends the process of the vehicle's bridges, with either paho-mqtt version ([2.8](#28-bridges)), since each forwards the officer's topics.

### 2.8 Bridges

A bridge carries each topic in one direction, as [2.2](#22-topic-list) lists. Toward the vehicle it passes the text on as it is. Toward the broker the vehicle sends JSON, and the bridge writes it out again with the same content. That holds for everything `waraps_vehicle` and the officer send, except an id or `description` nested close to the JSON limit ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)). For other programs' sensors the rewrite can change the content ([3.3](#33-sensors)).

- Text is cut at its first NUL byte, both ways, since it passes through a ROS string (measured on ROS 2 Jazzy with rclpy).

**Warning:** a single payload that is not UTF-8 stops the MQTT loop of the bridge that receives it, for good. That holds on any topic the bridge receives, including other agents' sensors when the bridge is set to read them. Every later message toward the vehicle through that bridge, `abort` included, is lost until it restarts. A bridge the payload did not reach keeps working. What happens to messages from the vehicle depends on the paho-mqtt version the bridge loads:

- **paho-mqtt 1.6.1**, the Ubuntu package the bridge declares: nothing goes out either, so the vehicle goes silent on the broker. Measured with a plain paho client and a local broker.
- **paho-mqtt 2.1**, installed with pip: messages from the vehicle keep flowing, so from the broker the vehicle looks fine. The simulator capture (ROS 2 Jazzy, Python 3.12) used 2.1. After the bad payload it saw `direct_execution_info`, `tst_execution_info`, `srv_execution_info`, `sensor/executing_tasks` and the pulse feedback go on for the 5 s it watched, and a `ping` got no reply. The capture did not record the heartbeat: that it keeps listing the execution levels is read from the code.
- On 2.1 the dead loop never reconnects, so the first time the broker connection drops, the vehicle goes silent too (read from the code).

**Brokers.** Each bridge's broker host and port come from the vehicle's bringup: ask the operator. The bridge speaks MQTT 3.1.1, without TLS in the shipped settings. The shared broker most bringups connect to is `20.240.40.232:1884`, plain MQTT, with no account.

- DJI's connects only to `localhost:1889`, a broker the bringup starts itself, when it runs the simulator on Linux. Otherwise it uses `20.240.40.232:1884`.
- Sam's uses `20.240.40.232:1884` on the vehicle itself (login `orin`). Elsewhere it takes the host and port from the operator's shell (`LOCAL_MQTT_BROKER_IP`, `LOCAL_MQTT_BROKER_PORT`); unset, the broker address is empty.

**Several brokers.** Read from the bringups: a bringup can start one bridge per broker. Lolo's starts two, to `20.240.40.232:1884` and to a local one at `127.0.0.1:1883` (its CI test mode starts only the local one). On the real vehicle it also runs `lolo_local_mqtt_translator`, which is not in this repository, so what it does to the WARA-PS topics is not known here. Evolo's starts one to `20.240.40.232:1884` and a second from `evolo_private`, a package this repository does not hold; its broker is named only in a shell comment, and whether it carries the officer's topics is not known here.

- Read from the code: the vehicle takes commands from every broker one of the vehicle's bridges connects it to (both of lolo's, evolo's first).
- Read from the code: every reply, feedback and refusal goes out on each of those brokers, whichever broker the command came from ([2.4](#24-delivery)).

**Other agents' sensors.** A vehicle may also read other agents' `sensor/*` from the broker, when its bridge is set to read them: named agents, or all with `#`. `str_json_mqtt_bridge`'s `waraps_bridge.launch` leaves that off. A bridge set to read them only reads agents under its own `<context>/unit/<domain>/<realsim>`. It does not send those out again, with one exception: if another agent's broker id equals our `<robot_name>`, its sensors land under our namespace, go out as our own, and are listed in our `sensor_info`.

- Read from the code, with the name check measured on ROS 2 Jazzy: a bridge that reads other agents turns each agent id and sensor name into a ROS topic name. An id or name that is not a valid ROS name, for example one with `-`, `.`, a space or a leading digit, raises an error in the bridge's MQTT callback and stops its MQTT loop as in the Warning above. Another agent started by a login with a dot, such as `john.doe_sam0`, is enough.

**A second bridge on the same broker.** Read from the code: `waraps_agents_to_ros.launch` starts a second bridge on the same vehicle, set to read one other agent's sensors (`mqtt_agent_name`). Read from the bringups: none of them starts it; an operator starts it by hand. It loads the same topic list as `waraps_bridge.launch`, so it also carries every vehicle topic, each in its own direction, under a base topic of its own (`<context>` defaults to `smarcsim` there). What follows holds when it uses the vehicle's broker and `robot_name`; the launch defaults to `20.240.40.232:1884` and `robot_name` `evolo`. The base topics hold the login of whoever started each bridge, so they can match only when the same user started both.

- With its default `<context>`, the vehicle shows up twice on the broker, with two heartbeats of the same `name` and `agent-uuid`. It takes commands on both base topics and replies on both.
- With the vehicle's own `<context>`, `<domain>` and `<realsim>` the two base topics match, and every command reaches the officer twice. An accepted `start-task` still executing when the copy lands gets `task-uuid already running`; one that has already ended runs again. A `start-tst` gets `task already executing on a mission`, whose `response-to` is the `com-uuid` of a start that got `running` ([4.8](#48-how-to-read-a-failed-response)), or runs again after its last response.
- In that case the rest is doubled too. A duplicated `srv/command` gets both `finished` and `failed` (`service is busy`) on the same ids, in either order, or, if the service already answered, runs twice: a geofence polygon is added twice. `services-executing` lists the service as long as it says it is on, whatever the replies said. A refused `start-task` gets its refusal again, with feedback where [4.6](#46-a-task-that-is-refused) gives one, and a refused `start-tst` gets its refusal again too. A `signal-task` gets two `running` replies and its feedback twice, except a duplicated `$continue`, whose second copy changes nothing and sends no feedback. `ping`, `query-task` and `signal-unit` answer twice. Both bridges send every vehicle message to the same broker topic over two connections, so every reply, feedback and info arrives twice, and the copies can interleave: one bridge's `running` can come after the other's `finished`.

## 3. Level 1: heartbeat and sensors

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant V as waraps_vehicle
        participant O as Officer
    end
    O-->>V: officer health, ROS, 10 Hz
    loop every pulse, 1 Hz by default
        V-->>C: heartbeat, levels ["sensor", "direct execution", "tst execution"]
        V-->>C: sensor/position, sensor/heading, sensor/depth, ...
        V-->>C: sensor_info, sensor-data-provided
    end
    Note over V,O: no officer health for 10 s
    V-->>C: heartbeat, levels ["sensor"]
```

### 3.1 heartbeat

Sent every pulse.

| Field | Type | Meaning |
|---|---|---|
| `agent-type` | string | the vehicle's domain, one of the `<domain>` words |
| `agent-uuid` | string | names the vehicle in every reply it sends |
| `levels` | list | `["sensor"]`, plus `"direct execution"` and `"tst execution"` while the officer is alive |
| `name` | string | `<robot_name>` |
| `rate` | number | the pulse rate, Hz |
| `stamp` | number | UTC epoch seconds |
| `type` | string | `"HeartBeat"` |

- `agent-uuid` is a UUID v4, new at every start of `waraps_vehicle`, unless the bringup sets `agent_uuid`, which can be any string.
- The officer copies it from the first heartbeat it hears: replies sent before that carry `""`. If `waraps_vehicle` restarts without `agent_uuid` set, the heartbeat's `agent-uuid` differs from the one in replies until the officer restarts too.

When the officer has been silent for 10 s, `levels` drops `"direct execution"` and `"tst execution"`, so a commander can see that this vehicle may not take tasks right now.

<details><summary>Example: heartbeat</summary>

From a run in the simulator (ROS 2 Jazzy, default 1 Hz pulse).

```json
{"agent-type": "subsurface", "agent-uuid": "ad912eac-a990-4193-91d3-d80523dd39b6", "levels": ["sensor", "direct execution", "tst execution"], "name": "lolo_auv_v1", "rate": 1.0, "stamp": 1798063406.5212586, "type": "HeartBeat"}
```

</details>

### 3.2 sensor_info

Sent every pulse, so a commander that joins late gets it at the next pulse.

| Field | Type | Meaning |
|---|---|---|
| `name` | string | `<robot_name>` |
| `rate` | number | the pulse rate, Hz |
| `sensor-data-provided` | list | the sensor names, the part after `sensor/`, e.g. `["position", "heading", "depth"]` |
| `stamp` | number | UTC epoch seconds |
| `type` | string | `"SensorInfo"` |

<details><summary>Example: sensor_info</summary>

From a run in the simulator (ROS 2 Jazzy, default 1 Hz pulse).

```json
{"name": "lolo_auv_v1", "rate": 1.0, "sensor-data-provided": ["course", "depth", "executing_services", "executing_tasks", "heading", "health", "pitch", "position", "roll", "speed"], "stamp": 1798063406.5212586, "type": "SensorInfo"}
```

</details>

### 3.3 Sensors

Each sensor is its own topic, `sensor/<name>`.

- `waraps_vehicle`'s own sensors (position, heading, course, speed, altitude, depth, roll, pitch, health) go out every pulse while the reading is fresh. A reading older than 10 s is not sent, and neither is a reading that is not a finite number. A sensor that never sent anything is never listed. A sensor that went stale stays in `sensor-data-provided`: the list names every sensor topic the vehicle has opened, fresh or not.
- `executing_tasks` goes out every pulse, and at the next timer step after a change to its rows or to the `tsts-executing` row ([6.4](#64-tst_execution_info)). `executing_services` goes out every pulse.
- A sensor from another program on the vehicle goes out at that program's rate, and is listed at the next pulse after it opens its topic. It stays listed while its program is alive. Its text must be JSON; what the bridge does with it is under "Other programs' sensors" below.
- The bridge looks for new sensor topics once a second, so the first readings of any new sensor topic, `waraps_vehicle`'s included, may never reach the broker.

A vehicle sends each sensor it has in this form:

| Sensor | Payload | SMaRC extension |
|---|---|---|
| `sensor/position` | `{"latitude", "longitude", "altitude", "rostype": "GeoPoint", "type": "GeoPoint"}` (below) | `type` |
| `sensor/heading` | degrees in [0, 360), clockwise from true north, 0 = north, 90 = east, a JSON number | |
| `sensor/course` | course over ground, degrees in [0, 360), clockwise from true north, 0 = north, 90 = east, a JSON number | |
| `sensor/speed` | speed over ground, metres per second, a JSON number | |
| `sensor/altitude` | metres above whatever is directly below the vehicle, positive up, a JSON number (below) | yes |
| `sensor/depth` | metres below the water surface, positive down, a JSON number | yes |
| `sensor/roll`, `sensor/pitch` | degrees, JSON numbers (below) | yes |
| `sensor/health` | `"ready"`, `"waiting"` or `"error"` (below) | yes |
| `sensor/executing_tasks` | the `tasks-executing` rows ([4.4](#44-direct_execution_info)), as a bare JSON list | yes |
| `sensor/executing_services` | names of the services that are on, e.g. `["geofence"]` | yes |

- `sensor/position`: latitude and longitude in WGS84 degrees. `altitude` in metres relative to the water surface, positive up, so negative under water ([3.4](#34-altitude-and-the-water-surface)). `type` is a copy of `rostype` that older SMaRC tools read.
- `sensor/course`: below 0.05 m/s speed over ground the vehicle sends its heading as its course.
- `sensor/speed`: without a ground fix (GPS, or a DVL locked on the bottom), the vehicle sends its best estimate of speed over ground.
- `sensor/altitude`: what is directly below is the sea floor for a vehicle in the water, and the water surface or the ground for one in the air. A vehicle with no sensor that sees below sends no `sensor/altitude`. On a SMaRC vehicle that means nothing publishes `smarc/altitude`, and `waraps_vehicle` then never opens the topic.
- `sensor/roll` is positive when the starboard side is down, `sensor/pitch` positive when the nose is down.
- `sensor/health`: `"ready"` means the vehicle can take tasks. `"waiting"` means it is not fully ready to take tasks yet, such as waiting for RTK or for its position filter (EKF) to converge. `"error"` means something on the vehicle is wrong, such as a thrust-vectoring system offline, a leak, or a sonar malfunctioning. The commander needs only that: the cause is the vehicle's. The officer refuses and cancels tasks on any value but `"ready"`, and when health goes silent ([4.7](#47-vehicle-health-smarc-extension)). A health value outside these three is not sent.

**Other programs' sensors.** Other programs in the vehicle's namespace can add sensors of their own, whose payloads this page does not define. *SMaRC extension.* Each is a ROS string topic (`std_msgs/String`) carrying JSON under `/<robot_name>/waraps/sensor/`. They show up in `sensor-data-provided` and on the broker by themselves. The bridge reads each text and writes it out again. Measured on Humble (Python 3.10.12) and Jazzy (Python 3.12.3) unless marked:

- **Dropped.** Text that is neither JSON nor one of the forms below is dropped, but the sensor stays listed. So is valid JSON with a whole number longer than 4300 digits (Python's default int digit limit). Some text kills the bridge instead ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)).
- **Quotes.** JSON wrapped in one pair of unescaped quotes, such as `"{"a": 1}"`, has its quotes cut. Any other text that starts with `"` or `'` and is not JSON also goes out with its first and last character cut, unchecked: `'abc'` goes out as `abc`, which is not JSON, and a lone `"` or `'` goes out as an empty payload (measured on Jazzy). JSON encoded twice, with escaped quotes (`"{\"a\": 1}"`), is valid JSON and goes out as a JSON string.
- **Python-style text** is converted. Keys that are numbers, `True`, `False` or `None` become strings, and tuples become lists: `{1: (1,2), None: True}` goes out as `{"1": [1, 2], "null": true}`. Any other key, such as a tuple, or a set or bytes value, drops the message.
- **Depth.** Python-style text nested up to 200 levels is converted, and deeper text is dropped (measured with dicts, lists and tuples).
- **Numbers and keys.** A `NaN` or `Infinity` goes out as that bare word, which is not valid JSON. A number too big for a float, such as `1e400`, goes out as `Infinity`. A key that appears twice goes out once, with its last value. A decimal with more digits than a double holds is rounded: `0.12345678901234567890` goes out as `0.12345678901234568` (measured on Jazzy only).

### 3.4 Altitude and the water surface

Position `altitude`, waypoint `altitude`, and the geofence's `ceiling-altitude` and `floor-altitude` are in metres relative to the water surface, positive up, so negative under water.

The water surface is a reference every vehicle can measure: a depth sensor reads it, and so does a drone's height over the sea. GPS height without RTK, the correction that brings GPS to centimetres, is metres off, and not every SMaRC vehicle has RTK. Near sea level the WGS84 ellipsoid height is not 0 either, because the geoid (the mean-sea-level surface heights are measured from) and the ellipsoid differ. To get ellipsoid height, take the water surface as the geoid and add the local geoid height to `altitude`. The surface moves with the tide, so one `altitude` is a different ellipsoid height at high and low water. Tide is the commander's to handle.

## 4. Level 2: tasks

A vehicle has one action server per thing it can do, and different servers can run at the same time. So a vehicle runs one task per action server: a task on another server does not block a new one. The officer does not stop two tasks that both move the vehicle on different servers. What happens then is up to the vehicle's control, so don't start two.

### 4.1 start-task

Sent on `exec/command`.

| Field | Type | Meaning | SMaRC extension |
|---|---|---|---|
| `command` | string | `"start-task"` | |
| `com-uuid` | string | names this command | |
| `task-uuid` | string | names the task | |
| `task.name` | string | a name from `tasks-available` | |
| `task.params` | object | goes to the action server as the goal (below) | |
| `task.description` | string | free text, shown back in the task's row, `""` if left out | yes |
| `execution-unit`, `sender` | string | ignored | |
| `task.meta`, other `task` keys | any | ignored | |

- **`com-uuid` and `task-uuid`.** Every reply to a command carries its `com-uuid`, and every reply and feedback about a task carries its `task-uuid`, except a `query-task` reply to a `null` `task-uuid` ([8](#8-ping-and-query-task-smarc-extension)). Both are any strings. A `com-uuid` is unique per command. A `task-uuid` is unique among the vehicle's executing tasks and the leaves of the running TST, started or not ([6.1](#61-start-tst)). A UUID v4 is recommended for both. A `task-uuid` that is a list or an object can crash the officer ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)).
- **Send ids and `description` as strings.** They are sent back as given, in replies, feedback, rows and `sensor/executing_tasks`. A value that is not a string goes out as the same JSON value re-encoded (measured on Jazzy):
  - `1e2` goes out as `100.0`, `-0` as `0`, and long decimals are rounded. A repeated key in an object id is kept once.
  - A number too big for a float, such as `1e400`, goes out as a bare `Infinity`, which is not JSON.
  - A `NaN` `task-uuid` can never be signalled or queried.
  - Ids that are not strings are compared as values: `1`, `1.0` and `true` are one id, and so are `0`, `-0`, `0.0` and `false`. A `NaN` id matches nothing, so it is never refused as a duplicate.
- **`task.params`** is re-encoded as JSON for the goal: a key that appears twice keeps its last value, and a decimal with more digits than a double holds is rounded. A number too big for a float, such as `1e400`, becomes `Infinity`, and `NaN` and `Infinity` pass on as bare words, which a strict JSON parser in a server refuses.
- **`execution-unit` and `sender`** may be sent on any command, but are not needed: the base topic already says which vehicle the command is for.
- **Task names.** A task's name is the last part of its action server's ROS name, with `_` written as `-`: `/sam0/move_to` is `move-to`. Every action server that sends a server heartbeat through SMaRC's action base offers a task, such as `smarc-wait`.
  - A server drops out of `tasks-available` after 10 s without a server heartbeat, unless one of our executing tasks is on it. The 10 s count as [2.5](#25-clocks-and-limits) says.
  - A server named `custom-task` is reached only through `custom-task` with `action-name` `custom-task`, on `exec/command` and in a TST. In a TST, servers named `seq` and `conc` are reached the same way, since those names mean nodes.
  - Names must be unique on a vehicle: two servers whose names end the same give two rows with one name, and a command goes to the one listed longest.
- **A server that dies mid-goal.** If a server stops or restarts while it runs a goal, the officer does not notice: the task stays executing and the server busy. A stop ([1](#1-words-used-on-this-page)) sends a cancel that never gets an answer the officer acts on, so the task stays until the officer restarts.
- **`custom-task`** runs the task named in `params.action-name`, a name from `tasks-available` such as `move-to`. An `action-name` that is `""`, `false`, `0`, `null` or any other empty JSON value, such as `[]` or `{}`, is refused like a missing one. Its row carries that name. The goal still carries `action-name` among the params. It works as a TST leaf too. *SMaRC extension.*
- **Params.** Each action server defines its own. Its `ros_name` in `tasks-available`, such as `/sam0/move_to`, names it. Its params are described in the package that runs it: in that package's README if it has one, otherwise in its source. From the broker you only get `ros_name`: ask the operator which package runs it, or search the smarc2 repository for the server's name, such as `move_to`. A `params` that is not a JSON object is sent as `{}`. The officer sets no time limit on a task: if a server takes one, it is in its params.
- **`waypoint` and `waypoints`.** A server that takes a position takes `waypoint`, a GeoPoint `{"latitude", "longitude", "altitude"}`, or `waypoints`, a list of them. `altitude` follows [3.4](#34-altitude-and-the-water-surface). Send `altitude`: some servers require it.
- **`speed`.** Each action server defines `speed`.

<details><summary>Example: start-task</summary>

```json
{"command": "start-task", "com-uuid": "c1", "task-uuid": "t1",
 "task": {"name": "move-to", "description": "to the buoy",
          "params": {"waypoint": {"latitude": 58.85, "longitude": 17.67, "altitude": 0.0}, "speed": "standard"}}}
```

</details>

### 4.2 Responses

Sent on `exec/response`.

| Field | Type | Meaning |
|---|---|---|
| `agent-uuid` | string | the vehicle |
| `com-uuid` | string | the command this answers |
| `task-uuid` | string | the task |
| `response` | string | for a task: `running`, `failed` or `finished` |
| `fail-reason` | string | only on `failed`: why |
| `response-to` | string | only on `failed`: the `com-uuid` of the command it is about |

- `response-to` is always the same as `com-uuid` ([4.8](#48-how-to-read-a-failed-response)).
- The replies to `ping`, `query-task` and `signal-unit` are in [5.4](#54-signal-unit-smarc-extension) and [8](#8-ping-and-query-task-smarc-extension).
- An accepted `start-task` gets `running` once.
- When the task ends it gets `finished` or `failed`, with the start's `com-uuid`.
- A refused command gets `failed` with the reason.

### 4.3 Feedback

Sent on `exec/feedback`.

| Field | Type | Meaning | SMaRC extension |
|---|---|---|---|
| `agent-uuid` | string | the vehicle | |
| `com-uuid` | string | the command that started the task | |
| `task-uuid` | string | the task | |
| `status` | string | `starting`, `running`, `paused`, `aborted`, `finished` or `failed` (below) | |
| `feedback` | string | free text: the action server's own feedback, or the officer's words such as `cancelling: $abort` | yes |
| `tst-uuid` | string | TST leaves only: the leaf's TST | yes |

- On `exec/feedback`, a leaf of a TST sent with an empty `tst-uuid` carries that `tst-uuid` as sent: `""`, any number equal to 0, `false`, `[]` or `{}` ([6.1](#61-start-tst)).
- `status` is `starting` until the goal is sent or the task is paused, then `running` or `paused`.
- While a stop waits for the server it is `aborted` or `finished`. At the end it is `finished`, `failed` or `aborted`.
- A task resumed with `$continue` says `running` before its goal is sent again.

Feedback goes out every pulse for each executing task, and also right away when the task starts, pauses, continues, is asked to stop, when the server refuses a cancel (`cancel refused: action still running`), or ends.

- Which stops send the `cancelling` feedback, and on which tasks, is in the stop table ([5.3](#53-stopping)).

<details><summary>Example: a real response and feedback</summary>

From a run in the simulator (ROS 2 Jazzy, default 1 Hz pulse):

On `exec/response`:

```json
{"agent-uuid": "ad912eac-a990-4193-91d3-d80523dd39b6", "com-uuid": "c1", "task-uuid": "t1-04c63a", "response": "running"}
```

On `exec/feedback`:

```json
{"agent-uuid": "ad912eac-a990-4193-91d3-d80523dd39b6", "com-uuid": "c1", "task-uuid": "t1-04c63a", "feedback": "", "status": "starting"}
```

On `exec/response`, for another task (`c1b`, `t1-3cc079`) after an `$abort`:

```json
{"agent-uuid": "ad912eac-a990-4193-91d3-d80523dd39b6", "com-uuid": "c1b", "task-uuid": "t1-3cc079", "response": "failed", "fail-reason": "cancelled: $abort", "response-to": "c1b"}
```

</details>

### 4.4 direct_execution_info

Sent every pulse, and also at the next timer step when a `tasks-executing` row or the TST's row ([6.4](#64-tst_execution_info)) changes. A newly heard server joins `tasks-available` at once, and goes out with the next row change or the next pulse, whichever comes first. A server that goes 10 s without a heartbeat is dropped at a pulse, so its removal goes out with that pulse.

| Field | Type | Meaning |
|---|---|---|
| `name` | string | `<robot_name>` |
| `rate` | number | the pulse rate, Hz |
| `type` | string | `"DirectExecutionInfo"` |
| `stamp` | number | UTC epoch seconds |
| `tasks-available` | list | one row per task the vehicle offers |
| `tasks-executing` | list | one row per executing task |

A `tasks-available` row:

| Field | Type | Meaning | SMaRC extension |
|---|---|---|---|
| `name` | string | the task name | |
| `signals` | list | always `["$abort", "$enough", "$pause", "$continue"]` | |
| `last_seen` | number | seconds on the vehicle's ROS clock | yes |
| `ros_name` | string | the action server's ROS name | yes |

A `tasks-executing` row:

| Field | Type | Meaning | SMaRC extension |
|---|---|---|---|
| `task-uuid` | string | the task | |
| `task-name` | string | the task name | |
| `task-status` | string | `planning`, `running`, `paused`, `aborted` or `enough` (below) | `aborted`, `enough` |
| `task-ttf` | number | time to finish in seconds, `-1` (below) | |
| `description` | string | from the command | yes |
| `tst-uuid` | string | TST leaves only: the leaf's TST | yes |

<details><summary>Example: direct_execution_info</summary>

From a run in the simulator (ROS 2 Jazzy, default 1 Hz pulse), with `tasks-available` shortened to one task.

```json
{"name": "lolo_auv_v1", "rate": 1.0, "type": "DirectExecutionInfo", "stamp": 1798063410.8438013, "tasks-available": [{"name": "sim-check-b", "signals": ["$abort", "$enough", "$pause", "$continue"], "last_seen": 393.016784906, "ros_name": "/lolo_auv_v1/sim_check_b"}], "tasks-executing": [{"task-uuid": "t1-04c63a", "task-name": "smarc-wait", "task-status": "running", "description": "", "task-ttf": -1}]}
```

</details>

- `task-ttf` is left out while `planning`, and `-1` after that, since our action servers give no estimate.
- `task-status` is `planning` until the goal is sent or the task is paused, then `running` or `paused`. Rows are compared at each timer step, so a task's first row can say `planning`, `running`, `paused`, `aborted` or `enough`. A task that ends within its first timer step may never show in `tasks-executing`. A commander must not wait for `planning`.
- A task whose server went away before its goal was sent, on a server not connected yet ([1](#1-words-used-on-this-page)), stays `planning`, with feedback `starting`. The goal is sent once the server comes back.
- **A server not connected yet** ([1](#1-words-used-on-this-page)). A `$pause` or a stop on such a task ends it `failed` ([5.3](#53-stopping)).
- If a connected server goes away, it is not noticed: the goal is sent into nothing, the row says `running`, and the task hangs as when a server dies mid-goal ([4.1](#41-start-task)). A stop then hangs too ([5.3](#53-stopping)). A server drops out after 10 s without a server heartbeat ([2.5](#25-clocks-and-limits)), so this only happens within those 10 s. The exception is a paused task resumed with `$continue` after its server died, whether its goal was held or already cancelled: a server busy with one of our tasks stays listed, so this can happen at any time ([5.2](#52-pause-and-continue)).
- **The row stays while a stop is waiting.** After any stop ([1](#1-words-used-on-this-page)) the row keeps `task-status` `aborted` or `enough` until the action server has answered the cancel. A cancel is a request: the server can take seconds, or refuse. Meanwhile the server is still busy, so a new start on it is refused.
- A TST's leaves are listed like any task, with `tst-uuid`. A single task has no `tst-uuid` key, and neither has a leaf of a TST sent with a `null` `tst-uuid`. An empty `tst-uuid` is sent back as given ([6.1](#61-start-tst)).
- `tst_execution_info` lists the TST itself, until its last response ([6.4](#64-tst_execution_info)). *SMaRC extension.*

### 4.5 A task that runs

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant O as Officer
        participant A as move_to
    end
    C->>O: exec/command start-task, com-uuid c1, task-uuid t1, task move-to + params
    O-->>C: exec/response running, com-uuid c1, task-uuid t1
    O-->>C: exec/feedback starting
    O-->>C: direct_execution_info, row t1 planning (can be skipped)
    O->>A: goal, the task's params as JSON
    O-->>C: direct_execution_info, row t1 running
    loop every pulse
        A-->>O: feedback text
        O-->>C: exec/feedback running, feedback text
    end
    A-->>O: result, succeeded
    O-->>C: exec/feedback finished
    O-->>C: exec/response finished, com-uuid c1, task-uuid t1
    O-->>C: direct_execution_info, row t1 gone
```

If the server refuses or fails the goal, the task has already had its `running`, and ends with `failed` feedback and a `failed` response whose `fail-reason` is the server's own reason. A server built on SMaRC's action base sends `missing reason` when it refuses or fails a goal without giving a reason. When the reason is empty, the fail-reason is `Execution error: action <state>`, where `<state>` is `REJECTED` (the server turned the goal down), `CANCELLED` (the goal was cancelled on the vehicle), `ERROR` (the goal failed), or `DISCONNECTED` (the officer had not connected to the server yet, whether it is up or gone, [4.4](#44-direct_execution_info)).

### 4.6 A task that is refused

The officer checks a `start-task` before it answers. A start it refuses gets no `running`.

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant O as Officer
        participant A as move_to
    end
    Note over O,A: move_to is busy with task t1
    C->>O: exec/command start-task, com-uuid c2, task-uuid t2, task move-to
    O-->>C: exec/feedback failed, task-uuid t2, feedback "task already executing on move-to"
    O-->>C: exec/response failed, task-uuid t2, fail-reason "task already executing on move-to", response-to c2
```

The checks run in this order, and the first that applies is sent:

| Fail-reason | When | Feedback too |
|---|---|---|
| a sentence saying what is wrong, such as `unknown command: <word>` | the command does not parse | no |
| `task-uuid already running` | the vehicle is already executing a task with this `task-uuid` | no |
| `vehicle health status is not ok` | bad health ([1](#1-words-used-on-this-page)) | yes |
| `task not available` | no action server with that name | yes |
| `task already executing on <name>` | that server is busy | yes |

- `task-uuid already running` gets no `failed` feedback, because the executing task has not failed.
- A command that does not parse gets a sentence such as `unknown command: <word>` or `custom-task missing 'action-name' in params`. `<word>` is the `command` value as Python writes it, such as `False` for `false` or `['ping']` for a list. A command that is not a JSON object gets `missing 'command' key`, and so does one that starts with a byte-order mark, with empty ids (measured on Python 3.12). On `srv/command` a byte-order mark gets `a service command needs 'task-uuid' and a 'task' with a 'name'`. A message on `abort` is never read, so one with a byte-order mark still aborts. Some malformed input crashes the officer instead ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)).
- The reply to a command that does not parse has `com-uuid` and `response-to` set to the command's `com-uuid`, or `""` if it had none. Its `task-uuid` is `""` when the command had none.

### 4.7 Vehicle health (SMaRC extension)

Vehicle health is the value `sensor/health` shows. When it leaves `ready`, or has not been heard for 10 s, the next timer step stops every executing task, and a running TST fails. Bad health is a stop: the stop table in [5.3](#53-stopping) says what it does to each task and to the TST.

- In the reason `vehicle health <STATE>`, `<STATE>` is `WAITING` or `ERROR`, or `silent` when health has not been heard for 10 s. `sensor/health` shows the first two in lowercase. A health value outside the three is written as its number, and `sensor/health` is not sent then.
- `sensor/health`'s 10 s staleness limit is `waraps_vehicle`'s own. With a shorter officer limit, such as the DJI bringup's 5 s, `sensor/health` can show `ready` for up to 5 s after the officer has counted health silent.
- Health is checked only while some task is executing, so it cannot end a TST that has no executing leaf ([6.1](#61-start-tst)).

### 4.8 How to read a failed response

One `task-uuid` can get `failed` for five different reasons: a signal for it was refused, a start with that `task-uuid` was refused, a second start of a task still executing was refused as a duplicate, an `exec/command` that does not parse carried that `task-uuid`, or the task has ended as failed or aborted. All five carry the same `task-uuid`, so the `task-uuid` cannot tell them apart. What can is `response-to`, which every `failed` response carries. It is the `com-uuid` of the command that response is about:

- `response-to` is the `com-uuid` of an `exec/command` or `tst/command` that is not a start (a signal, `query-task`, `signal-unit`): that command was refused and changed nothing.
- `response-to` is the `com-uuid` of a start that got no `running`: that start was refused. A task already running under that `task-uuid` keeps running. This also covers a refused start that reuses the `task-uuid` of a task that has ended.
- `fail-reason` `task-uuid already running` refuses a second start of a task that is still executing, even one sent with the first start's `com-uuid`. Likewise a `start-tst` sent again with the same `com-uuid` while its TST runs gets `task already executing on a mission`, with the `tst-uuid` as `task-uuid` and `response-to` the `com-uuid` of a start that got `running`. Send a command again with a new `com-uuid`. A start sent again after the task has ended runs the task again, and so does a `start-tst` sent again after its last response.
- `response-to` is the `com-uuid` of a start that got `running`, and the fail-reason is neither `task-uuid already running` nor `task already executing on a mission`: the task has ended. `fail-reason` says why, e.g. `cancelled: $abort`. For a TST leaf that is the `start-tst`'s `com-uuid`.

A `failed` reply to an `srv/command` may come after the call took effect: a geofence can be enforced though its call failed ([7.3](#73-the-geofence-service)), and a call that got `service did not answer` may still be carried out ([7.4](#74-replies)).

**Match on `response-to`.** A commander that matches on `task-uuid` alone takes a refused `$pause` for a failed task. From the officer, a fail-reason of `task-uuid already running` is always a refused duplicate and never ends a task, even when its `response-to` is the `com-uuid` of a start that got `running`. So is `task already executing on a mission`: it never ends the running TST.

## 5. Signals

### 5.1 signal-task

Sent on `exec/command`.

| Field | Type | Meaning |
|---|---|---|
| `command` | string | `"signal-task"` |
| `com-uuid` | string | names this command |
| `task-uuid` | string | the task to signal |
| `signal` | string | `$pause`, `$continue`, `$abort` or `$enough` |

<details><summary>Example: signal-task</summary>

```json
{"command": "signal-task", "com-uuid": "c3", "task-uuid": "t1", "signal": "$abort"}
```

</details>

| Signal | Reply | Then |
|---|---|---|
| `$pause` | `running` | feedback `paused`, and the goal is cancelled or held ([5.2](#52-pause-and-continue)) |
| `$continue` | `running` | on a paused task, feedback `running` and the same goal sent again ([5.2](#52-pause-and-continue)) |
| `$abort` | `running` | feedback `aborted`, then response `failed` once the server has stopped ([5.3](#53-stopping)) |
| `$enough` | `running` | feedback `finished`, then response `finished` once the server has stopped ([5.3](#53-stopping)) |

The reply carries the signal's `com-uuid` and the task's `task-uuid`.

- `$abort` and `$enough` are stops. What each does to a task already stopping, and to a TST, is in the stop table ([5.3](#53-stopping)). Neither publishes `smarc/abort`.
- `$abort`, `$enough` or `$pause` sent again is accepted again with `running`, and sends its feedback again.
- The officer checks a `signal-task` in this order, and sends the first refusal that applies:
  1. no `task-uuid`: `missing 'task-uuid'`;
  2. a signal that is not `$abort`, `$enough`, `$pause` or `$continue`: `invalid signal`;
  3. a task the vehicle is not executing: `task not in current tasks`;
  4. `$pause` or `$continue` on a task that is stopping, or `$enough` on a task being aborted: `task is stopping`.

### 5.2 Pause and continue

Since a ROS 2 action has no pause, `$pause` cancels the goal and `$continue` sends the same goal, with its original params, again. Whether the vehicle picks up where it left off, for example by skipping the waypoints of a move-path it has already reached, is up to the action server.

- `$pause` before the goal is sent, on a connected server ([1](#1-words-used-on-this-page)), holds the goal: the row and feedback say `paused`, and `$continue` then sends it as normal.
- `$continue` on a task that is `planning` or running is accepted with `running` and changes nothing.
- `$pause` on a task whose server is not connected yet ends it `failed` with `Execution error: action DISCONNECTED` at the next timer step, whether the server is gone or up ([5.3](#53-stopping)), unless a `$continue` comes first.
- `$pause` on a task whose connected server is gone depends on whether the goal was sent:
  - A goal already sent into nothing ([4.4](#44-direct_execution_info)) stays `paused` forever, and a stop then hangs too.
  - A held goal stays `paused`. A stop ends it at the next timer step with `cancelled: <reason>`, or bare `cancelled` after a message on `abort`, and after `$enough` it ends `finished`. A `$continue` sends the goal into nothing, and the task hangs.
- A paused goal that finishes or fails before the cancel arrives ends `finished` or `failed`.
- If the server refuses the pause's cancel, the task stays `paused` while its goal keeps running. `$continue` then makes it `running` again without a new goal.
- After a server has refused one cancel, `$pause` on that task no longer cancels the goal. The task shows `paused` while the goal keeps running.
- **A `$continue` on a task whose goal was sent** does one of three things. Which one depends on the last thing the officer heard from the server about the paused goal:
  - **The goal was cancelled, and a timer step has passed since.** The officer sends the goal again, into nothing if the server has died since. This is the normal case. A goal that finished or failed while paused has already ended the task at that step, so `$continue` then gets `task not in current tasks`.
  - **Feedback.** The last thing heard was feedback, or a refused cancel. That includes a `$continue` that comes before the pause's cancel has gone out at the next timer step, if the server has sent feedback: then no cancel is sent and the goal runs on. The row and feedback say `running`, and no new goal is sent. If a cancel went out and the server then accepts it, the task ends `failed`, with the server's cancel text as fail-reason and feedback, such as `Cancelled on request.`
  - **Anything else.** The server has sent no feedback yet, or none since the pause's cancel went out, or the goal was cancelled, finished or failed less than a timer step ago. The task is stuck: the row says `running`, and the task never ends by itself, even after the server finishes the goal. Once its goal has ended the server is free, but new starts on it are refused as busy until a stop ends the task.
- A server that sends feedback while it winds down after a cancel turns the third case into the second.

### 5.3 Stopping

The task's end comes when the server has stopped. Until then the vehicle may still be moving. The feedback `status` usually stays `aborted` or `finished` when the server stops. It says `finished` when the goal finished first, and `failed` when it failed or when the server was not connected yet (below). The response, and the row leaving `tasks-executing`, say the task has stopped.

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant O as Officer
        participant A as move_to
    end
    Note over O,A: task t1 is running, started by com-uuid c1
    C->>O: exec/command signal-task $abort, com-uuid c3, task-uuid t1
    O->>A: cancel
    O-->>C: exec/feedback aborted, feedback "cancelling: $abort"
    O-->>C: exec/response running, com-uuid c3, task-uuid t1
    O-->>C: direct_execution_info, row t1 aborted
    Note over C,A: the aborted feedback every pulse is left out here
    A-->>O: cancelled
    O-->>C: exec/feedback aborted, feedback "cancelled: $abort"
    O-->>C: exec/response failed, com-uuid c1, task-uuid t1, fail-reason "cancelled: $abort", response-to c1
```

**The stop table.** Read from the code. Each row is one stop ([1](#1-words-used-on-this-page)). The two columns after Stop say what it does to a task that an earlier stop is already stopping.

| Stop | On a task being aborted | On a task stopping as finished | `cancelling` feedback | Publishes `smarc/abort` | A running TST | Cancel again after a refusal |
|---|---|---|---|---|---|---|
| `signal-task` `$abort` | reason becomes `$abort` | turns into an abort, reason `$abort` | `cancelling: $abort` | no | fails with `$abort on <leaf name>` (below) | yes |
| `signal-task` `$enough` | refused with `task is stopping` | reason becomes `$enough` | `cancelling: $enough` | no | goes on (below) | yes |
| `signal-unit` `$abort` | keeps its reason | turns into an abort, reason `$abort` | `cancelling: $abort` | yes | fails with `$abort` | yes |
| `signal-unit` `$enough` | keeps its reason | keeps its reason | `cancelling: $enough` | no | ends `finished` | yes |
| a message on `abort` | keeps its reason | turns into an abort, with no reason | none | yes | fails with `aborted` | yes |
| bad health | keeps its reason | turns into an abort, reason `vehicle health <STATE>` | `cancelling: vehicle health <STATE>` | no | fails with `vehicle health <STATE>` | only with a new reason |
| the TST timeout | keeps its reason | turns into an abort, reason `mission timeout exceeded` | `cancelling: mission timeout exceeded` | no | fails with `mission timeout exceeded` | yes |
| a failed `conc` sibling | only in three edge cases (below) | turns into an abort, reason `<leaf name> failed` (below) | `cancelling: <leaf name> failed` | no | fails once the `conc` has ended ([6.1](#61-start-tst)) | yes (below) |
| `stop-on-first` | only in three edge cases (below) | reason becomes `stop-on-first` (below) | `cancelling: stop-on-first` | no | goes on (below) | yes (below) |
| `$abort` on another leaf of the TST | keeps its reason | turns into an abort, reason `$abort on <leaf name>` | `cancelling: $abort on <leaf name>` | no | fails with `$abort on <leaf name>` | yes |

- **Which tasks.** `signal-task` stops one task. `signal-unit`, a message on `abort` and bad health stop every executing task, single tasks included. The TST timeout stops only the TST's own executing leaves: a single task running beside the TST keeps running. A `conc` stops its own other executing leaves. `$abort` on a leaf stops every other executing leaf of its TST, planning and paused ones included. Bad health acts only while some task is executing ([4.7](#47-vehicle-health-smarc-extension)). With a `null` `tst-uuid`, single tasks count as the TST's leaves for both the timeout and `$abort` ([6.1](#61-start-tst)).
- **The TST column.** `signal-task` `$abort` on a single task leaves the TST alone. "Goes on" means: after `$enough` the leaf counts as finished, and after `stop-on-first` the `conc` counts as finished once its cancelled leaves have ended.
- **The task's end.** The `cancelling: <reason>` feedback goes out at once, then the feedback every pulse with the server's own text. When the server has answered the cancel, the last feedback says `cancelled: <reason>`. A task being aborted ends `failed` with `cancelled: <reason>`, or bare `cancelled` with no reason. A task stopping as finished ends `finished`.
- **Feedback.** A stop whose cell says "keeps its reason" sends no `cancelling` feedback on that task, and neither does a message on `abort`.
- **Turned into an abort.** A task stopping as finished that turns into an abort ends `failed`, like any task being aborted.
- **Three edge cases.** Every other stop that aborts a leaf stops the TST, or that leaf's own `conc`, first. So a task a `conc` cancels is being aborted only in three edge cases: a single task that shares a leaf's `task-uuid`, a leaf that shares its `task-uuid` with a leaf of another `conc` running at the same time, and a leaf of a TST with a `NaN` `tst-uuid` ([6.1](#61-start-tst)). There a failed sibling replaces its reason with `<leaf name> failed` and sends the `cancelling` feedback. `stop-on-first` turns it into a task stopping as finished, so it ends `finished` and the abort is lost.
- **Nested `conc`s.** A `conc` cancels only leaves that no inner `conc` has stopped yet. A leaf that an inner `stop-on-first` already stopped is left alone when an outer `conc` fails or stops on first: it keeps `stop-on-first`, gets no `cancelling` feedback, and gets no new cancel, even after a refusal.
- **The TST's fail-reason.** A TST that already has a fail-reason keeps it ([6.2](#62-responses-and-feedback)). So "fails with" gives the reason only for a TST that has none yet.
- **A TST already stopping.** A failed `conc` sibling, `stop-on-first` and the TST timeout act only on a running TST. Every other stop whose cell says "fails" also turns a TST stopping as finished into a failed one. A TST that is already failing stays failed.
- **The TST's last response** waits until every leaf it stopped has ended, after any stop that stopped the TST or one of its `conc`s. A leaf that refused the cancel ends only by itself, and may end `finished`.
- **After a refusal** the task is `running` again (below), so a later stop treats it as a running task. Bad health sends a new cancel only when its reason text differs from the refused stop's.

**How a stopped goal ends.**

- If the goal finishes before the cancel reaches the server, the task ends `finished`.
- If the server fails the goal while answering the cancel, the task ends `failed` with the server's reason, also when it was stopping as finished.
- If the goal fails, or the server refuses it, before the cancel reaches the server, the task ends `failed` with the server's reason, also when it was stopping as finished.
- If the server refuses the cancel, the feedback says `cancel refused: action still running` and the task goes back to `running`. It stays `paused` when the task was still paused, that is, no stop came after the pause.
- A stop that comes while the pause's cancel still waits sends no cancel of its own. If the server then refuses the pause's cancel, the task goes back to `running` with `cancel refused: action still running`, and the stop is dropped: send it again.

**When the cancel goes out.** A stop's cancel goes out as soon as the stop arrives, except:

- A goal sent but not yet accepted by its server gets the cancel once the server accepts it.
- With no goal in flight, because it was not sent yet, a paused goal was already cancelled, or the goal already ended, no cancel goes out and the task ends at the next timer step.
- While a cancel already waits for its answer, the pause's or an earlier stop's, no second cancel is sent.
- On a task whose cancel was refused, bad health with the same reason as before sends nothing (above).

**A server not connected yet** ([1](#1-words-used-on-this-page)). A `$pause` or any stop on a task whose server is not connected yet ends the task `failed` with `Execution error: action DISCONNECTED`, whether the server is up or gone, also when it was stopping as finished.

- That covers `$abort`, `$enough`, `signal-unit`, a message on `abort`, bad health, a TST cancelling the leaf (a failed `conc` sibling, `stop-on-first`, which then still ends it `failed`, or `$abort` on another leaf), a TST timeout below 0, and usually one of 0.
- With such a timeout the leaves end with `Execution error: action DISCONNECTED`, and the TST with `mission timeout exceeded`. A timeout of 0 fires at the first timer step after the clock moves: if the first step still reads the same clock value, the leaf connects first and ends `cancelled: mission timeout exceeded`.
- A `$continue` that follows a `$pause` before the next timer step undoes it.

**A server that went away.** If a connected server dies mid-goal, or goes away before the goal was sent, it never answers the cancel. The stop hangs, and the task stays until the officer restarts ([4.1](#41-start-task), [4.4](#44-direct_execution_info)). A held goal is the exception: a stop ends it at the next timer step ([5.2](#52-pause-and-continue)).

### 5.4 signal-unit (SMaRC extension)

Sends one signal to every executing task. It is accepted on `exec/command` and on `tst/command`.

| Field | Type | Meaning |
|---|---|---|
| `command` | string | `"signal-unit"` |
| `com-uuid` | string | names this command |
| `signal` | string | `$pause`, `$continue`, `$abort` or `$enough` |

The reply `{"agent-uuid", "com-uuid", "response": "ok"}` comes on `exec/response` or `tst/response` to match. A signal that is not one of the four gets `failed` with `invalid signal` and `task-uuid` `""`.

- `$abort` and `$enough` are stops on every executing task. What each does to a task already stopping, and to a TST, is in the stop table ([5.3](#53-stopping)).
- `$abort` also sends a message on the vehicle's ROS topic `/<robot_name>/smarc/abort`, and the vehicle's own control node decides what that does to the motors. `$enough` does not.
- A leaf that fails while it stops after `$enough`, or refuses the cancel and then fails, sends its own `failed`, but the TST still ends `finished` with no fail-reason. So does a TST whose failed leaf still waits for its [`conc`](#61-start-tst) siblings to stop.
- `$pause` leaves alone a task that is already stopping.

### 5.5 abort (SMaRC extension)

Any message on `<base>/abort` stops every executing task and publishes `smarc/abort`. Its content is not read, and it gets no reply. It is a stop: the stop table in [5.3](#53-stopping) says what it does to each task and to a TST. A task it aborts ends `failed` with bare `cancelled`.

## 6. Level 3: TSTs (SMaRC extension)

A TST is a mission: a tree of tasks. It goes on `tst/command`, and its replies come on `tst/response` and `tst/feedback`.

### 6.1 start-tst

| Field | Type | Meaning |
|---|---|---|
| `command` | string | `"start-tst"` |
| `com-uuid` | string | names this command |
| `tst.name` | string | `seq` or `conc`, the root |
| `tst.tst-uuid` | string | names the TST, required |
| `tst.params.timeout` | number | the mission's time limit in seconds (below) |

- `tst-uuid` must not be empty or `null`. Leaf `task-uuid`s must be unique within the TST, and must not match any executing task. While the TST runs, no single task may take a leaf's `task-uuid`, started or not. The officer checks none of these: what then happens is under "Two leaves with one `task-uuid`" and "A single task with a leaf's `task-uuid`" below. A single task that shares a leaf's `task-uuid` is stopped whenever that leaf's `conc` stops it, even while it is being aborted ([5.3](#53-stopping), read from the code).
- A `NaN` `tst-uuid` breaks the TST's own bookkeeping, because `NaN` never equals itself (read from the code). `$abort` on a leaf neither fails the TST nor stops its siblings at once. When that leaf ends, it counts as a failed leaf ([5.3](#53-stopping)). The TST timeout fails the TST without stopping its leaves. Once the TST stops, its last response goes out at once, while its leaves may still run, and a new `start-tst` is accepted. A leaf aborted this way can still be stopped again by its `conc` ([5.3](#53-stopping)). Send a string.
- A missing `tst-uuid` is read as `""`. A `tst-uuid` that is any number equal to 0 (such as `0`, `0.0` or `-0.0`), `false`, `[]` or `{}` acts as empty too, and is sent back as given. With an empty `tst-uuid`, leaf replies and feedback go on the `exec` topics, and exec feedback carries the `tst-uuid` as sent. A leaf refused at its turn still replies on the `tst` topics.
- A `null` `tst-uuid` makes the TST's leaves look like single tasks:
  - `$abort` on any single task fails the TST and aborts every single task as a sibling, and the TST timeout stops every single task too.
  - The TST's last response waits for every single task to end.
  - Leaf responses and feedback go on the `exec` topics, a leaf refused at its turn included, and leaf feedback and rows have no `tst-uuid` key.
  - The TST's own `running` and last response carry `"task-uuid": null`.
- The timeout is 1800 s if left out, or if `tst.params` is not an object.
- The timeout counts from the TST's acceptance, its `running` response, on the vehicle's ROS clock.
- How the timeout is read:
  - A string holding a number, such as `"600"`, is read as that number.
  - `true` and `false` are read as 1 and 0.
  - A value that cannot be read as a number, `null` included, is refused.
  - A value that reads as plus infinity or not a number, such as `"inf"`, `"nan"`, `1e400` or `"1e400"`, never runs out.
  - A JSON number written as a whole number beyond the largest double, about ±1.8 × 10^308, crashes the officer ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)). The same digits sent as a string read as infinite or minus infinity (measured outside a node on Humble and Jazzy).
  - Less than 0 aborts the TST at the next timer step.
  - 0 aborts it at the first timer step after the vehicle's clock moves.
- When the mission's time runs out, the TST's executing leaves are stopped, and the TST fails. Single tasks keep running, unless the TST was sent with a `null` `tst-uuid` (above). The timeout is a stop: see the stop table ([5.3](#53-stopping)).
- The timeout fires once. A TST that is already stopping no longer times out.
- The timeout keeps counting while leaves are paused.

`tst` itself is the root node. Each node of the tree is one of these:

| Field | Type | On | Meaning |
|---|---|---|---|
| `name` | string | every node | `seq`, `conc`, or a task name |
| `children` | list | `seq`, `conc` | its children |
| `common-params` | object | `seq`, `conc` | params for every leaf below |
| `params.stop-on-first` | boolean | `conc` | the first child to finish ends it |
| `task-uuid` | string | leaf | names the leaf's task |
| `params` | object | leaf | the task's params, as in [4.1](#41-start-task) |
| `description` | string | leaf | free text, shown back in the row |

- A leaf's own `params` win over `common-params`, and an inner `common-params` wins over an outer one. The merge is one level deep: a leaf's `waypoint` replaces the whole inherited `waypoint`. A `common-params` or `params` that is not an object is ignored.
- For `stop-on-first`, only JSON `true` counts.
- A `seq`'s `params`, and a `conc`'s `params` other than `stop-on-first`, are ignored and not passed to the leaves. On the root, `params.timeout` is read as well.
- A leaf's `description` is `""` if left out.
- **Two leaves with one `task-uuid`** (read from the code). The officer tracks only the later of the two in the tree. When the earlier one finishes, the later one counts as done without running. If it fails, the TST fails as usual. After a finish, a `seq` starts nothing more: the TST has no executing leaf, yet still counts as running. It ends only at its timeout, on `signal-unit` `$abort` or `$enough`, or on a message on `abort`. Bad health does not end it ([4.7](#47-vehicle-health-smarc-extension)). Until then every `start-tst` that passes the checks before it in the refusal table (below) gets `task already executing on a mission`. A `conc` can hang the same way. While both execute, a `conc` cancelling one stops both, and signals and `query-task` reach whichever was added first.
- **A single task with a leaf's `task-uuid`** (read from the code). The officer then mixes the two up:
  - When the single task finishes, the leaf counts as done. A leaf not started yet then never runs.
  - Whichever of the two ends second counts as the leaf ending again. A `seq` then starts or skips its next child once more, so two of its leaves can run at once, and the TST can be decided `finished` while its last leaf still runs. `tst_execution_info` shows it `enough` meanwhile.
  - When the single task fails, the TST fails with `<the single task's name>: <reason>`. Nothing cancels the leaf that is running, and the TST's last response waits for it.
  - While both are executing, signals and `query-task` reach whichever was added first.
- A leaf `task-uuid` that is a list or an object, or a tree nested too deep, crashes the officer ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)).

Inside, `seq` and `conc` nest. Measured outside a node, the lowest limit is 165 levels, on Humble; inside the officer it is a little lower, so stay well under that ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)). Every other node is a leaf: a task with a `name`, a `task-uuid`, and optionally `params` and a `description`.

- **`seq`** runs its children one after the other. A child that does not finish fails the `seq`, because the next step assumed this one worked.
- **`conc`** starts its children together and finishes when all have finished.
  - A child that fails cancels the others, and the `conc` fails.
  - With `stop-on-first`, the first child to finish cancels the others, and they count as finished.
  - What each cancel does to a leaf already stopping is in the stop table ([5.3](#53-stopping)).
  - With `stop-on-first`, a leaf that fails while it is being cancelled still counts as finished for the `conc`, though its own response is `failed`. It becomes the TST's first failure, so a later TST fail-reason names it ([6.2](#62-responses-and-feedback)).
  - Either way the `conc` waits until every cancelled leaf has ended. A refusal is an answer, but the leaf has not ended.

The whole TST is refused when any check below fails, because half a mission is not what the operator planned. Only one TST runs at a time: a second one that passes the checks before it in the table below is refused with `task already executing on a mission` until the first has sent its last response.

A refused `start-tst` gets only a `failed` response on `tst/response`, with no feedback. Its `task-uuid` is the `tst-uuid`, or `""` when the command was refused before its `tst` was read.

The checks run in this order, and the first that applies is sent:

| Fail-reason | When |
|---|---|
| `missing 'command' key`, `unknown command: <word>` | the command word is missing or unknown ([4.6](#46-a-task-that-is-refused)) |
| `missing 'tst'` | no `tst` object |
| `tst root must be seq or conc` | the root's `name` is not `seq` or `conc` |
| `mission timeout should be a number of seconds` | `params.timeout` cannot be read as a number (above) |
| `<seq or conc> without a 'children' list`, `empty seq or conc in mission`, `malformed task in mission`, `custom-task missing 'action-name' in params` | a bad node in the tree (below) |
| `task already executing on a mission` | a TST is already running |
| `task not available`, `task already executing on <name>` | a leaf's task is missing or busy |
| `vehicle health status is not ok` | bad health ([1](#1-words-used-on-this-page)) |
| `<leaf name> would run twice at once` | two leaves that start when the TST starts use one server (below) |

- The nodes are checked one by one in tree order, and the first bad node decides the fail-reason:
  - a `seq` or `conc` without a `children` list, or with an empty one;
  - `malformed task in mission`: a node that is not an object or has no `name`, a leaf without a `task-uuid`, or `children` on a leaf;
  - a `custom-task` leaf without `action-name` in its own `params`. `common-params` does not count.
- The missing-or-busy checks on the leaves also run in tree order.
- Leaves that start together later in the TST, and use one server, are not refused up front: the second gets `task already executing on <name>` at its turn ([6.2](#62-responses-and-feedback)).

<details><summary>Example: start-tst</summary>

```json
{"command": "start-tst", "com-uuid": "c5",
 "tst": {"name": "seq", "tst-uuid": "m1", "params": {"timeout": 600},
         "common-params": {"speed": "standard"},
         "children": [
           {"name": "move-to", "task-uuid": "l1", "params": {"waypoint": {"latitude": 58.85, "longitude": 17.67, "altitude": 0.0}}},
           {"name": "conc", "params": {"stop-on-first": true}, "children": [
             {"name": "move-path", "task-uuid": "l2", "params": {"waypoints": [{"latitude": 58.85, "longitude": 17.67, "altitude": 0.0}, {"latitude": 58.86, "longitude": 17.68, "altitude": 0.0}]}},
             {"name": "smarc-wait", "task-uuid": "l3", "params": {"timeout": 120}}
           ]}
         ]}}
```

</details>

### 6.2 Responses and feedback

They have the same fields as a task's ([4.2](#42-responses), [4.3](#43-feedback)), on the TST topics.

- The TST gets `running` on `tst/response`, with `task-uuid` set to the `tst-uuid`.
- Each leaf that starts gets its own `running` and `finished` or `failed` on `tst/response`, and its feedback on `tst/feedback`, which also carries `tst-uuid`. With an empty `tst-uuid` they go on the `exec` topics instead ([6.1](#61-start-tst)). All of them carry the `start-tst`'s `com-uuid`, so a failed leaf's `response-to` is that `com-uuid` too.
- When the whole TST is over, it gets a last `finished` or `failed` on its `tst-uuid`. The `fail-reason` is fixed once, by whichever comes first. One is the first leaf that failed before the TST began stopping, as `<leaf name>: <reason>`, where `<leaf name>` is the leaf's task name (the `action-name` for a `custom-task`). The other is the first stop that failed the TST ([5.3](#53-stopping)): `$abort on <leaf name>`, `$abort`, `aborted`, `vehicle health <STATE>` (`WAITING`, `ERROR`, `silent`, or a number, [4.7](#47-vehicle-health-smarc-extension)), or `mission timeout exceeded`.
- A leaf that cannot start when its turn comes (its server is no longer in `tasks-available`, or is busy) gets `failed` feedback and response, and counts as a failed leaf. A server that died less than 10 s ago is still listed: on a connected server the goal goes into nothing, and on one not connected yet the leaf stays `planning` ([4.4](#44-direct_execution_info)).
- Leaves show up as rows in `tasks-executing` like any task, with `tst-uuid` ([4.4](#44-direct_execution_info)). The TST itself is a row in `tst_execution_info` ([6.4](#64-tst_execution_info)).
- A leaf that never starts, because the TST or its `conc` stopped first, gets no response and no feedback. When only its `conc` stopped, the TST goes on and can still end `finished`.

A two-leaf `seq` that runs to the end:

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant O as Officer
        participant A1 as move_to
        participant A2 as move_path
    end
    C->>O: tst/command start-tst, com-uuid c10, tst-uuid m2, seq [k1 move-to, k2 move-path]
    O-->>C: tst/response running, task-uuid m2
    O-->>C: tst/response running, task-uuid k1
    O-->>C: tst/feedback starting, task-uuid k1, tst-uuid m2
    O->>A1: goal
    A1-->>O: result, succeeded
    O-->>C: tst/feedback finished, task-uuid k1
    O-->>C: tst/response finished, task-uuid k1
    O-->>C: tst/response running, task-uuid k2
    Note over C,A2: each leaf's pulse feedback, k2's feedback and the execution infos are left out here
    O->>A2: goal
    A2-->>O: result, succeeded
    O-->>C: tst/response finished, task-uuid k2
    O-->>C: tst/response finished, task-uuid m2
```

### 6.3 Signals in a TST

A leaf is signalled like a single task: `signal-task` on `exec/command` with the leaf's `task-uuid`, and the reply comes on `exec/response`. A `signal-task` sent on `tst/command` is refused with `unknown command: signal-task`.

- **`$enough` on a leaf** counts as the leaf finishing. Its `seq` goes on to the next child.
- **`$abort` on a leaf** fails the whole TST at once: no more leaves start, and every other executing leaf of the TST is stopped ([5.3](#53-stopping)). The TST's `failed` comes once every leaf has ended.

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant O as Officer
        participant A2 as move_path
        participant A3 as smarc_wait
    end
    Note over O,A3: conc [l2 move-path, l3 smarc-wait] is running in mission m1
    C->>O: exec/command signal-task $abort, com-uuid c6, task-uuid l2
    O->>A3: cancel
    O-->>C: tst/feedback aborted, task-uuid l3, "cancelling: $abort on move-path"
    O->>A2: cancel
    O-->>C: tst/feedback aborted, task-uuid l2, "cancelling: $abort"
    O-->>C: exec/response running, com-uuid c6, task-uuid l2
    A2-->>O: cancelled
    O-->>C: tst/response failed, task-uuid l2, fail-reason "cancelled: $abort"
    A3-->>O: cancelled
    O-->>C: tst/response failed, task-uuid l3, fail-reason "cancelled: $abort on move-path"
    Note over C,A3: each leaf's last feedback, aborted with cancelled: ..., is left out here
    O-->>C: tst/response failed, task-uuid m1, fail-reason "$abort on move-path"
```

`signal-unit` on `tst/command` works as on `exec/command` ([5.4](#54-signal-unit-smarc-extension)).

### 6.4 tst_execution_info

Sent with `direct_execution_info`: every pulse, and at the next timer step when a `tasks-executing` row or the TST's row changes.

| Field | Type | Meaning |
|---|---|---|
| `name` | string | `<robot_name>` |
| `rate` | number | the pulse rate, Hz |
| `type` | string | `"TSTExecutionInfo"` |
| `stamp` | number | UTC epoch seconds |
| `tsts-executing` | list | a row for the TST, while one runs (below) |

A `tsts-executing` row:

| Field | Type | Meaning |
|---|---|---|
| `tst-uuid` | string | the TST |
| `tst-status` | string | `running`, `aborted` or `enough` (below) |

- The list holds at most one row, since only one TST runs at a time. The row is there from the TST's `running` response until its last response. Rows are compared at each timer step, so a TST that ends within its first timer step may never show.
- `tst-status` is `running` while the TST can still start leaves. Once the TST has stopped and waits for its leaves, it is `aborted` if the TST will end `failed`, and `enough` if it will end `finished`. A TST that turns failed while it stops goes from `enough` to `aborted` ([5.3](#53-stopping)).
- After a leaf fails, the row stays `running` while its `conc` cancels the other leaves, and goes away with the TST's last response. It does not turn `aborted` for the failure itself; another stop in the meantime (the timeout, `$abort` on another leaf, bad health) can still make it `aborted`.
- The TST's leaves are not listed here. They are rows in `direct_execution_info`, with `tst-uuid` ([4.4](#44-direct_execution_info)).
- The `tst-uuid` is sent back as given, `null` included.

## 7. Services (SMaRC extension)

### 7.1 Why a service

Some things a vehicle does take one call and then run apart from any task, such as setting a geofence, the vehicle's safe operating area. Our vehicles do those with a service, and offer no geofence tasks. A service:

- **Runs apart from tasks and TSTs.** `signal-unit`, a message on `abort`, or bad vehicle health stops tasks and TSTs, and leaves services alone, so the geofence stays on.
- **Is a ROS service of its own**, a call-and-reply interface inside the vehicle. Any program on the vehicle can call it, and it keeps running when the officer stops.
- **Has no signals.** One call with JSON, one reply. After that, `services-executing` in `srv_execution_info` says whether it is still doing something.

### 7.2 Topics and messages

| Topic | Message |
|---|---|
| `srv/command` | the call, fields below |
| `srv/response` | one response per call, with the fields of [4.2](#42-responses) |
| `srv/feedback` | each time the service sends feedback, fields below |
| `srv_execution_info` | every pulse, fields below |
| `sensor/executing_services` | the names in `services-executing` |

A service's name is the last part of its ROS name, with `_` written as `-`: `/sam0/smarc/srv/geofence` is `geofence`. Service names must be unique on a vehicle: a call goes to the one listed longest. Its params are described in the package that runs it, as for an action server. The geofence's are in [7.3](#73-the-geofence-service).

`srv/command`: a `command` key, if sent, is ignored.

| Field | Type | Meaning |
|---|---|---|
| `com-uuid` | string | names this call |
| `task-uuid` | string | names the call for its reply and feedback |
| `task.name` | string | the service name |
| `task.params` | object | the service's params |

- `task.params` is re-encoded as JSON for the call, as for a task's params ([4.1](#41-start-task)).
- `task.params` is `{}` if left out. One that is not an object is refused.
- A `task-uuid` that is not a string crashes the officer when the named service is in `services-available` ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)).
- When the named service is not listed, the call is refused with `service not available`. Malformed commands and non-object params are refused first, with their own reasons.

`srv/feedback`:

| Field | Type | Meaning |
|---|---|---|
| `agent-uuid` | string | the vehicle |
| `task-uuid` | string | the call it is about (below) |
| `name` | string | the service name |
| `feedback` | string | the service's text |

`srv/feedback`'s `task-uuid` is the call being answered when the service sends feedback while answering it, otherwise the last accepted call's, and `""` before any. After a service's code has raised an error or returned the wrong kind of answer, later `srv/feedback` carries the `task-uuid` of the call that caused it.

`srv_execution_info`:

| Field | Type | Meaning |
|---|---|---|
| `name` | string | `<robot_name>` |
| `rate` | number | the pulse rate, Hz |
| `type` | string | `"ServiceExecutionInfo"` |
| `stamp` | number | UTC epoch seconds |
| `services-available` | list | rows `{"name", "last_seen", "ros_name"}`, one per service that sends a server heartbeat |
| `services-executing` | list | rows of the same shape, one per service that is on |

- `last_seen` is seconds on the vehicle's ROS clock.
- A service drops out of `services-available` after 10 s without a server heartbeat ([2.5](#25-clocks-and-limits)).

<details><summary>Example: srv_execution_info</summary>

From a run in the simulator (ROS 2 Jazzy, default 1 Hz pulse).

```json
{"name": "lolo_auv_v1", "rate": 1.0, "type": "ServiceExecutionInfo", "stamp": 1798063406.521783, "services-available": [{"name": "geofence", "last_seen": 388.030675963, "ros_name": "/lolo_auv_v1/smarc/srv/geofence"}], "services-executing": []}
```

</details>

### 7.3 The geofence service

| Param | Type | Meaning |
|---|---|---|
| `waypoints` | list | at least 3 `{latitude, longitude}` points, a polygon to add |
| `stay-inside` | boolean | `true` (the default) makes the polygon a fence to stay inside |
| `ceiling-altitude`, `floor-altitude` | number | required with `waypoints`, following [3.4](#34-altitude-and-the-water-surface) |
| `reset-geofence` | boolean | `true` drops the fences and the altitude limits |
| `reset-islands` | boolean | `true` drops the islands |

A call needs `waypoints` or a reset. The resets run first, then the polygon is added, so one call can replace the fence. `{"reset-geofence": true, "reset-islands": true}` turns it off.

- The service sets the area. The vehicle's own control decides what to do outside it.
- `stay-inside` `false` makes the polygon an island to stay out of. An island is a no-go zone.
- A ceiling at or below the floor means no altitude limits.
- A `NaN` ceiling or floor turns that limit off without a word. `Infinity` as ceiling or `-Infinity` as floor means no such limit, and the other way round turns both limits off.
- A ceiling, floor, waypoint latitude or waypoint longitude that is a whole number beyond the largest double, about ±1.8 × 10^308, either sign, makes the service's code raise an error, so every later call is refused until the service restarts ([7.4](#74-replies)). The float error was measured on Humble and Jazzy; the rest is read from the code.
- **Waypoints outside the map.** The geofence turns each waypoint into map coordinates after it has stored the new fence.
  - Measured on the coordinate conversion alone, on ROS 2 Jazzy (Python 3.12), with no UTM frame on the vehicle ([1](#1-words-used-on-this-page)). A latitude outside -80 to 84, a longitude outside -180 to 180, or an infinite one raises an error. A `NaN` longitude raises another. A `NaN` latitude crashes the program.
  - Read from the code: the call that hit the error gets `failed`, yet its fence is already enforced, and it does not put the geofence in `services-executing`. The service then refuses every later call until it restarts. The fence's timer that sends the polygons every 5 s hits the same error. The error is not caught, so the geofence program exits.
  - A call with a `NaN` latitude gets no `failed` from the service, since the geofence program is gone. It gets `service not available` or, after 5 s, `service did not answer`.
  - Either way, once the program has exited no geofence is enforced and its status stops. It leaves `services-available` 10 s plus a pulse later, and an earlier fence stays in `services-executing` until then.
  - With a UTM frame on the vehicle, a point far from its zone: not checked.
- A second polygon adds to the ones already set.
- With islands and no fence, the vehicle is outside everywhere.
- The last call with `waypoints` sets the ceiling and floor, an island's call too.
- A waypoint's `altitude` and unknown keys are ignored.

<details><summary>Example: set a geofence</summary>

```json
{"com-uuid": "c7", "task-uuid": "s1",
 "task": {"name": "geofence",
          "params": {"waypoints": [{"latitude": 58.840, "longitude": 17.651}, {"latitude": 58.841, "longitude": 17.653}, {"latitude": 58.839, "longitude": 17.654}],
                     "ceiling-altitude": 0.0, "floor-altitude": -20.0}}}
```

</details>

### 7.4 Replies

- **`finished`** means the service accepted the call. It may keep doing something after that: then it is in `services-executing`. A service is listed there while the service says it is still on (it repeats that once a second), and for up to 10 s plus one pulse after it stops saying so ([2.5](#25-clocks-and-limits)).
- **`failed`** carries the service's own reason, or one of the officer's: `service not available`, `service is busy`, `service is not ready`, `service did not answer` (after 5 s), or a sentence saying what is wrong with the command.
  - `service is busy` comes when a call to the same service is still waiting for its answer. `service is not ready` comes when the officer cannot find the service as the call goes out. `service not available` comes when the service is not listed, or vanishes during the call.
  - A service that refuses without a reason sends `missing reason`.
  - A ROS call that fails on the vehicle gives that error's own text, and one that comes back empty gives `The service call came back without a response.`
  - When the service's code raises an error, that call's fail-reason names the error. When the code returns the wrong kind of answer, the fail-reason says so.
  - With that `failed`, the call also gets an `srv/feedback` with its own `task-uuid` saying `A callback of this service failed earlier. Fix it and restart the service.` The two come on different topics, so they can arrive in either order ([2.4](#24-delivery)).
  - After either, every call is refused with `A callback of this service failed earlier. Fix it and restart the service.` until the service restarts.
  - A call that is not a JSON object gets `a service command needs 'task-uuid' and a 'task' with a 'name'`. Some malformed input crashes the officer instead ([2.7](#27-inputs-that-crash-the-officer-or-the-bridge)).
- **Services are not gated on vehicle health**, since anything on the vehicle can call them directly anyway.

```mermaid
sequenceDiagram
    participant C as Commander
    participant B as MQTT broker
    participant Br as Bridge
    box rgb(235, 242, 250) Vehicle
        participant O as Officer
        participant S as Service geofence
    end
    S-->>O: server heartbeat, 1 Hz
    O-->>C: srv_execution_info, services-available [geofence]
    C->>O: srv/command, com-uuid c7, task-uuid s1, task geofence + waypoints, ceiling, floor
    O->>S: call, task_uuid s1 + params as JSON
    S-->>O: feedback "on, 3 points in 1 fences and 0 islands"
    O-->>C: srv/feedback, task-uuid s1, name geofence, "on, 3 points in 1 fences and 0 islands"
    S-->>O: accepted
    O-->>C: srv/response finished, task-uuid s1
    S-->>O: running heartbeat, 1 Hz
    O-->>C: srv_execution_info, services-executing [geofence]
```

On the vehicle, a service is built on SMaRC's action base ([1](#1-words-used-on-this-page)). It heartbeats its name, takes a `task_uuid` and the params, answers accepted or refused with a reason, and, while it is running, also publishes its name on a running heartbeat. The two packages' READMEs, [Python](../behaviours/smarc/smarc_action_base/README.md) and [C++](../behaviours/smarc/smarc_action_base_cpp/README.md), show how to write one.

## 8. ping and query-task (SMaRC extension)

Both go on `exec/command` and are answered on `exec/response`.

| Field | Type | Meaning |
|---|---|---|
| `command` | string | `"ping"` or `"query-task"` |
| `com-uuid` | string | names this command |
| `task-uuid` | string | `query-task` only: the task to ask about |

The reply is `{"agent-uuid", "com-uuid", "response"}`, plus `task-uuid` for `query-task`.

- `{"command": "ping", "com-uuid": "c8"}` gets `"response": "pong"`.
- `{"command": "query-task", "com-uuid": "c9", "task-uuid": "t1"}` gets the task's state in the words its feedback uses, e.g. `"running"`, and the `task-uuid`. A task the vehicle is not executing gets `"task not found"`: an ended task, an unknown one, and a `tst-uuid` alike, unless an executing task has that same id. A `query-task` without a `task-uuid` gets `failed` with `missing 'task-uuid'`. One with `"task-uuid": null` gets the state of a task started with a `null` `task-uuid`, or `"task not found"`. Either way the reply has no `task-uuid`.

## 9. If you already speak WARA-PS 1.1.2

This is the only section that compares with WARA-PS 1.1.2. It lists what we add, what we change, and what we chose where WARA-PS 1.1.2 says nothing (`not covered` below). WARA-PS allows extra keys, but a commander still needs to know about them. The WARA-PS files are [declarations](https://waraps.org/asyncapi/1.1.2/waraps-api-declarations.json), [tasks](https://waraps.org/asyncapi/1.1.2/waraps-api-tasks.json) and [sensors](https://waraps.org/asyncapi/1.1.2/waraps-api-sensors.json).

WARA-PS 1.1.2's overview puts responses and feedback on `exec/command`, while its channel list has `exec/response` and `exec/feedback`. We follow the channel list.

WARA-PS 1.1.2's tasks examples give a response a `com-uuid` of its own, while its `com-uuid` description and its swarm file make it the `com-uuid` of the command answered. We follow the description: a response carries the command's `com-uuid`, and `response-to` on `failed` is that same `com-uuid`.

| | WARA-PS 1.1.2 | SMaRC |
|---|---|---|
| Broker | production `broker.waraps.org:8883`, development `localhost` (below) | `20.240.40.232:1884` or a local broker (below) |
| MQTT QoS of `exec` topics | 1 | 0 (below) |
| `agent-uuid` | reused between sessions | new at every start (below) |
| Sensor payloads | `application/json` | can be text that is not JSON (below) |
| `com-uuid`, `task-uuid` | UUID v4 | any string, UUID v4 recommended |
| `task-uuid` reuse | unique for each sent task | may be reused once the task has ended |
| Heartbeat `levels` | not covered | change at run time (below) |
| First part of the base topic | the organization | the project, `<context>` |
| Agent name | one name for the topic and `name` | topic `<user>_<robot_name>`, `name` `<robot_name>` |
| `failed` on a running task's `task-uuid` | the task has ended | can also be a refused signal or start (below) |
| `exec/response` | `response` is `running`, `failed` or `finished`, with a `task-uuid` | more words (below) |
| `sensor_info` after the sensors change | at once | at the next pulse |
| `sensor-data-provided` names | from a fixed list | also names outside it (below) |
| Sensors | position, speed, heading, course, waypoints, `battery_status`, `energy_level` and others | position, heading, course, speed, and more (below) |
| Heading and course range and reference | not covered | [0, 360) from true north (below) |
| Course of a stopped vehicle | not covered | its heading (below 0.05 m/s speed over ground) |
| Speed without a ground fix | not covered | best estimate (below) |
| Feedback timing | at each change | also every pulse while the task is executing |
| Tasks at once | one per agent | one per action server |
| Task names | a fixed list | action server names, any |
| Task params | fixed per task, such as `waypoint` and `speed` required for `move-to` | each action server's own ([4.1](#41-start-task)) |
| `tasks-available` row | `name`, `signals` | plus `last_seen`, `ros_name` |
| `execution-unit`, `sender` | required (below) | ignored on every command |
| Empty ids | UUID v4 everywhere | `""` in some replies (below) |
| A cancel | `$abort` and `$enough` end the task at once | a server can refuse the cancel (below) |
| `custom-task`, `description` | none | ours |
| Bad vehicle health | not covered | every executing task is aborted |
| `$pause` / `$continue` | pause and resume | cancel the goal / send the same goal again (below) |
| Reply to an accepted `$abort` / `$enough` | `failed` / `finished` at once, on the signal's `com-uuid` | `running` on the signal's `com-uuid`, then the end on the start's (below) |
| End after an accepted `$abort` / `$enough` | `failed` / `finished` | usually the same, with exceptions (below) |
| Row of a task that is stopping | removed | kept, `task-status` `aborted` or `enough` |
| Fail-reasons | any string (below) | our own sentences (below) |
| Refused `start-task` | response `running` and feedback `starting`, then `failed` | response and feedback `failed` only (below) |
| Feedback while a stop waits | one `aborted` or `finished` feedback | `aborted` or `finished` every pulse (below) |
| Response `running` to a start | on arrival, at planning, at running | once, when accepted |
| Feedback fields | `status` | `status` plus free-text `feedback` (below) |
| `com-uuid` on feedback after a signal | not covered | the start's `com-uuid` (below) |
| Feedback status values | includes `planning` | never `planning` (below) |
| `tst-uuid` on `exec/feedback` | none | the empty `tst-uuid` as sent, on the leaves of a TST sent with one |
| `tasks-executing` row | `task-uuid`, `task-name`, `task-status`, `task-ttf` | plus `description`, and `tst-uuid` on a TST's leaves |
| `task-ttf` of a running task | an estimate, or `-1` without a natural end | always `-1` |
| `direct_execution_info` after a `tasks-executing` change | at once | at the next timer step (below) |
| `direct_execution_info` after `tasks-available` changes | at once | at the next row change or pulse (below) |
| `altitude` in position and in waypoints | above the WGS84 ellipsoid | relative to the water surface, positive up |
| Geofence | tasks `set-geofence`, `reset-geofence`, `add-no-go-zone`, `reset-no-go-zones` with `area` | the geofence service (below) |
| Position type key | `rostype` | `rostype` and `type` |
| Level 3 | named as level `tst execution`, with no messages | TSTs, with `tst_execution_info` listing the TST until its last response |
| Services, `signal-unit`, `ping`, `query-task`, `abort` | none | ours |

- **Broker.** WARA-PS 1.1.2's production broker needs a TLS client certificate; its development broker is on `localhost` port 1883 or 1882. Most shipped bringups use `20.240.40.232:1884` or a local broker, plain MQTT, with no TLS and no account ([2.8](#28-bridges)).
- **MQTT QoS.** With QoS 0 a message can be lost ([2.4](#24-delivery)).
- **`agent-uuid`.** A bringup can set `agent_uuid` to any string, which then stays the same ([3.1](#31-heartbeat)).
- **Sensor payloads.** Another program's sensor can send a `NaN` or `Infinity` as a bare word, or quote-wrapped text with its quotes cut ([3.3](#33-sensors)).
- **Heartbeat `levels`.** The execution levels drop when the officer is silent ([2.6](#26-finding-vehicles)).
- **`failed` on a running task's `task-uuid`.** Read `response-to`, and treat `task-uuid already running` as a refused duplicate ([4.8](#48-how-to-read-a-failed-response)).
- **`exec/response`.** `response` can also be `pong`, `ok`, `task not found` and the feedback words. The `ping` and `signal-unit` replies carry no `task-uuid`, and neither does a `query-task` reply to `"task-uuid": null`.
- **`sensor-data-provided` names and sensors.** Ours add `altitude`, `depth`, `roll`, `pitch`, `health`, `executing_tasks` and `executing_services`, and sensors other programs add, whose payloads this page does not define. `sensor-data-provided` lists them too, though WARA-PS 1.1.2's list of names has none of them.
- **Heading and course range and reference.** WARA-PS 1.1.2 gives degrees from north with no range and no reference. Ours are in [0, 360), so one direction has one number (west is 270, never -90), and from true north, so two vehicles agree wherever they are, also across UTM zones ([3.3](#33-sensors)).
- **Course of a stopped vehicle.** A stopped vehicle has no direction of travel, so below 0.05 m/s speed over ground it sends its heading as its course ([3.3](#33-sensors)).
- **Speed without a ground fix.** The vehicle sends its best estimate of speed over ground ([3.3](#33-sensors)).
- **`execution-unit`, `sender`.** WARA-PS 1.1.2 requires both on `start-task`, and `sender` on `signal-task`. Ours may leave them out.
- **Empty ids.** `agent-uuid` is `""` before the officer hears the first heartbeat. `com-uuid`, `task-uuid` and `response-to` are `""` on a command that does not parse and had none. `task-uuid` is also `""` on a `start-tst` refused before its `tst` was read, even when the `tst` holds a `tst-uuid` ([6.1](#61-start-tst)).
- **A cancel.** A server that refuses the cancel keeps the task alive through `$abort`, `$enough` or `$pause` ([5.3](#53-stopping)). A server that died mid-goal never answers the cancel, and the task stays until the officer restarts ([4.1](#41-start-task)).
- **`$pause` / `$continue`.** A `$continue` can leave the task stuck as `running` until a stop ([5.2](#52-pause-and-continue)).
- **Reply to an accepted `$abort` / `$enough`.** The signal gets `running` at once. The task's `finished` or `failed` comes when the server has stopped, carrying the `com-uuid` of the command that started the task, and on `failed` the same `response-to`. A commander waiting for an end on the signal's `com-uuid` waits forever: match the end on the start's `com-uuid` (its `response-to` on `failed`), as in [4.8](#48-how-to-read-a-failed-response).
- **End after an accepted `$abort` / `$enough`.**
  - `$abort` ends `finished` when the goal finishes before the cancel reaches the server, or when the server refuses the cancel and the goal then finishes ([5.3](#53-stopping)).
  - `$enough` ends `failed` when the goal fails or is refused before the cancel reaches the server, when the server fails the goal while answering the cancel, or refuses the cancel and then fails the goal, or when its server is not connected yet ([5.3](#53-stopping)).
  - `$enough` also ends `failed` when a later stop turns it into an abort: `$abort` on it or on another leaf of the same TST, `signal-unit` `$abort`, a message on `abort`, bad health, the TST timeout, or a failed `conc` sibling (the stop table in [5.3](#53-stopping)).
- **Fail-reasons.** WARA-PS 1.1.2's state machine uses `Cannot handle command`, `Malformed command`, `Plan failure` and `Execution error`. Ours say what went wrong in our own words ([4.5](#45-a-task-that-runs), [4.6](#46-a-task-that-is-refused), [6.1](#61-start-tst), [7.4](#74-replies)). `Execution error: action <state>` comes only when a server gave no reason, or the officer had not connected to it yet ([4.4](#44-direct_execution_info)).
- **Refused `start-task`.** The officer refuses it before it answers. A duplicate `task-uuid` or a command that does not parse gets no feedback either ([4.6](#46-a-task-that-is-refused)).
- **Feedback while a stop waits.** In WARA-PS 1.1.2 the task has ended with that feedback. Ours repeats it every pulse until the server has stopped ([5.3](#53-stopping)).
- **Feedback fields.** Ours adds a free-text `feedback` key: the server's own text or the officer's words ([4.3](#43-feedback)).
- **`com-uuid` on feedback after a signal.** Feedback is about the task, so it always carries the `com-uuid` of the command that started it, also after `$pause`, `$continue` or a stop. The signal's `com-uuid` is only on the signal's own reply ([5.1](#51-signal-task)).
- **Feedback status values.** Our feedback never says `planning`: it says `starting` until the goal is sent ([4.3](#43-feedback)).
- **`direct_execution_info` after a `tasks-executing` change.** WARA-PS 1.1.2 sends it at once when an executing task is added, removed or changes status. Ours compares rows at timer steps, so a task that starts and ends between two steps never shows, and a status held for less than a step can be skipped ([4.4](#44-direct_execution_info)).
- **`direct_execution_info` after `tasks-available` changes.** A new server goes out with the next row change or pulse, a removal only at a pulse.
- **Geofence.** An island in our geofence service is a no-go zone ([7.3](#73-the-geofence-service)).
