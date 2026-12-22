#!/usr/bin/env bash
# Install a ROS 2 distro (via ros-apt-source). Usage: 01_install_ros.sh [distro]
# Default: humble (ubuntu-22.04 / jammy). Jazzy needs ubuntu-24.04 / noble.
set -eo pipefail

DISTRO="${1:-humble}"
case "$DISTRO" in
  humble) CODENAME=jammy ;;
  jazzy)  CODENAME=noble ;;
  *) echo "Unsupported distro: $DISTRO (expected humble or jazzy)" >&2; exit 1 ;;
esac

sudo apt-get update
sudo apt-get install -y software-properties-common curl
sudo add-apt-repository universe

export ROS_APT_SOURCE_VERSION=$(
  curl -s https://api.github.com/repos/ros-infrastructure/ros-apt-source/releases/latest \
  | grep -F "tag_name" \
  | awk -F'"' '{print $4}'
)

curl -L -o /tmp/ros2-apt-source.deb \
  "https://github.com/ros-infrastructure/ros-apt-source/releases/download/${ROS_APT_SOURCE_VERSION}/ros2-apt-source_${ROS_APT_SOURCE_VERSION}.${CODENAME}_all.deb"

sudo dpkg -i /tmp/ros2-apt-source.deb

# GitHub runners may contain LLVM's versioned
# libunwind development package, which conflicts with Ubuntu's
# libunwind-dev required by GStreamer.
sudo apt-get remove -y \
  libunwind-13-dev \
  libunwind-14-dev \
  libunwind-15-dev || true

sudo apt-get update
sudo apt-get install -y \
  "ros-${DISTRO}-ros-base" \
  ros-dev-tools \
  libunwind-dev
