/**
 * @author Niklas Rolleberg
 * @author_email nrol@kth.se
 */
#include "lolo_captain_cpp/lolo_captain.hpp"

#include <exception>
#include <functional>

#include "smarc_msgs/msg/topics.hpp"
#include "lolo_msgs/msg/topics.hpp"

using std::placeholders::_1;


LoloCaptain::LoloCaptain() : Node("lolo_captain_cpp") {
  _health_monitor = std::make_unique<HealthMonitor>(this);

  declare_parameters();
  update_parameters();

  // Uses the node's clock, so it follows sim time when use_sim_time is set
  _timer = rclcpp::create_timer(
      this, this->get_clock(), rclcpp::Duration::from_seconds(1.0),
      std::bind(&LoloCaptain::timer_callback, this));

  // Contol topic subscribers
  rudder_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::RUDDER_CMD, 10, std::bind(&LoloCaptain::rudder_cmd_callback, this, _1));
  elevator_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::ELEVATOR_CMD, 10, std::bind(&LoloCaptain::elevator_cmd_callback, this, _1));
  elevon_port_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::ELEVON_PORT_CMD, 10, std::bind(&LoloCaptain::elevon_port_cmd_callback, this, _1));
  elevon_stbd_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::ELEVON_STBD_CMD, 10, std::bind(&LoloCaptain::elevon_stbd_cmd_callback, this, _1));

  thruster_port_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::THRUSTER_PORT_CMD, 10, std::bind(&LoloCaptain::thruster_port_cmd_callback, this, _1));
  thruster_stbd_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::THRUSTER_STBD_CMD, 10, std::bind(&LoloCaptain::thruster_stbd_cmd_callback, this, _1));
  vertical_thruster_back_port_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_BACK_PORT_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_back_port_cmd_callback, this, _1));
  vertical_thruster_back_stbd_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_BACK_STBD_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_back_stbd_cmd_callback, this, _1));
  vertical_thruster_front_port_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_FRONT_PORT_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_front_port_cmd_callback, this, _1));
  vertical_thruster_front_stbd_sub = this->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_FRONT_STBD_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_front_stbd_cmd_callback, this, _1));


  //Control topic publishers
  rudder_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_RUDDER_CMD, 10);
  elevator_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_ELEVATOR_CMD, 10);
  elevon_port_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_ELEVON_PORT_CMD, 10);
  elevon_stbd_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_ELEVON_STBD_CMD, 10);

  thruster_port_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_THRUSTER_PORT_CMD, 10);
  thruster_stbd_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_THRUSTER_STBD_CMD, 10);
  vertical_thruster_back_port_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_BACK_PORT_CMD, 10);
  vertical_thruster_back_stbd_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_BACK_STBD_CMD, 10);
  vertical_thruster_front_port_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_FRONT_PORT_CMD, 10);
  vertical_thruster_front_stbd_pub = this->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_FRONT_STBD_CMD, 10);
}

// -----------------------------------------------------------------------
void LoloCaptain::timer_callback() {
  update_parameters();

  if(_health_monitor->update(ignore_health_check) != smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    send_idle();
}

// -----------------------------------------------------------------------
// rosparam
// -----------------------------------------------------------------------
void LoloCaptain::declare_parameters() {
  this->declare_parameter<bool>("ignore_health_check", ignore_health_check);

  // Health monitor
  this->declare_parameter<double>("dive_depth_threshold", _health_monitor->getDiveDepthThreshold());
  this->declare_parameter<double>("altitude_limit", _health_monitor->getAltitudeLimit());
  this->declare_parameter<double>("altitude_limit_at_speed", _health_monitor->getAltitudeLimitAtSpeed());
  this->declare_parameter<double>("max_dive_time", _health_monitor->getMaxDiveTime());
  this->declare_parameter<double>("max_depth", _health_monitor->getMaxDepth());
  this->declare_parameter<double>("abort_recovery_time", _health_monitor->getAbortRecoveryTime());
}

// -----------------------------------------------------------------------
void LoloCaptain::update_parameters() {
  try {
    ignore_health_check = this->get_parameter("ignore_health_check").as_bool();

    // Health monitor
    _health_monitor->setDiveDepthThreshold(this->get_parameter("dive_depth_threshold").as_double());
    _health_monitor->setAltitudeLimit(this->get_parameter("altitude_limit").as_double());
    _health_monitor->setAltitudeLimitAtSpeed(this->get_parameter("altitude_limit_at_speed").as_double());
    _health_monitor->setMaxDiveTime(this->get_parameter("max_dive_time").as_double());
    _health_monitor->setMaxDepth(this->get_parameter("max_depth").as_double());
    _health_monitor->setAbortRecoveryTime(this->get_parameter("abort_recovery_time").as_double());
  }
  catch (const std::exception & e) {
    RCLCPP_ERROR(this->get_logger(), "Failed to update parameters: %s", e.what());
  }
}

// -----------------------------------------------------------------------
void LoloCaptain::send_idle() {
  std_msgs::msg::Float32 msg;
  msg.data = 0.0;

  rudder_pub->publish(msg);
  elevator_pub->publish(msg);
  elevon_port_pub->publish(msg);
  elevon_stbd_pub->publish(msg);

  thruster_port_pub->publish(msg);
  thruster_stbd_pub->publish(msg);
  vertical_thruster_back_port_pub->publish(msg);
  vertical_thruster_back_stbd_pub->publish(msg);
  vertical_thruster_front_port_pub->publish(msg);
  vertical_thruster_front_stbd_pub->publish(msg);
}

// -----------------------------------------------------------------------
// Topic callbacks
// Forward actuators/* -> hardware/* only when the vehicle is healthy
// -----------------------------------------------------------------------
void LoloCaptain::rudder_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    rudder_pub->publish(msg);
}

void LoloCaptain::elevator_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    elevator_pub->publish(msg);
}

void LoloCaptain::elevon_port_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    elevon_port_pub->publish(msg);
}

void LoloCaptain::elevon_stbd_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    elevon_stbd_pub->publish(msg);
}

void LoloCaptain::thruster_port_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    thruster_port_pub->publish(msg);
}

void LoloCaptain::thruster_stbd_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    thruster_stbd_pub->publish(msg);
}

void LoloCaptain::vertical_thruster_back_port_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    vertical_thruster_back_port_pub->publish(msg);
}

void LoloCaptain::vertical_thruster_back_stbd_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    vertical_thruster_back_stbd_pub->publish(msg);
}

void LoloCaptain::vertical_thruster_front_port_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    vertical_thruster_front_port_pub->publish(msg);
}

void LoloCaptain::vertical_thruster_front_stbd_cmd_callback(const std_msgs::msg::Float32 msg) {
  if(_health_monitor->getHealth() == smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    vertical_thruster_front_stbd_pub->publish(msg);
}
