/**
 * @author Niklas Rolleberg
 * @author_email nrol@kth.se
 */
#ifndef LOLO_CAPTAIN_CPP__LOLO_CAPTAIN_HPP_
#define LOLO_CAPTAIN_CPP__LOLO_CAPTAIN_HPP_

#include <memory>
#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/float32.hpp"
#include "smarc_action_base_cpp/gentler_service_server.hpp"

#include "lolo_captain_cpp/health_monitor.hpp"

/**
 * Forwards (or blocks) data from a set of topics to another set of topics
 * depending on the vehicle health state.
 */
class LoloCaptain {
 public:
  explicit LoloCaptain(rclcpp::Node::SharedPtr node);

 private:
  rclcpp::Node::SharedPtr _node;

  // cancel_emergency service: ends an abort
  smarc_action_base_cpp::GentlerServiceServer _cancel_emergency_server;
  smarc_action_base_cpp::GentlerServiceServer::SetVerdict cancel_emergency_callback(
      const smarc_action_base_cpp::GentlerServiceServer::Json & params);

  bool ignore_health_check = false;

  std::unique_ptr<HealthMonitor> _health_monitor;

  rclcpp::TimerBase::SharedPtr _timer;

  void timer_callback();

  // Declare all ros parameters (called once in the constructor)
  void declare_parameters();

  // Read all ros parameters and apply them (called on every timer callback)
  void update_parameters();

  // Publish 0 to all hardware command topics
  void send_idle();

  // Control topic subscribers (actuators/*)
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr rudder_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr elevator_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr elevon_port_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr elevon_stbd_sub;

  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr thruster_port_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr thruster_stbd_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr vertical_thruster_back_port_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr vertical_thruster_back_stbd_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr vertical_thruster_front_port_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr vertical_thruster_front_stbd_sub;

  // Control topic publishers (hardware/*)
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr rudder_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr elevator_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr elevon_port_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr elevon_stbd_pub;

  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr thruster_port_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr thruster_stbd_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr vertical_thruster_back_port_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr vertical_thruster_back_stbd_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr vertical_thruster_front_port_pub;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr vertical_thruster_front_stbd_pub;

  // Control topic callbacks
  void rudder_cmd_callback(const std_msgs::msg::Float32 msg);
  void elevator_cmd_callback(const std_msgs::msg::Float32 msg);
  void elevon_port_cmd_callback(const std_msgs::msg::Float32 msg);
  void elevon_stbd_cmd_callback(const std_msgs::msg::Float32 msg);

  void thruster_port_cmd_callback(const std_msgs::msg::Float32 msg);
  void thruster_stbd_cmd_callback(const std_msgs::msg::Float32 msg);
  void vertical_thruster_back_port_cmd_callback(const std_msgs::msg::Float32 msg);
  void vertical_thruster_back_stbd_cmd_callback(const std_msgs::msg::Float32 msg);
  void vertical_thruster_front_port_cmd_callback(const std_msgs::msg::Float32 msg);
  void vertical_thruster_front_stbd_cmd_callback(const std_msgs::msg::Float32 msg);
};

#endif  // LOLO_CAPTAIN_CPP__LOLO_CAPTAIN_HPP_
