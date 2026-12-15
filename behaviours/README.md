# Behaviours
This folder contains the high-level behaviours that our robots can perform. `waraps_officer` is what starts them.

## smarc/smarc_action_base(_cpp)
A wrapper around ROS2 Action server/client that hides away a lot of the asynchronous programming complexity from the end user. It enforces the implementation of callbacks.  This forces the user to implement all that is necessary from the outset for a action server/client.

**If you are writing an action server, check out [the super simple action server](../documentation/examples/SuperSimpleActionServer.py)**

## smarc/waraps_officer
The nodes that connect our vehicles to an external C2 system using the wara-ps API.