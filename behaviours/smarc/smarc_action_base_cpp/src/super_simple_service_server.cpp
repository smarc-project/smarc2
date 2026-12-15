/* file: super_simple_service_server.cpp
 * description: Showcases how to use the cpp GentlerServiceServer.
 *
 * Call it with:
 *   ros2 service call /super_simple_service_cpp smarc_msgs/srv/BaseService \
 *     "{task_uuid: '1234', params: '{\"enabled\": true}'}"
 * and watch:
 *   ros2 topic echo /waraps/service_running_heartbeat
 *   ros2 topic echo /waraps/service_feedback
 */
#include <memory>
#include <string>

#include "rclcpp/rclcpp.hpp"
#include "smarc_action_base_cpp/gentler_service_server.hpp"

namespace smarc_action_base_cpp {

class SuperSimpleService {
 public:
  explicit SuperSimpleService(rclcpp::Node::SharedPtr node)
      : node_(std::move(node)),
        service_server_(node_, "super_simple_service_cpp",
                        std::bind(&SuperSimpleService::on_set_received, this,
                                  std::placeholders::_1)) {}

 private:
  using Json = GentlerServiceServer::Json;
  using SetVerdict = GentlerServiceServer::SetVerdict;

  // Check types first: a wrong type throws, and a throw locks the service.
  SetVerdict on_set_received(const Json &params) {
    RCLCPP_INFO(node_->get_logger(), "Received set: %s", params.dump().c_str());
    if (!params.contains("enabled") || !params["enabled"].is_boolean()) {
      return {false, "params needs \"enabled\": true or false"};
    }

    enabled_ = params["enabled"].get<bool>();
    service_server_.set_running(enabled_);
    service_server_.send_feedback(enabled_ ? "on" : "off");
    return true;
  }

  rclcpp::Node::SharedPtr node_;
  GentlerServiceServer service_server_;
  bool enabled_ = false;
};

}  // namespace smarc_action_base_cpp

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);

  auto node = rclcpp::Node::make_shared("super_simple_service_server_cpp");
  auto service = std::make_shared<smarc_action_base_cpp::SuperSimpleService>(node);

  // No graceful shutdown needed: a service has no goal to abort.
  rclcpp::executors::MultiThreadedExecutor executor;
  executor.add_node(node);
  executor.spin();

  executor.remove_node(node);
  service.reset();
  node.reset();

  rclcpp::shutdown();
  return 0;
}
