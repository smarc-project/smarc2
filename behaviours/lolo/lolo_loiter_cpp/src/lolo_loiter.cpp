/* file: lolo_depth_move_to.cpp
 * description: auv_depth_move_to in c++
 * license: MIT
 */
#include <memory>
#include <string>
#include <cmath>

#include "lolo_msgs/msg/topics.hpp"
#include "smarc_msgs/msg/topics.hpp"
#include "nav_msgs/msg/odometry.hpp"
#include "std_msgs/msg/float32.hpp"
#include "geometry_msgs/msg/point_stamped.hpp"
#include "rclcpp/rclcpp.hpp"
#include "smarc_action_base_cpp/gentler_action_server.hpp"
#include "smarc_action_base_cpp/graceful_shutdown.hpp"

namespace auv_depth_move_to {

class Loiter {
 public:
  explicit Loiter(rclcpp::Node::SharedPtr node)
      : node_(std::move(node)),
        action_server_(
            node_, "auv_depth_move_to",
            std::bind(&Loiter::on_goal_received, this,
                      std::placeholders::_1),
            std::bind(&Loiter::on_cancel_received, this),
            std::bind(&Loiter::prepare_loop, this),
            std::bind(&Loiter::loop_inner, this),
            std::bind(&Loiter::feedback, this),
            smarc_action_base_cpp::GentlerActionServer::Config(2.0)) 
  {
    //Limits for checking if goal is valid
    node_->declare_parameter("loiter_rpm", 200.0);
    node_->declare_parameter("loiter_radius", 10.0);
    node_->declare_parameter("max_timeout_secs", 7200.0);

    loiter_radius =
        node_->get_parameter("loiter_radius").as_double();
    limits_max_waypoint_dist = std::max(loiter_radius * 10, 50.f);

    loiter_rpm_.data =
        node_->get_parameter("loiter_rpm").as_double();

    limits_max_timeout_secs =
        node_->get_parameter("max_timeout_secs").as_double();

    setpoint_wp_pub_ = node_->create_publisher<geometry_msgs::msg::PointStamped>(
        lolo_msgs::msg::Topics::WP_SETPOINT, 10);

    setpoint_rpm_pub_ = node_->create_publisher<std_msgs::msg::Float32>(
        lolo_msgs::msg::Topics::RPM_SETPOINT, 10);

    feedback_odom_sub_ =
        node_->create_subscription<nav_msgs::msg::Odometry>(
            smarc_msgs::msg::Topics::ODOM_TOPIC, 10,
            std::bind(&Loiter::odom_fb_sub_cb, this,
                      std::placeholders::_1));

    //initialize timers in the past to get the correct time source
    action_start_time_  = node_->get_clock()->now() - rclcpp::Duration::from_seconds(limits_max_timeout_secs + 1000);
    feedback_odom_received_time_  = node_->get_clock()->now() - rclcpp::Duration::from_seconds(100);
  }

  void request_shutdown() { action_server_.request_shutdown(); }

 private:
  using GentlerActionServer = smarc_action_base_cpp::GentlerActionServer;
  using Json = GentlerActionServer::Json;
  using LoopStatus = GentlerActionServer::LoopStatus;
  using LoopResult = GentlerActionServer::LoopResult;
  using GoalVerdict = GentlerActionServer::GoalVerdict;

  GoalVerdict on_goal_received(const Json& goal) {
    feedback_ = "IDLE";
    goal_json_ = goal.dump();
    RCLCPP_INFO(node_->get_logger(), "Received goal: %s",
                goal_json_.c_str());

    try{     
      bool failed_to_parse = false;

      //Make sure timout is sent in the goal
      if (goal.contains("timeout")) goal_timeout_ = (int) goal["timeout"]; else failed_to_parse = true;

      if(failed_to_parse) {
        RCLCPP_ERROR(node_->get_logger(), "Failed to parse goal ");
        return { false, "Loiter needs a timeout" };
      }

      if(goal_timeout_ < 0 || goal_timeout_ > limits_max_timeout_secs) {
        const std::string reason =
            "The timeout must be between 0 and " +
            std::to_string(static_cast<int>(limits_max_timeout_secs)) + " s.";
        RCLCPP_ERROR(node_->get_logger(), "%s", reason.c_str());
        return {false, reason};
      }

    } catch (const std::runtime_error& ex) {
        RCLCPP_WARN(node_->get_logger(), "Error in on_goal_received ");
        return {false, std::string("Error in on_goal_received: ") + ex.what()};
    }

    return true;
  }

  bool on_cancel_received() {
    feedback_ = "IDLE";
    return true;
  }

  void prepare_loop() {
    feedback_ = "IDLE";
    action_start_time_ = node_->get_clock()->now();

    //Set current posotion as the loiter position
    goal_.header = robot_position_.header;
    goal_.point.x = robot_position_.pose.pose.position.x;
    goal_.point.y = robot_position_.pose.pose.position.y;
    goal_.point.z = 0; //0 depth
  }

  LoopResult loop_inner() {
    std::lock_guard<std::mutex> lock(mutex_); //Prevent feedback from updating while checking timeouts

    rclcpp::Time now = node_->get_clock()->now();
    rclcpp::Duration runtime = now - action_start_time_;

    //Check for feedback timeout
    if(now - feedback_odom_received_time_ > rclcpp::Duration::from_seconds(5)) {
      RCLCPP_ERROR(node_->get_logger(), "No position feedback for 5s. Aborting ");
      feedback_ = "FAILURE NO ODOM FEEDBACK";
      return {LoopStatus::FAILURE, "No position feedback for 5s."};
    }

    //Check action timeout
    if(runtime > rclcpp::Duration::from_seconds(goal_timeout_)) {
      RCLCPP_ERROR(node_->get_logger(), "Action timeout reached ");
      feedback_ = "LOITER DONE";
      return {LoopStatus::SUCCESS, "loiter timeout reached"};
    }

    //Check distance to goal
    double dx = goal_.point.x - robot_position_.pose.pose.position.x;
    double dy = goal_.point.y - robot_position_.pose.pose.position.y;
    double d = sqrt(dx*dx + dy*dy);

    if(d < loiter_radius) {
      RCLCPP_INFO(node_->get_logger(), "Inside loiter radius -> IDLE");
      feedback_ = "inside loiter radius";
      return LoopStatus::RUNNING;
    }

    if(d > limits_max_waypoint_dist) {
      RCLCPP_INFO(node_->get_logger(), "Failed to stay at loiter position");
      feedback_ = "ERROR";
      return {LoopStatus::FAILURE, "FAILED TO STAY CLOSE TO LOITER POINT"};
    }

    feedback_ = "Distance to center: " + 
                std::to_string((int)d) + "m" + 
                " total runtime: " + std::to_string((int) runtime.seconds()) + "s";
    
    //Publish setpoints
    setpoint_wp_pub_->publish(goal_);
    setpoint_rpm_pub_->publish(loiter_rpm_);

    return LoopStatus::RUNNING;
  }

  std::string feedback() const {
    RCLCPP_INFO(node_->get_logger(), "%s", feedback_.c_str());
    return feedback_; 
  }

   void odom_fb_sub_cb(const nav_msgs::msg::Odometry::SharedPtr msg) {
    std::lock_guard<std::mutex> lock(mutex_);
    feedback_odom_received_time_ = node_->get_clock()->now();
    robot_position_ = *msg;
    //Update target frame to the same as feedback
    target_frame_ = robot_position_.header.frame_id;
  }


  rclcpp::Node::SharedPtr node_;
  GentlerActionServer action_server_;
  std::mutex mutex_; //Only one thread is allowed to access variables at a time

  rclcpp::Publisher<geometry_msgs::msg::PointStamped>::SharedPtr setpoint_wp_pub_;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr setpoint_depth_pub_;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr setpoint_altitude_pub_;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr setpoint_rpm_pub_;

  rclcpp::Time feedback_odom_received_time_;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr feedback_odom_sub_;

  nav_msgs::msg::Odometry robot_position_;
  geometry_msgs::msg::PointStamped goal_;
  std_msgs::msg::Float32 loiter_rpm_;
  float loiter_radius;
  int goal_timeout_;
  std::string target_frame_ = "lolo/odom";

  rclcpp::Time action_start_time_;
  double limits_max_waypoint_dist;
  double limits_max_timeout_secs;

  std::string goal_json_;
  std::string feedback_ = "IDLE";
};

}  // namespace 

int main(int argc, char** argv) {
  auto init_options =
      smarc_action_base_cpp::manual_signal_handling_init_options();
  rclcpp::init(argc, argv, init_options);
  smarc_action_base_cpp::install_signal_handlers();

  auto node = rclcpp::Node::make_shared("lolo_auv_depth_move_to");
  auto action = std::make_shared<auv_depth_move_to::Loiter>(node);

  rclcpp::executors::MultiThreadedExecutor executor;
  executor.add_node(node);

  smarc_action_base_cpp::spin_with_graceful_shutdown(
      executor, [&action]() { action->request_shutdown(); });

  executor.remove_node(node);
  action.reset();
  node.reset();

  rclcpp::shutdown();
  return 0;
}
