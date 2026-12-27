# SMaRChitecture
![](./media/smarchitecture_diagram.png)

**C2:**
Our C2 API is based on WARA-PS 1.1.2: the heartbeat, sensors, tasks and signals, with services, missions (TSTs), signal-unit, ping, query-task, custom-task and the abort topic on top. [Our spec](./WARA-PS%20API.md) defines it. 
- [Our QGIS plugin](https://github.com/smarc-project/smarc_qgis_mission_control) speaks this API and provides a graphical interface to manipulate missions and monitor your vehicle.
It is possible to produce other front-ends for this API if different visualizations are needed.

**Vehicle-agnostic:** 
Nodes and libraries shared across all vehicles. 
These are what allow us to share a C2, easy to implement actions and services.

- [SmarcTopics](/messages/smarc_msgs/msg/Topics.msg): List of topics that we expect all vehicles to publish to abstract away anything vehicle-specific. Listed in this manner so there is never a question of what the topic string is, simply import the message and use the constants defined.
- [WARA-PS Officer](/behaviours/smarc/waraps_officer/README.md): The set of nodes that listen to SmarcTopics and talk to C2. It runs Actions as the user-given mission says, and calls Services on request.
- [GentlerClient and Server](/behaviours/smarc/smarc_action_base/README.md) ([cpp](/behaviours/smarc/smarc_action_base_cpp/README.md)): Libraries that allow easy implementation of new actions and services. 
  - The WARA-PS Officer creates clients for all servers automatically.
  - You can stack these: A "search area" action server could be the client to a "move to" action server. 

**Vehicle-specific:**
Nodes that are specific to your vehicle.
Since there is a large variety, only a high-level structure is expected to fit in.
- VehicleTopics: Same as SmarcTopics, but for your vehicles. 
  - Probably way more detailed.
  - Usage of namespaces in here (like `sensors/...` and `actuation/...` etc) recommended.
- Vehicle nodes: All the nodes needed to make your vehicle work. 
  - DR, drivers, captains, first-mates, lookouts, what-have-you. Talking to each other over VehicleTopics.
  - A singular node that talks to the hardware is recommended (often called `captain_node`) for safety. 
- Drivers: It is recommended to keep the nodes that use non-ros communication channels separate and as slim as possible. 
  - For example a driver for an ADC should just read the values from I2C and publish into ros with minimal logic for data integrity.
  - This will allow you to create simulations of "sensor+driver" behaviour easily, without modifying any other nodes that make use of the data your sensors and their drivers produce.  
- Vehicle servers: All your action and service servers. 
  - These can be as complicated as you want them to be. 
  - It is likely that they will share a lot of structure among them, so a "vehicle model" object to hold this shared structure is recommended. This will make updates easier in the future.

**Sim:**
Unity-based simulation packages. [Check its own readme](https://github.com/smarc-project/SMARCAssets) and [docs](https://github.com/smarc-project/SMARCAssets/tree/master/Documentation)
- Usually the simulation produces topics that your vehicle drivers would.
  - The goal is for the sim to be a replacement for the real vehicle, without anything in ROS realizing the swap.
  - There is nothing stopping you from implementing different channels (like tcp/udp) from sim to your nodes, if you want to include even the hardware drivers in your tests. ([Like some people did](https://github.com/smarc-project/SMARCAssets/pull/262))
  - You can also go the other way and make sim publish what your entire DR stack would instead, for example.

## Definitions
- **Course, heading:** Degrees in [0, 360), clockwise from true north: 0 = North, 90 = East. Below 0.05 m/s speed over ground, course is the heading. A heading worked out from a pose in a UTM frame (90° minus the ENU yaw) is from grid north: add the meridian convergence (positive where grid north is east of true north, i.e. east of the zone's central meridian in the north) before publishing it as heading or course.
	- If heading and course are not the same, that means the vehicle is "moving sideways" for some reason.
- **Speed**: m/s over ground (SOG), as WARA-PS defines it. Without a ground fix (GPS, or a DVL locked on the bottom), send your best estimate of it.
- **Altitude**: m. Distance from vehicle, along gravity, to the first object detected. 
	- A vehicle with no sensor that sees below does not send altitude.
	- Positive value means "vehicle is above the object".
	- 10m altitude for a submerged vehicle means that if the vehicle sinks 10m, it will crash. 
- **Depth**: m. Distance from vehicle, along buoyancy, to water surface.
	- Positive means submerged.
- **Position**: GeoPoint. 
	- Altitude here is always from water surface. Negative means underwater. This is a convention we are following for operational reasons. 
  - If geodetic altitude is desired outside the vehicle, a sensor topic with a `GeoPointStamped` is recommended. 
- **Action/Task**: A node that will do something mutually exclusive. Usually a verb like "go to"
  - Usually only one such node should be "running" at any time unless explicitly stated as concurrent in a given mission. For example nodes that move the vehicle. Counter-example: I-SEE with a connected drone-rov system where there are two independent movable robots sharing the same brain. 
  - The WARA-PS Officer runs at most one task per action server at a time. It does not stop two tasks on different servers that both move the vehicle.
- **Service**: A node that can run in parallel to the rest of the system, or finishes instantly. Usually some "set..."
  - "set tracked object" service for a robot with a controlled gimbal
  - "set answer" service for a robot with an onboard LLM or sth.
  - "set heading" for a drone in the air etc.

## ROS
- All nodes must be under a `robot_name` namespace at least.
- All launch files must accept `use_sim_time` as an argument and pass it to all nodes inside.
- Always use `node.get_clock()`.
	- Do not use wall-clock time anywhere. Simulations publish their own clock.
		- Exception: stamps on messages that leave the vehicle (WARA-PS) are UTC wall clock, so readers off the vehicle can compare them with their own clocks.
- Do not change node behaviour due to difference between sim and real robot. 
  - Fix the sim instead
  - This includes checking for "use_sim_time" in your node.
  - Some things are unavoidable, such as camera parameters, these differences should be checked/set from the vehicle bringup and the node needs to read it from a rosparam.
- Nodes must be able to wait for what they need.
	- Do not assume some topic/tf exists and crash if it doesn't. Wait for it.
- No hardcoded topics allowed.
	- Exception: topics including "rviz" in the name.
	- Vehicle-related topics live in `messages/<vehicle>_msgs/msg/Topics.msg`.
	- Vehicle-agnostic topics live in `messages/smarc_msgs/msg/Topics.msg`.
- Use the static variables in `Topics.msg` when checking things like health.
- Implement action servers and clients with their [gentler counterparts](https://github.com/smarc-project/smarc2/tree/humble/behaviours/smarc/smarc_action_base#gentleractionserver-and-gentleractionclient)
  - These come with free integration with the outside world through the wara-ps officer, mission planners and so on.
- If your system looks like: `NodeA --topicAB--> NodeB --topicBC--> NodeC` where `topicAB` and `topicBC` are not used by anything else and the nodes basically act like functions... Merge these nodes into one and get rid of the topics. 
- It is recommended that vehicles use a node that acts as a gate between the rest of the ROS system and actuation
	- Some call this the `captain_node`.
	- The gate should check `smarc_msgs::Topics.VEHICLE_HEALTH_TOPIC` 
	- The gate should check `smarc_msgs::Topics.OFFICER_HEALTH_TOPIC` 
	- The gate should check `smarc_msgs::Topics.ABORT_TOPIC`
  - What to do when these topics have different values, is up to you.
  - This node(s) probably lives under `vehicles/hardware`
- To use the `waraps-officer` (and all that it enables, like missions and tasks and so on), `smarc_msgs::Topics.VEHICLE_HEALTH` must be published by a node (Such as the `captain_node`)

### Python
- Do not use `tf_buffer`s. They consume too much CPU even when idle, scaling with global `/tf` rate. Use [smarc_georef_cpp](/utilities/smarc_georef_cpp/)
- Do not use `tf_transformations`. It is deprecated. Use `transforms3d` instead.
- Use type hints everywhere you can. They reduce many of the stupid errors.
- Use `node.get_paramater(<name>).get_parameter_value().<type>_value` instead of casting to your expected type after.
- Use `CAPS_NAMES` for variables that will not change.
- Use `_underscore_names` for variables that are "internal".
- If a variable's unit is not obvious, add units to its name: `age_s`, `speed_mps`, `speed_kn` 
- Use `@property` for class methods that take no inputs. Like `now(self) -> Time`.
- Message callbacks should do nothing more than store the info. 
	- Cheap things are ok, such as extracting a part, doing some simple maths etc. 
	- Do not do tf lookups inside an odom callback etc.
	- Do not publish from inside callbacks. Almost always causes issues that are hard to notice.
	- Do the heavy processing inside a timer or right before you use the data.
- It is recommended that you put all ros-touching stuff like subs and pubs into one class.
	- Read/write topics etc from a class `A` that contains the `node`.
	- Pass `A` to class `LogicMaster` for your "business logic" and access `A`'s variables from `LogicMaster` as needed.
	- This keeps everything nice and separated. ROS lives in one class, logic lives in another.
- If your code does `if state=='flipping'`. `state` should to be an Enum and `flipping` should be one of its values.
- Avoid using `hasattr` and similar reflection functions. Almost always leads to invisible bugs.
- Avoid "magic numbers". If a function does `x=5` in the middle, that `x` needs to be a constant, class variable or rosparam. With a description that answers "why 5?".


## Git
- All additions to smarc2 must come as a PR from a feature branch.
	- These PRs will be squashed.
	- Delete or rebase your feature branch after PR is merged.
- If your PR is replacing something, make sure this replacement is happening _everywhere_. Do not break others's code or create work for them as a result of the PR. Good to inform the people whose code you touched.
- If your code depends on a submodule to be updated, include that submodule update in the PR.
- Personal config files and OS-related garbage is never allowed. I'm looking at you `.DS_Store`.
- It is very welcome if you add CI tests with your PR. At least a smoke test.
	- We have some [here](/.github/workflows/) already, use them as examples.

## LLM Use
- I can not stop you from using them. But I will be reviewing your PR in your name, mistakes are yours.
- LLMs tend to produce overengineered piles, you will need to fix this. "Make best package, no mistakes" level of interaction shows very clearly in the output. At least do the designs and definitions yourself...
- A PR with 5k deletions and 25k additions will likely be closed without review.
- Since writing is "free", more of it is expected. 
  - Proper tests and documentation is required.  
  - LLMs tend to produce good sounding but nonsensical text, very annoying to read and review. You have an invisible quota of how much I can take before I start ignoring the PR. Read what you are PR'ing before you open the PR.
  - ASD-STE100 is a good writing standard for your LLM to produce something legible.
- This document itself is probably a good start for your LLM to produce something decent.
- I would rather never see an LLM as a contributor. I can not hold a billionarie accountable. 





