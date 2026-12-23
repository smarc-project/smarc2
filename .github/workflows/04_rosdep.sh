#!/usr/bin/env bash
# Install build dependencies for the whole colcon workspace via rosdep.
# Usage: 04_rosdep.sh [distro]  (default: humble)
set -eo pipefail
DISTRO="${1:-humble}"
case "$DISTRO" in
  humble|jazzy) ;;
  *) echo "Unsupported distro: $DISTRO (expected humble or jazzy)" >&2; exit 1 ;;
esac
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/../../../.."

sudo apt-get install -y python3-rosdep
sudo rosdep init
rosdep update
source "/opt/ros/$DISTRO/setup.bash"
rosdep install --from-paths src --ignore-src -r -y
