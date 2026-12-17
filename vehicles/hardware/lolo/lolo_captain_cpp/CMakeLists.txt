cmake_minimum_required(VERSION 3.8)
project(lolo_captain_cpp)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# find dependencies
find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(lolo_msgs REQUIRED)
find_package(smarc_msgs REQUIRED)
find_package(smarc_action_base_cpp REQUIRED)

add_executable(lolo_captain_cpp
  src/main.cpp
  src/lolo_captain.cpp
  src/health_monitor.cpp
  )
target_include_directories(lolo_captain_cpp PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>
  )
target_compile_features(lolo_captain_cpp PUBLIC cxx_std_17)
target_link_libraries(lolo_captain_cpp
  rclcpp::rclcpp
  ${nav_msgs_TARGETS}
  ${std_msgs_TARGETS}
  ${smarc_msgs_TARGETS}
  ${lolo_msgs_TARGETS}
  smarc_action_base_cpp::gentler_service_server
  )

install(TARGETS
  lolo_captain_cpp
  DESTINATION lib/${PROJECT_NAME}
  )

install(DIRECTORY include/
  DESTINATION include/${PROJECT_NAME}
  )

install(DIRECTORY launch
  DESTINATION share/${PROJECT_NAME}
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

  find_package(ament_cmake_gtest REQUIRED)
  ament_add_gtest(test_placeholder test/test_placeholder.cpp)
endif()

ament_package()
