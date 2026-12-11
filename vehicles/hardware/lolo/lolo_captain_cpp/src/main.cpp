/**
 * @author Niklas Rolleberg
 * @author_email nrol@kth.se
 */
#include "rclcpp/rclcpp.hpp"
#include "lolo_captain_cpp/lolo_captain.hpp"

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  auto node = rclcpp::Node::make_shared("lolo_captain_cpp");
  auto captain = std::make_shared<LoloCaptain>(node);
  rclcpp::spin(node);
  rclcpp::shutdown();

  return 0;
}
