/**
 * @author Niklas Rolleberg
 * @author_email nrol@kth.se
 */
#include "lolo_captain_cpp/lolo_captain.hpp"

#include <exception>
#include <functional>
#include <utility>

#include "smarc_msgs/msg/topics.hpp"
#include "lolo_msgs/msg/topics.hpp"

using std::placeholders::_1;


LoloCaptain::LoloCaptain(rclcpp::Node::SharedPtr node)
    : _node(std::move(node)),
      _cancel_emergency_server(
          _node, smarc_msgs::msg::Topics::CANCEL_EMERGENCY_SERVICE_TOPIC,
          std::bind(&LoloCaptain::cancel_emergency_callback, this, _1)) {
  _health_monitor = std::make_unique<HealthMonitor>(_node.get());

  declare_parameters();
  update_parameters();

  // Uses the node's clock, so it follows sim time when use_sim_time is set
  _timer = rclcpp::create_timer(
      _node, _node->get_clock(), rclcpp::Duration::from_seconds(1.0),
      std::bind(&LoloCaptain::timer_callback, this));

  // Contol topic subscribers
  rudder_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::RUDDER_CMD, 10, std::bind(&LoloCaptain::rudder_cmd_callback, this, _1));
  elevator_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::ELEVATOR_CMD, 10, std::bind(&LoloCaptain::elevator_cmd_callback, this, _1));
  elevon_port_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::ELEVON_PORT_CMD, 10, std::bind(&LoloCaptain::elevon_port_cmd_callback, this, _1));
  elevon_stbd_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::ELEVON_STBD_CMD, 10, std::bind(&LoloCaptain::elevon_stbd_cmd_callback, this, _1));

  thruster_port_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::THRUSTER_PORT_CMD, 10, std::bind(&LoloCaptain::thruster_port_cmd_callback, this, _1));
  thruster_stbd_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::THRUSTER_STBD_CMD, 10, std::bind(&LoloCaptain::thruster_stbd_cmd_callback, this, _1));
  vertical_thruster_back_port_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_BACK_PORT_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_back_port_cmd_callback, this, _1));
  vertical_thruster_back_stbd_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_BACK_STBD_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_back_stbd_cmd_callback, this, _1));
  vertical_thruster_front_port_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_FRONT_PORT_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_front_port_cmd_callback, this, _1));
  vertical_thruster_front_stbd_sub = _node->create_subscription<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::VERTICAL_THRUSTER_FRONT_STBD_CMD, 10, std::bind(&LoloCaptain::vertical_thruster_front_stbd_cmd_callback, this, _1));


  //Control topic publishers
  rudder_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_RUDDER_CMD, 10);
  elevator_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_ELEVATOR_CMD, 10);
  elevon_port_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_ELEVON_PORT_CMD, 10);
  elevon_stbd_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_ELEVON_STBD_CMD, 10);

  thruster_port_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_THRUSTER_PORT_CMD, 10);
  thruster_stbd_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_THRUSTER_STBD_CMD, 10);
  vertical_thruster_back_port_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_BACK_PORT_CMD, 10);
  vertical_thruster_back_stbd_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_BACK_STBD_CMD, 10);
  vertical_thruster_front_port_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_FRONT_PORT_CMD, 10);
  vertical_thruster_front_stbd_pub = _node->create_publisher<std_msgs::msg::Float32>(lolo_msgs::msg::Topics::HARDWARE_VERTICAL_THRUSTER_FRONT_STBD_CMD, 10);
}

// -----------------------------------------------------------------------
void LoloCaptain::timer_callback() {
  update_parameters();

  if(_health_monitor->update(ignore_health_check) != smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY)
    send_idle();
}

// -----------------------------------------------------------------------
smarc_action_base_cpp::GentlerServiceServer::SetVerdict LoloCaptain::cancel_emergency_callback(
    const smarc_action_base_cpp::GentlerServiceServer::Json & /*params*/) {
  _health_monitor->cancelAbort();
  RCLCPP_INFO(_node->get_logger(), "Emergency cancelled");
  return true;
}

// -----------------------------------------------------------------------
// rosparam
// -----------------------------------------------------------------------
void LoloCaptain::declare_parameters() {
  _node->declare_parameter<bool>("ignore_health_check", ignore_health_check);

  // Health monitor
  _node->declare_parameter<double>("dive_depth_threshold", _health_monitor->getDiveDepthThreshold());
  _node->declare_parameter<double>("altitude_limit", _health_monitor->getAltitudeLimit());
  _node->declare_parameter<double>("altitude_limit_at_speed", _health_monitor->getAltitudeLimitAtSpeed());
  _node->declare_parameter<double>("max_dive_time", _health_monitor->getMaxDiveTime());
  _node->declare_parameter<double>("max_depth", _health_monitor->getMaxDepth());
  _node->declare_parameter<double>("abort_recovery_time", _health_monitor->getAbortRecoveryTime());
}

// -----------------------------------------------------------------------
void LoloCaptain::update_parameters() {
  try {
    ignore_health_check = _node->get_parameter("ignore_health_check").as_bool();

    // Health monitor
    _health_monitor->setDiveDepthThreshold(_node->get_parameter("dive_depth_threshold").as_double());
    _health_monitor->setAltitudeLimit(_node->get_parameter("altitude_limit").as_double());
    _health_monitor->setAltitudeLimitAtSpeed(_node->get_parameter("altitude_limit_at_speed").as_double());
    _health_monitor->setMaxDiveTime(_node->get_parameter("max_dive_time").as_double());
    _health_monitor->setMaxDepth(_node->get_parameter("max_depth").as_double());
    _health_monitor->setAbortRecoveryTime(_node->get_parameter("abort_recovery_time").as_double());
  }
  catch (const std::exception & e) {
    RCLCPP_ERROR(_node->get_logger(), "Failed to update parameters: %s", e.what());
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
