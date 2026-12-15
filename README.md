# SMaRC 2 for ROS2

## Quick start

- [Install ROS2](/documentation/Installing%20ROS2.md)
- [Create a new package](/documentation/Making%20a%20new%20package.md)
- [Use git](/documentation/How%20to%20git.md)
- [Ask for help effectively](/documentation/how_to_ask_for_help.md)
- [Example action for a robot](/documentation/examples/SuperSimpleActionServer.py): 
Action server that hides ALL of the ROS from your beautiful control implementations. 
It works with [the officer](/behaviours/smarc/waraps_officer/launch/waraps_officer.launch) out of the box.
- [Check the SMaRChitecture](/documentation/Smarchitecture.md):
An overview of the software architecture that we use across different vehicles. Useful to find out what level of abstraction you require.


## Common functions and libraries
- `transforms3d` for transformations and conversions, particularly between euler and quaternion orientations.
- `smarc_georef_cpp` ([readme](/utilities/smarc_georef_cpp/README.md)) for all latlon-utm related needs. Especially for python packages, use this library instead of a `tf_buffer`.
- `str_json_mqtt_bridge` ([readme](/utilities/str_json_mqtt_bridge/README.md)) will mirror strings under `/<robot_name>/waraps/sensor/` (`smarc_msgs::Topics.WARA_PS_SENSOR_PREFIX`) into mqtt. Useful when you want to see some bespoke sensor on your front-end without configuring much.
- `yolo_ros` ([readme](/perception/smarc_yolo/yolo_ros/README.md)) we have added a few things to the base `yolo_ros` package, particularly if you need to detect SAM.



## Things in this repo

**In general:**
- [Submodules](/documentation/Working%20with%20submodules.md):
Runs on _a specific setup_, like ONLY the SAM harware or ONLY the sim. 
Only select few will ever need this. 
Probably requires special care to use beyond rosdep install.

- Part of smarc2 repo normally:
It can be run by anyone without special installation or hardware requirements or it does not do anything (including failing build) until manually invoked.

- If it is a vehicle-specific _anything_, make a folder with vehicles name in the relevant top-level directory for it. Ex: `sam_diving_controller` lives under `behaviours/sam/sam_diving_controller`.

**Folders:**
- [.github/workflows](/.github/workflows/): 
Home of CI.
It is heavily recommended to produce at the very least some smoke tests for your robot.

- [Behaviours](/behaviours/): 
High-level constructs like action servers and the WARA-PS officer.
These usually rely on many other packages to function. 

- [Docker](/docker/): 
Dockerfiles and scripts for them.

- [Documentation](/documentation/): 
Reading material.
Includes diagrams, example code, tutorials, media.

- [External equipment](/external_equipment/):
Packages that are for things other than our robots.

- [External packages](/external_packages/):
Packages that we have not developed ourlseves entirely.
Not always for a robot to run.

- [Messages](/messages/):
All ROS message, action and service definitions.
Split message packages depending on their use context, so we can ignore selectively when building.

- [Navigation](/navigation/):
Packages related to DR, localization and mapping.

- [Perception](/perception/):
Packages related to processing of sensors, like cameras, sonars etc.
These nodes usually produce input for navigation or control usually.

- [Scripts](/scripts/):
Scripts that do not really belong in any ros package.
Vehicle bringups.

- [Simulation](/simulation/):
Our Unity simulation and related scripts.

- [Utilities](/utilities/):
Shared, general-pupose packages.
Some commonly used ones: `smarc_georef_cpp`, `expect_topics`, `str_json_mqtt_bridge`, `geofence_checker`

- [Vehicles](/vehicles/)
URDFs, captains and similar vehicle-specific drivers, usually as submodules.



