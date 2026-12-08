/**
 * @author Niklas Rolleberg
 * @author_email nrol@kth.se
 */
#include "rclcpp/rclcpp.hpp"
#include "lolo_captain_cpp/lolo_captain.hpp"

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<LoloCaptain>());
  rclcpp::shutdown();

  return 0;
}
