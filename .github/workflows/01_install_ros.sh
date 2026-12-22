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

# Fetch the latest ros-apt-source release tag. The GitHub API answers
# transiently with rate-limit / error JSON that has no tag_name, so retry
# until a semver-looking tag comes back instead of using whatever grep
# happened to find (or an empty string -> malformed download URL).
ROS_APT_SOURCE_VERSION=""
for attempt in 1 2 3 4 5; do
  if ROS_APT_SOURCE_VERSION=$(
    curl -sS --fail --retry 3 --retry-delay 5 --retry-all-errors \
      --connect-timeout 10 --max-time 60 \
      -H "Accept: application/vnd.github+json" \
      -H "User-Agent: smarc2-ci" \
      https://api.github.com/repos/ros-infrastructure/ros-apt-source/releases/latest \
    | grep -oP '"tag_name"\s*:\s*"\K[^"]+' | head -n 1
  ) && [[ "$ROS_APT_SOURCE_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    break
  fi
  echo "Bad ros-apt-source release response (attempt $attempt): tag_name='$ROS_APT_SOURCE_VERSION'" >&2
  ROS_APT_SOURCE_VERSION=""
  sleep $((attempt * 10))
done
if [ -z "$ROS_APT_SOURCE_VERSION" ]; then
  echo "Could not determine the latest ros-apt-source release" >&2
  exit 1
fi

# Download the .deb, retrying until dpkg-deb accepts it as a real package.
# Without --fail, an error/HTML page from the download URL would be saved
# as the .deb and only fail later at dpkg -i.
DEB=/tmp/ros2-apt-source.deb
for attempt in 1 2 3 4 5; do
  rm -f "$DEB"
  if curl -sSL --fail --retry 3 --retry-delay 5 --retry-all-errors \
      --connect-timeout 10 --max-time 120 \
      -o "$DEB" \
      "https://github.com/ros-infrastructure/ros-apt-source/releases/download/${ROS_APT_SOURCE_VERSION}/ros2-apt-source_${ROS_APT_SOURCE_VERSION}.${CODENAME}_all.deb" \
      && dpkg-deb --info "$DEB" >/dev/null 2>&1; then
    break
  fi
  echo "Downloaded ros2-apt-source.deb is not a valid package (attempt $attempt)" >&2
  rm -f "$DEB"
  sleep $((attempt * 10))
done
if [ ! -f "$DEB" ]; then
  echo "Could not download a valid ros2-apt-source.deb for ${CODENAME}" >&2
  exit 1
fi

sudo dpkg -i "$DEB"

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
