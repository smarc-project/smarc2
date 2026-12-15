// GentlerServiceServer against a real rclcpp client in the same process.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>

#include "rclcpp/rclcpp.hpp"
#include "smarc_action_base_cpp/gentler_service_server.hpp"

using smarc_action_base_cpp::GentlerServiceServer;
using BaseService = GentlerServiceServer::BaseService;
using SetVerdict = GentlerServiceServer::SetVerdict;
using namespace std::chrono_literals;

class GentlerServiceServerTest : public ::testing::Test {
 protected:
  void SetUp() override {
    node_ = std::make_shared<rclcpp::Node>("gentler_service_server_test");
    executor_.add_node(node_);
    spinner_ = std::thread([this] { executor_.spin(); });
  }

  void TearDown() override {
    executor_.cancel();
    spinner_.join();
    server_.reset();
  }

  void start_server(GentlerServiceServer::OnSetReceived on_set) {
    server_ = std::make_unique<GentlerServiceServer>(node_, "reasons",
                                                     std::move(on_set));
    client_ = node_->create_client<BaseService>("reasons");
    ASSERT_TRUE(client_->wait_for_service(5s));
  }

  BaseService::Response::SharedPtr call(const std::string &params) {
    auto request = std::make_shared<BaseService::Request>();
    request->task_uuid = "1234";
    request->params = params;
    auto response = client_->async_send_request(request);
    EXPECT_EQ(response.future.wait_for(5s), std::future_status::ready);
    return response.future.get();
  }

  std::string failure_reason(const std::string &params) {
    const auto response = call(params);
    EXPECT_FALSE(response->accepted);
    return response->failure_reason;
  }

  rclcpp::Node::SharedPtr node_;
  rclcpp::executors::MultiThreadedExecutor executor_;
  std::thread spinner_;
  std::unique_ptr<GentlerServiceServer> server_;
  rclcpp::Client<BaseService>::SharedPtr client_;
};

TEST_F(GentlerServiceServerTest, AnAcceptedSetHasNoReason) {
  start_server([](const auto &) { return true; });
  const auto response = call("{}");
  EXPECT_TRUE(response->accepted);
  EXPECT_EQ(response->failure_reason, "");
}

TEST_F(GentlerServiceServerTest, ARefusalSendsItsReason) {
  start_server([](const auto &) { return SetVerdict{false, "Ceiling below floor."}; });
  EXPECT_EQ(failure_reason("{}"), "Ceiling below floor.");
}

TEST_F(GentlerServiceServerTest, ABareRefusalSendsMissingReason) {
  start_server([](const auto &) { return false; });
  EXPECT_EQ(failure_reason("{}"), GentlerServiceServer::MISSING_REASON);
}

TEST_F(GentlerServiceServerTest, ParamsThatAreNotAJsonObjectAreRefused) {
  start_server([](const auto &) { return true; });
  const std::string not_json = std::string(GentlerServiceServer::NOT_VALID_JSON_REASON) + " ";
  EXPECT_EQ(failure_reason("not json").rfind(not_json, 0), 0u);
  EXPECT_EQ(failure_reason("[1, 2]"), GentlerServiceServer::PARAMS_NOT_A_JSON_OBJECT_REASON);
}

TEST_F(GentlerServiceServerTest, AThrowRefusesEveryLaterCall) {
  std::atomic_bool throw_error{true};
  start_server([&throw_error](const auto &) -> SetVerdict {
    if (throw_error) {
      throw std::runtime_error("boom");
    }
    return true;
  });
  EXPECT_EQ(failure_reason("{}"), "on_set_received raised: boom");

  throw_error = false;
  EXPECT_EQ(failure_reason("{}"), GentlerServiceServer::FAILED_REASON);
}

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  ::testing::InitGoogleTest(&argc, argv);
  const int code = RUN_ALL_TESTS();
  rclcpp::shutdown();
  return code;
}
