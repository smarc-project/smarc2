#include "smarc_action_base_cpp/gentler_service_server.hpp"

#include <chrono>
#include <exception>
#include <optional>
#include <rclcpp/version.h>
#include "smarc_msgs/msg/topics.hpp"

namespace smarc_action_base_cpp {

GentlerServiceServer::GentlerServiceServer(rclcpp::Node::SharedPtr node,
                                           const std::string &service_name,
                                           OnSetReceived on_set_received)
    : node_(std::move(node)),
      service_name_(construct_service_name(service_name)),
      on_set_received_(std::move(on_set_received)) {
  heartbeat_msg_.data = service_name_;

  // Calls are answered one at a time, as in python.
  callback_group_ = node_->create_callback_group(
      rclcpp::CallbackGroupType::MutuallyExclusive);

#if RCLCPP_VERSION_MAJOR >= 21  // Iron, Jazzy and newer
  service_ = node_->create_service<BaseService>(
      service_name,
      std::bind(&GentlerServiceServer::handle_set, this, std::placeholders::_1,
                std::placeholders::_2),
      rclcpp::ServicesQoS(), callback_group_);
#else // Humble. TDOO: Remove once we have left humble
  service_ = node_->create_service<BaseService>(
      service_name,
      std::bind(&GentlerServiceServer::handle_set, this, std::placeholders::_1,
                std::placeholders::_2),
      rmw_qos_profile_services_default, callback_group_);
#endif

  hb_pub_ = node_->create_publisher<std_msgs::msg::String>(
      smarc_msgs::msg::Topics::WARA_PS_SERVICE_HB_TOPIC, 5);
  hb_timer_ = rclcpp::create_timer(
      node_, node_->get_clock(), rclcpp::Duration::from_seconds(HEARTBEAT_PERIOD_S),
      [this]() { hb_pub_->publish(heartbeat_msg_); },
      callback_group_);

  running_hb_pub_ = node_->create_publisher<std_msgs::msg::String>(
      smarc_msgs::msg::Topics::WARA_PS_SERVICE_RUNNING_HB_TOPIC, 5);
  running_hb_timer_ = rclcpp::create_timer(
      node_, node_->get_clock(), rclcpp::Duration::from_seconds(HEARTBEAT_PERIOD_S),
      [this]() { running_hb_pub_->publish(heartbeat_msg_); },
      callback_group_);
  // Off until set_running(true).
  running_hb_timer_->cancel();

  feedback_pub_ = node_->create_publisher<std_msgs::msg::String>(
      smarc_msgs::msg::Topics::WARA_PS_SERVICE_FEEDBACK_TOPIC, 5);
}

GentlerServiceServer::~GentlerServiceServer() {
  // The timer callbacks hold `this`.
  if (hb_timer_) {
    hb_timer_->cancel();
  }
  if (running_hb_timer_) {
    running_hb_timer_->cancel();
  }
}

std::string GentlerServiceServer::service_name() const { return service_name_; }

void GentlerServiceServer::set_running(bool running) {
  if (running) {
    // Resetting a running timer would delay its next beat.
    if (running_hb_timer_->is_canceled()) {
      running_hb_timer_->reset();
    }
  } else {
    running_hb_timer_->cancel();
  }
}

void GentlerServiceServer::send_feedback(const std::string &feedback) {
  // ordered_json keeps the python key order.
  nlohmann::ordered_json msg_json;
  msg_json["service"] = service_name_;
  {
    std::lock_guard<std::mutex> lock(uuid_mutex_);
    msg_json["task-uuid"] = last_set_uuid_;
  }
  msg_json["feedback"] = feedback;

  std_msgs::msg::String msg;
  // ASCII-escaped like json.dumps; invalid UTF-8 is replaced, not thrown.
  msg.data = msg_json.dump(-1, ' ', true, Json::error_handler_t::replace);
  feedback_pub_->publish(msg);
}

void GentlerServiceServer::handle_set(
    const std::shared_ptr<BaseService::Request> request,
    std::shared_ptr<BaseService::Response> response) {
  response->accepted = false;
  if (user_failure_.load()) {
    response->failure_reason = FAILED_REASON;
    return;
  }

  // Malformed params are the caller's fault, so they do not latch.
  Json params;
  try {
    params = Json::parse(request->params);
  } catch (const Json::exception &error) {
    response->failure_reason =
        std::string(NOT_VALID_JSON_REASON) + " " + error.what();
    return;
  }
  if (!params.is_object()) {
    response->failure_reason = PARAMS_NOT_A_JSON_OBJECT_REASON;
    return;
  }

  // Feedback sent during the callback carries this request's uuid. Restored
  // on a refusal.
  std::string last_accepted_uuid;
  {
    std::lock_guard<std::mutex> lock(uuid_mutex_);
    last_accepted_uuid = last_set_uuid_;
    last_set_uuid_ = request->task_uuid;
  }

  std::optional<SetVerdict> verdict;
  try {
    verdict = on_set_received_(params);
  } catch (const std::exception &error) {
    RCLCPP_ERROR(node_->get_logger(),
                 "Exception in on_set_received of %s:\n %s",
                 service_name_.c_str(), error.what());
    fail_forever(std::string("on_set_received raised: ") + error.what(),
                 *response);
    return;
  } catch (...) {
    RCLCPP_ERROR(node_->get_logger(),
                 "Unknown exception in on_set_received of %s.",
                 service_name_.c_str());
    fail_forever("on_set_received raised an unknown exception.", *response);
    return;
  }

  if (!verdict->accepted) {
    {
      std::lock_guard<std::mutex> lock(uuid_mutex_);
      last_set_uuid_ = last_accepted_uuid;
    }
    response->failure_reason =
        verdict->reason.empty() ? MISSING_REASON : verdict->reason;
    return;
  }

  response->accepted = true;
}

void GentlerServiceServer::fail_forever(const std::string &reason,
                                        BaseService::Response &response) {
  // The service may be half changed; heartbeats and set_running are left as is.
  user_failure_.store(true);
  send_feedback(FAILED_REASON);
  response.failure_reason = reason;
}

std::string GentlerServiceServer::construct_service_name(
    const std::string &service_name) const {
  std::string ns = node_->get_namespace();
  if (ns == "/") {
    ns.clear();
  }
  return ns + "/" + service_name;
}

}  // namespace smarc_action_base_cpp
