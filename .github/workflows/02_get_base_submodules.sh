#!/usr/bin/env bash
# Initialize the base (shared) submodules.
set -eo pipefail
cd colcon_ws/src/smarc2

git submodule update --init external_packages/mqtt_bridge/
git submodule update --init external_packages/ROS-TCP-Endpoint/
