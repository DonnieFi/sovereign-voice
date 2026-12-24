#pragma once
#include <atomic>
#include <string>
#include "esphome/core/component.h"
#include "esp_openclaw_node.h"

namespace esphome::openclaw_node {
class NativeNode : public PollingComponent {
 public:
  void set_gateway_url(const std::string &s) { gateway_url_ = s; }
  void set_display_name(const std::string &s) { display_name_ = s; }
  void set_setup_code(const std::string &s) { setup_code_ = s; }
  void set_device_token(const std::string &s) { device_token_ = s; }
  void set_tls_ca_pem(const std::string &s) { tls_ca_pem_ = s; }
  float get_setup_priority() const override { return setup_priority::AFTER_WIFI; }
  void setup() override;
  void update() override;
  void dump_config() override;
  void on_shutdown() override;

 protected:
  enum State { IDLE, CONNECTING, READY, DISCONNECTING };
  static void event_(esp_openclaw_node_handle_t, esp_openclaw_node_event_t, const void *, void *);
  static esp_err_t status_(esp_openclaw_node_handle_t, void *, const char *, size_t, char **, esp_openclaw_node_error_t *);
  esp_openclaw_node_handle_t node_{nullptr};
  std::atomic<State> state_{IDLE};
  std::atomic<bool> auth_blocked_{false};
  std::atomic<uint32_t> last_terminal_ms_{0};
  bool attempted_{false};
  bool bootstrap_used_{false};
  std::string gateway_url_, display_name_, setup_code_, device_token_, tls_ca_pem_;
};
}  // namespace esphome::openclaw_node
