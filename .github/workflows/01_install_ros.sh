#!/usr/bin/env bash
# Install ROS 2 Humble (via ros-apt-source) on an ubuntu-22.04 runner.
set -eo pipefail

sudo apt-get update
sudo apt-get install -y software-properties-common curl
sudo add-apt-repository universe

export ROS_APT_SOURCE_VERSION=$(
  curl -s https://api.github.com/repos/ros-infrastructure/ros-apt-source/releases/latest \
  | grep -F "tag_name" \
  | awk -F'"' '{print $4}'
)

curl -L -o /tmp/ros2-apt-source.deb \
  "https://github.com/ros-infrastructure/ros-apt-source/releases/download/${ROS_APT_SOURCE_VERSION}/ros2-apt-source_${ROS_APT_SOURCE_VERSION}.jammy_all.deb"

sudo dpkg -i /tmp/ros2-apt-source.deb

# GitHub ubuntu-22.04 runners may contain LLVM's versioned
# libunwind development package, which conflicts with Ubuntu's
# libunwind-dev required by GStreamer.
sudo apt-get remove -y \
  libunwind-13-dev \
  libunwind-14-dev \
  libunwind-15-dev || true

sudo apt-get update
sudo apt-get install -y \
  ros-humble-ros-base \
  ros-dev-tools \
  libunwind-dev
