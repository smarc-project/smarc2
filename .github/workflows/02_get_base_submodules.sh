#!/usr/bin/env bash
# Initialize the base (shared) submodules.
set -eo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/../.."

git submodule update --init external_packages/mqtt_bridge/
git submodule update --init external_packages/ROS-TCP-Endpoint/
