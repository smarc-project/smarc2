/**
 * @author Niklas Rolleberg
 * @author_email nrol@kth.se
 */
#ifndef LOLO_CAPTAIN_CPP__HEALTH_MONITOR_HPP_
#define LOLO_CAPTAIN_CPP__HEALTH_MONITOR_HPP_

#include <cstdint>
#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/int8.hpp"
#include "std_msgs/msg/float32.hpp"
#include "nav_msgs/msg/odometry.hpp"
#include "std_msgs/msg/empty.hpp"
#include "smarc_msgs/msg/topics.hpp"
#include "smarc_msgs/msg/geofence_status_stamped.hpp"

//Leaky bucket used to filter intermittent errors.
class ErrorBucket {
private:
  float volume = 0; //0 = empty 1 = full
  float errorThreshold = 0.75;
  float drainRate = 0.05;
  float fillRate_bool = 0.24;
public:
  //goes from full to empty in 20 updates
  ErrorBucket(float _drainRate = 0.05, float _errorThreshhold = 0.75, float _fillRate_bool = 0.24) {
    drainRate = _drainRate;
    errorThreshold = _errorThreshhold;
    fillRate_bool = _fillRate_bool;
  }

  //Fill bucket with custom amout
  bool updateFill(float fill) {
    volume -= drainRate;
    if(volume < 0) volume = 0;
    volume += fill;
    if(volume > 1) volume = 1;
    return volume < errorThreshold;
  }

  //Fill bucket with standard amount
  bool update(bool OK) {
    volume -= drainRate;
    if(volume < 0) volume = 0;
    if(!OK) volume += fillRate_bool;
    if(volume > 1) volume = 1;
    return volume < errorThreshold;
  }

  bool getStatus() {
    return volume < errorThreshold;
  }

  float getVolume() {
    return volume;
  }
};


//Monitors the vehicle health. 
class HealthMonitor {
 public:
  explicit HealthMonitor(rclcpp::Node * node);

  // Run all health checks, publish and return the health state
  int8_t update(bool ignore_health_check);

  // Health state from the last call to update()
  int8_t getHealth() const;

  // End an abort before abort_recovery_time has passed
  void cancelAbort() { aborted = false; }

  //Settings
  void setDiveDepthThreshold(float value) { dive_depth_threshold = value; }
  float getDiveDepthThreshold() const { return dive_depth_threshold; }

  void setAltitudeLimit(float value) { altitude_limit = value; }
  float getAltitudeLimit() const { return altitude_limit; }

  void setAltitudeLimitAtSpeed(float value) { altitude_limit_at_speed = value; }
  float getAltitudeLimitAtSpeed() const { return altitude_limit_at_speed; }

  void setMaxDiveTime(double value) { max_diveTime = value; }
  double getMaxDiveTime() const { return max_diveTime; }

  void setMaxDepth(float value) { max_depth = value; }
  float getMaxDepth() const { return max_depth; }

  void setAbortRecoveryTime(float value) { abort_recovery_time = value; }
  float getAbortRecoveryTime() const { return abort_recovery_time; }

 private:
  //Settings
  float dive_depth_threshold = 1.0; //m, positive down (smarc/depth)
  float altitude_limit = 0.5; //(ENU)
  float altitude_limit_at_speed = 1.5; //(ENU)
  double max_diveTime = 1800; //s
  float max_depth = 12; //m, positive down (smarc/depth)
  float abort_recovery_time = 300; //5 min

  rclcpp::Node * _node; // Owning node, outlives this object

  int8_t _health = smarc_msgs::msg::Topics::VEHICLE_HEALTH_WAITING;
  
  //abort recovers by itself for now
  bool aborted = false;
  double abort_start_time; //s, ROS time

  // Subscribers
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr _odom_sub;
  rclcpp::Subscription<smarc_msgs::msg::GeofenceStatusStamped>::SharedPtr _geofence_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr _depth_sub;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr _altitude_sub;
  rclcpp::Subscription<std_msgs::msg::Empty>::SharedPtr _abort_sub;

  // Publishers
  rclcpp::Publisher<std_msgs::msg::Int8>::SharedPtr _health_pub;


  // messages
  nav_msgs::msg::Odometry odom_message;
  bool odom_received = false; // True if we have received at least one odom message
  bool odom_updated = false; // True if we have received an upate since last check

  smarc_msgs::msg::GeofenceStatusStamped geofence_message;
  bool geofence_received = false;
  bool geofence_updated = false;

  std_msgs::msg::Float32 altitude_message;
  bool altitude_received = false;
  bool altitude_updated = false;

  std_msgs::msg::Float32 depth_message;
  bool depth_received = false;
  bool depth_updated = false;
  double dive_start_time; //s, ROS time

  //Error buckets
  ErrorBucket odom_value_error_bucket;
  ErrorBucket odom_time_error_bucket;
  ErrorBucket depth_value_error_bucket;
  ErrorBucket depth_time_error_bucket;
  ErrorBucket altitude_value_error_bucket;
  ErrorBucket altitude_time_error_bucket;
  ErrorBucket geofence_time_error_bucket;

  // Callbacks
  void odomCallback(const nav_msgs::msg::Odometry msg);
  void depthCallback(const std_msgs::msg::Float32 msg);
  void altitudeCallback(const std_msgs::msg::Float32 msg);
  void geofenceCallback(const smarc_msgs::msg::GeofenceStatusStamped msg);
  void abortCallback(const std_msgs::msg::Empty msg);
};

#endif  // LOLO_CAPTAIN_CPP__HEALTH_MONITOR_HPP_
