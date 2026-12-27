# STRING JSON MQTT Bridge

## Why this when the general purpose mqtt_bridge exists?
Because if you put a JSON, in string form, inside a ROS std_msgs::String, and send pass it through the `mqtt_bridge`, then the MQTT ouput looks like this:

`{"data":"your json string"}`

Why? Because `mqtt_bridge` is _very general_ and creates a JSON object from each field of a ROS message. A `std_msgs::String` (and any other primitive type) has one field: `data`.

This is annoying when you already have a perfectly well-formed JSON you expected to see as-is in MQTT, for example if you are implementing [the waraps API](https://api-docs.waraps.org).

This bridge ***ONLY*** works with JSON strings.

## Example

> See `config/waraps.yaml`

> See `launch/waraps_bridge.launch`

### ROS to MQTT
```
moquitto -p 1889
ros2 launch str_json_mqtt_bridge waraps_bridge.launch
ros2 topic pub /sam0/waraps/sensor/heading std_msgs/msg/String "{data: ' {\"key\":{\"key2\":\"value\"}} ' }"
```
You should see the JSON in MQTT now.

### MQTT to ROS
```
moquitto -p 1889
ros2 launch str_json_mqtt_bridge waraps_bridge.launch
```

Publish something from MQTT Explorer, ex: publish `{"hi": 5,"hello": "123"}` to `waraps/unit/subsurface/simulation/ozer_sam0/exec/command` 

```
ros2 topic echo /sam0/waraps/exec/command
```

You should see `data: '{"hi": 5,"hello": "123"}'` 

The string is JSON. In your application:

```python
import json
json_obj = json.loads(msg.data)
```

Going the other way, put `json.dumps(obj)` in the String. The bridge reads the JSON and writes it out again; a `str(dict)` (single quotes, `None`, `True`) or a JSON document wrapped in one extra pair of unescaped quotes is still accepted and converted (JSON encoded twice, with escaped quotes, is valid JSON and goes out as a JSON string). See [WARA-PS API 3.3](../../documentation/WARA-PS%20API.md#33-sensors) for what that changes and what it drops, and [2.7](../../documentation/WARA-PS%20API.md#27-inputs-that-crash-the-officer-or-the-bridge) for sensor texts that end the bridge.

> **Eval?!?!** Relax. The `str(dict)` fallback uses `ast.literal_eval`, which only evaluates primitive objects, lists and dicts. It won't _run_ anything.

## Sensor topics

Sensors are not listed in the yaml. Every `std_msgs/String` topic under `/<robot_name>/waraps/sensor/` (`Topics.WARA_PS_SENSOR_PREFIX`) is found on the graph once a second and bridged as it appears. `/sam0/waraps/sensor/acoustic` lands on the broker as `<context>/unit/<domain>/<real-sim>/<user>_sam0/sensor/acoustic`. Names may contain slashes. The launch file passes `robot_name` for this; without it nothing is discovered. Heartbeat, `sensor_info`, exec, tst and the services' `srv` topics stay on `mqtt.to_mqtt`.

The other direction is `mqtt.to_ros_agents`: a list of broker agent ids (the last segment of their mqtt namespace, e.g. `kkalem_sam`), or `"#"` for every agent in this unit. Their `sensor/<name>` strings are republished on `/<agent>/waraps/sensor/<name>`. Our own agent is never mirrored back, and mirrored topics are not forwarded out again, except those of an agent whose broker id equals our `robot_name`: they land under our namespace and go out as our own.

Inputs that stop a bridge's receive loop are in [WARA-PS API 2.8](../../documentation/WARA-PS%20API.md#28-bridges): a payload that is not UTF-8, on any bridge (the Warning there), and, on a bridge reading other agents, an agent id or sensor name that is not a valid ROS name.

## Heartbeat

While the bridge has the broker it publishes `std_msgs/Empty` once a second on `mqtt_bridge_heartbeat` in its own namespace, `/<robot_name>/waraps/mqtt_bridge_heartbeat` (`Topics.WARA_PS_MQTT_BRIDGE_HEARTBEAT_TOPIC`). When the broker drops, the beat stops until paho reconnects. It runs on the node clock. CI launches `waraps_bridge.launch` as shipped against a local mosquitto and expects it (`expect_topics`, `waraps_bridge.yaml`).

## Footguns
- Be careful of quotation marks. Terminals, ROS, JSON, MQTT all have their own quirks with them...
- This bridge CAN consume it's own output. If you put the same topic in both `ros_to_mqtt` and `mqtt_to_ros` fields, the first message in either direction will create an epic spammer.







