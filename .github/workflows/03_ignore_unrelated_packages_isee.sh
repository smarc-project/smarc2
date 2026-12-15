#!/usr/bin/env bash
# Create COLCON_IGNORE markers for packages this test does not build.
set -eo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/../.."

bash .github/workflows/create_colcon_ignores.sh lolo sam brov evolo proxops tank dead_reckoning auv_control_msgs
