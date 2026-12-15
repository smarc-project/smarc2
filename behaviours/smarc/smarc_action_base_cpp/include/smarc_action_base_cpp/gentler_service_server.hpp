/* file: gentler_service_server.hpp
 * description: A translation of the python GentlerServiceServer to cpp, with
 * the same API and reply texts. Like the cpp GentlerActionServer, the plumbing
 * (service, heartbeats, feedback) lives in this one class.
 */
#ifndef SMARC_ACTION_BASE_CPP__GENTLER_SERVICE_SERVER_HPP_
#define SMARC_ACTION_BASE_CPP__GENTLER_SERVICE_SERVER_HPP_

#include <atomic>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <utility>

#include <nlohmann/json.hpp>

#include "rclcpp/rclcpp.hpp"
#include "smarc_msgs/srv/base_service.hpp"
#include "std_msgs/msg/string.hpp"

namespace smarc_action_base_cpp {

class GentlerServiceServer {
 public:
  using BaseService = smarc_msgs::srv::BaseService;
  using Json = nlohmann::json;

  static constexpr double HEARTBEAT_PERIOD_S = 1.0;

  // Failure reasons
  static constexpr const char *FAILED_REASON =
      "A callback of this service failed earlier. Fix it and restart the service.";
  static constexpr const char *NOT_VALID_JSON_REASON = "Params is not valid JSON:";
  static constexpr const char *PARAMS_NOT_A_JSON_OBJECT_REASON =
      "Params must be a JSON object.";
  // Sent when a refusal comes without a reason.
  static constexpr const char *MISSING_REASON = "missing reason";

  // on_set_received's answer. A bare bool converts to one with no reason.
  struct SetVerdict {
    SetVerdict(bool accepted, std::string reason = "")  // NOLINT(google-explicit-constructor)
        : accepted(accepted), reason(std::move(reason)) {}
    bool accepted;
    std::string reason;
  };

  using OnSetReceived = std::function<SetVerdict(const Json &)>;

  GentlerServiceServer(rclcpp::Node::SharedPtr node,
                       const std::string &service_name,
                       OnSetReceived on_set_received);

  ~GentlerServiceServer();

  // Copy and move guards.
  GentlerServiceServer(const GentlerServiceServer &) = delete;
  GentlerServiceServer &operator=(const GentlerServiceServer &) = delete;
  GentlerServiceServer(GentlerServiceServer &&) = delete;
  GentlerServiceServer &operator=(GentlerServiceServer &&) = delete;

  // While true, the running heartbeat is published.
  void set_running(bool running);

  // Tagged with the current request's task-uuid, else the last accepted one.
  void send_feedback(const std::string &feedback);

  // /<ns>/<service_name>, as published on the heartbeats.
  std::string service_name() const;

 private:
  void handle_set(const std::shared_ptr<BaseService::Request> request,
                  std::shared_ptr<BaseService::Response> response);
  // Refuse this call and every later one.
  void fail_forever(const std::string &reason,
                    BaseService::Response &response);
  std::string construct_service_name(const std::string &service_name) const;

  rclcpp::Node::SharedPtr node_;
  std::string service_name_;
  std_msgs::msg::String heartbeat_msg_;
  OnSetReceived on_set_received_;

  // Set when on_set_received throws; stays until restart.
  std::atomic_bool user_failure_{false};
  // send_feedback may be called from any thread.
  mutable std::mutex uuid_mutex_;
  std::string last_set_uuid_;

  rclcpp::CallbackGroup::SharedPtr callback_group_;
  rclcpp::Service<BaseService>::SharedPtr service_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr hb_pub_;
  rclcpp::TimerBase::SharedPtr hb_timer_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr running_hb_pub_;
  rclcpp::TimerBase::SharedPtr running_hb_timer_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr feedback_pub_;
};

}  // namespace smarc_action_base_cpp

#endif  // SMARC_ACTION_BASE_CPP__GENTLER_SERVICE_SERVER_HPP_
