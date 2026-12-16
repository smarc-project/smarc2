/**
 * @author Niklas Rolleberg
 * @author_email nrol@kth.se
 */
#include "lolo_captain_cpp/health_monitor.hpp"

#include <cmath>
#include <functional>
#include <iostream>

HealthMonitor::HealthMonitor(rclcpp::Node * node) : _node(node)
{
  //Subscribers
  // odom
  _odom_sub = _node->create_subscription<nav_msgs::msg::Odometry>(
    smarc_msgs::msg::Topics::ODOM_TOPIC, 10,
    std::bind(&HealthMonitor::odomCallback, this, std::placeholders::_1));

  //Geofence sub
  _geofence_sub = _node->create_subscription<smarc_msgs::msg::GeofenceStatusStamped>(
    smarc_msgs::msg::Topics::GEOFENCE_STATUS_TOPIC, 10,
    std::bind(&HealthMonitor::geofenceCallback, this, std::placeholders::_1));

  //depth
  _depth_sub = _node->create_subscription<std_msgs::msg::Float32>(
    smarc_msgs::msg::Topics::DEPTH_TOPIC, 10,
    std::bind(&HealthMonitor::depthCallback, this, std::placeholders::_1));
  dive_start_time = _node->now().seconds();

  //altitude
  _altitude_sub = _node->create_subscription<std_msgs::msg::Float32>(
    smarc_msgs::msg::Topics::ALTITUDE_TOPIC, 10,
    std::bind(&HealthMonitor::altitudeCallback, this, std::placeholders::_1));
  
  //Abort
  _abort_sub = _node->create_subscription<std_msgs::msg::Empty>(
    smarc_msgs::msg::Topics::ABORT_TOPIC, 10,
    std::bind(&HealthMonitor::abortCallback, this, std::placeholders::_1));

  //Health output pub
  _health_pub = _node->create_publisher<std_msgs::msg::Int8>(
    smarc_msgs::msg::Topics::VEHICLE_HEALTH_TOPIC, 10);
}

// -----------------------------------------------------------------------
int8_t HealthMonitor::getHealth() const {
  return _health;
}

// -----------------------------------------------------------------------
void HealthMonitor::odomCallback(const nav_msgs::msg::Odometry msg) {
  odom_message = msg;
  odom_received = true;
  odom_updated = true;
}

// -----------------------------------------------------------------------
void HealthMonitor::depthCallback(const std_msgs::msg::Float32 msg) {
  depth_message = msg;
  depth_received = true;
  depth_updated = true;

  //Reset dive timer while at the surface
  if (depth_message.data < dive_depth_threshold) {
      dive_start_time = _node->now().seconds();
  }
}

// -----------------------------------------------------------------------
void HealthMonitor::altitudeCallback(const std_msgs::msg::Float32 msg) {
  altitude_message = msg;
  altitude_received = true;
  altitude_updated = true;
}

// -----------------------------------------------------------------------
void HealthMonitor::geofenceCallback(const smarc_msgs::msg::GeofenceStatusStamped msg) {
  geofence_message = msg;
  geofence_received = true;
  geofence_updated = true;
}

void HealthMonitor::abortCallback(const std_msgs::msg::Empty /*msg*/) {
  aborted = true;
  abort_start_time = _node->now().seconds();
}

// -----------------------------------------------------------------------
int8_t HealthMonitor::update(bool ignore_health_check) {

  //Return Error health while aborted (also when ignoring the health check)
  if(aborted) {
    _health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
    std_msgs::msg::Int8 msg;
    msg.data = _health;
    _health_pub->publish(msg);

    //Reset error state automatically
    double now = _node->now().seconds();
    if(now - abort_start_time > abort_recovery_time) {
      aborted = false;
    }
    return _health;
  }

  //Ignore health check
  if(ignore_health_check)
  {
    _health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY;
    std_msgs::msg::Int8 msg;
    msg.data = _health;
    _health_pub->publish(msg);
    return _health;
  }

  //Prevent error on startup
  if( !(odom_received && depth_received && altitude_received && geofence_received))
  {
    std::cout << "NOT READY" << std::endl;
    _health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_WAITING;
    std_msgs::msg::Int8 msg;
    msg.data = _health;
    _health_pub->publish(msg);
    return _health;
  }


  //Timeout checks
  bool timeout_error = false;
  if(!odom_time_error_bucket.update(odom_updated)) { timeout_error = true; std::cout << "TIMEOUT_ERROR: Odometry" << std::endl; }
  if(!geofence_time_error_bucket.update(geofence_updated))  { timeout_error = true; std::cout << "TIMEOUT_ERROR: Geofence" << std::endl; }
  if(!depth_time_error_bucket.update(depth_updated))  { timeout_error = true; std::cout << "TIMEOUT_ERROR: depth" << std::endl; }
  if(!altitude_time_error_bucket.update(altitude_updated))  { timeout_error = true; std::cout << "TIMEOUT_ERROR: altitude" << std::endl; }

  //reset variables
  odom_updated = false;
  geofence_updated = false;
  depth_updated = false;
  altitude_updated = false;

  //Timeout error
  if(timeout_error) {
    std::cout << "Timout error" << std::endl;
    _health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
    std_msgs::msg::Int8 msg;
    msg.data = _health;
    _health_pub->publish(msg);
    return _health;
  }

  int8_t health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_READY; //All good

  float vx = odom_message.twist.twist.linear.x;
  float vy = odom_message.twist.twist.linear.y;
  float speed = std::sqrt(vx*vx + vy*vy);

  //Data checks
  //Outside geofence
  if (geofence_message.status == smarc_msgs::msg::GeofenceStatusStamped::STATUS_OUTSIDE) {
    health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
    std::cout << "Outside Geofence" << std::endl;
  }
  else if (geofence_message.status == smarc_msgs::msg::GeofenceStatusStamped::STATUS_INACTIVE) {
    //Speed
    if(speed > 0.5) {
      std::cout << "Too fast without active geofence" << std::endl;
      health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
    }

    //Depth
    if(depth_message.data > dive_depth_threshold) {
      std::cout << "Diving without geofence" << std::endl;
      health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
    }
  }

  //Max depth
  if(depth_message.data > max_depth) {
      std::cout << "Max depth exceded" << std::endl;
      health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
  }

  //dive time
  double now = _node->now().seconds();
  double diveTime = now - dive_start_time;
  if(diveTime > max_diveTime) {
    std::cout << "Max dive time exceded" << std::endl;
    health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
  }

  //Min altitude at speed
  if(altitude_message.data < altitude_limit_at_speed && speed > 0.5) {
      std::cout << "minimum altitude at speed exceded" << std::endl;
      health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
  }

  //Min altitude
  if(altitude_message.data < altitude_limit) {
      std::cout << "minimum altitude exceded" << std::endl;
      health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_ERROR;
  }

  _health = health;
  std_msgs::msg::Int8 msg;
  msg.data = _health;
  _health_pub->publish(msg);
  return _health;
}
