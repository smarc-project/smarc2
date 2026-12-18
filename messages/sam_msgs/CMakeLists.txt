cmake_minimum_required(VERSION 3.8)
project(sam_msgs)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# find_package(<dependency> REQUIRED)
find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)

find_package(geometry_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(smarc_msgs REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "msg/Links.msg"
  "msg/ThrusterAngles.msg"
  "msg/ThrusterRPMs.msg"
  "msg/JoyButtons.msg"
  "msg/Topics.msg"
  "msg/ADHOCTopics.msg"
  "msg/DualThrusterRPM.msg"
  "msg/DualThrusterFeedback.msg"
  "msg/SensorStatus.msg"
  "msg/SamControl.msg"
  "msg/WpMPC.msg"
  "msg/TrajectoryMPC.msg"
  "action/TrajectoryMPC.action"
  DEPENDENCIES geometry_msgs sensor_msgs std_msgs smarc_msgs
 )

if(BUILD_TESTING)
  find_package(ament_lint_auto REQUIRED)
  # the following line skips the linter which checks for copyrights
  # comment the line when a copyright and license is added to all source files
  set(ament_cmake_copyright_FOUND TRUE)
  # the following line skips cpplint (only works in a git repo)
  # comment the line when this package is in a git repo and when
  # a copyright and license is added to all source files
  set(ament_cmake_cpplint_FOUND TRUE)
  ament_lint_auto_find_test_dependencies()
endif()

ament_package()
