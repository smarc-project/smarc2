// GentlerActionServer against a real rclcpp_action client in the same process.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <memory>
#include <string>
#include <thread>

#include "rclcpp/rclcpp.hpp"
#include "rclcpp_action/rclcpp_action.hpp"
#include "smarc_action_base_cpp/gentler_action_server.hpp"

using smarc_action_base_cpp::GentlerActionServer;
using BaseAction = GentlerActionServer::BaseAction;
using LoopStatus = GentlerActionServer::LoopStatus;
using LoopResult = GentlerActionServer::LoopResult;
using GoalVerdict = GentlerActionServer::GoalVerdict;
using ClientGoalHandle = rclcpp_action::ClientGoalHandle<BaseAction>;
using namespace std::chrono_literals;

class GentlerActionServerTest : public ::testing::Test {
 protected:
  void SetUp() override {
    node_ = std::make_shared<rclcpp::Node>("gentler_action_server_test");
    executor_.add_node(node_);
    spinner_ = std::thread([this] { executor_.spin(); });
  }

  void TearDown() override {
    server_.reset();
    executor_.cancel();
    spinner_.join();
  }

  void start_server(GentlerActionServer::OnGoalReceived on_goal,
                    GentlerActionServer::LoopInner loop_inner) {
    server_ = std::make_unique<GentlerActionServer>(
        node_, "reasons", std::move(on_goal), [] { return true; }, [] {},
        std::move(loop_inner), [] { return std::string("going"); },
        GentlerActionServer::Config(50.0));
    client_ = rclcpp_action::create_client<BaseAction>(node_, "reasons");
    ASSERT_TRUE(client_->wait_for_action_server(5s));
  }

  ClientGoalHandle::SharedPtr send(const std::string &goal_data) {
    BaseAction::Goal goal;
    goal.goal.data = goal_data;
    auto handle = client_->async_send_goal(goal);
    EXPECT_EQ(handle.wait_for(5s), std::future_status::ready);
    return handle.get();
  }

  ClientGoalHandle::WrappedResult result_of(
      const ClientGoalHandle::SharedPtr &handle) {
    auto result = client_->async_get_result(handle);
    EXPECT_EQ(result.wait_for(5s), std::future_status::ready);
    return result.get();
  }

  std::string failure_reason(const std::string &goal_data) {
    const auto handle = send(goal_data);
    EXPECT_NE(handle, nullptr);
    const auto result = result_of(handle);
    EXPECT_EQ(result.code, rclcpp_action::ResultCode::ABORTED);
    EXPECT_FALSE(result.result->success);
    return result.result->failure_reason;
  }

  rclcpp::Node::SharedPtr node_;
  rclcpp::executors::MultiThreadedExecutor executor_;
  std::thread spinner_;
  std::unique_ptr<GentlerActionServer> server_;
  rclcpp_action::Client<BaseAction>::SharedPtr client_;
};

TEST_F(GentlerActionServerTest, ARefusalSendsItsReason) {
  start_server([](const auto &) { return GoalVerdict{false, "Timeout too large"}; },
               [] { return LoopStatus::SUCCESS; });
  EXPECT_EQ(failure_reason("{}"), "Timeout too large");
}

TEST_F(GentlerActionServerTest, ABareRefusalSendsMissingReason) {
  start_server([](const auto &) { return false; },
               [] { return LoopStatus::SUCCESS; });
  EXPECT_EQ(failure_reason("{}"), GentlerActionServer::MISSING_REASON);
}

TEST_F(GentlerActionServerTest, AFailureSendsItsReason) {
  start_server([](const auto &) { return true; },
               [] { return LoopResult{LoopStatus::FAILURE, "Goal too far away"}; });
  EXPECT_EQ(failure_reason("{}"), "Goal too far away");
}

TEST_F(GentlerActionServerTest, ABareFailureSendsMissingReason) {
  start_server([](const auto &) { return true; },
               [] { return LoopStatus::FAILURE; });
  EXPECT_EQ(failure_reason("{}"), GentlerActionServer::MISSING_REASON);
}

TEST_F(GentlerActionServerTest, GoalDataThatIsNotAJsonObjectIsRefused) {
  start_server([](const auto &) { return true; },
               [] { return LoopStatus::SUCCESS; });
  const std::string not_json = std::string(GentlerActionServer::NOT_VALID_JSON_REASON) + " ";
  EXPECT_EQ(failure_reason("not json").rfind(not_json, 0), 0u);
  EXPECT_EQ(failure_reason("[1, 2]"), GentlerActionServer::NOT_A_JSON_OBJECT_REASON);
}

TEST_F(GentlerActionServerTest, ARefusedGoalLeavesTheRunningOneRunning) {
  std::atomic_bool finish{false};
  start_server(
      [](const auto &goal) {
        return GoalVerdict{!goal.contains("refuse"), "Not this one."};
      },
      [&finish]() -> LoopResult {
        return finish ? LoopStatus::SUCCESS : LoopStatus::RUNNING;
      });

  const auto running = send("{}");
  ASSERT_NE(running, nullptr);
  EXPECT_EQ(failure_reason(R"({"refuse": true})"), "Not this one.");

  finish = true;
  const auto result = result_of(running);
  EXPECT_EQ(result.code, rclcpp_action::ResultCode::SUCCEEDED);
  EXPECT_TRUE(result.result->success);
}

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  ::testing::InitGoogleTest(&argc, argv);
  const int code = RUN_ALL_TESTS();
  rclcpp::shutdown();
  return code;
}
