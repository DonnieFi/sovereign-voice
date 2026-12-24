#include "openclaw_node.h"
#include <cstdlib>
#include <cstring>
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "esphome/components/network/util.h"
#include "esphome/core/log.h"

namespace esphome::openclaw_node {
static const char *const TAG = "openclaw_node";
static uint32_t now_ms() { return static_cast<uint32_t>(esp_timer_get_time() / 1000); }

void NativeNode::setup() {
  // ESPHome owns NVS, esp_netif, default event loop, Wi-Fi and ALL audio.
  esp_openclaw_node_config_t config;
  esp_openclaw_node_config_init_default(&config);
  config.display_name = display_name_.c_str();
  config.device_family = "waveshare-esp32-s3-audio";
  config.event_cb = event_;
  config.event_user_ctx = this;
  if (!tls_ca_pem_.empty()) {
    config.tls_cert_pem = tls_ca_pem_.c_str();
    config.use_cert_bundle = false;
  }
  esp_err_t err = esp_openclaw_node_create(&config, &node_);
  if (err == ESP_OK) err = esp_openclaw_node_register_capability(node_, "device");
  const esp_openclaw_node_command_t command = {"device.status", status_, this};
  if (err == ESP_OK) err = esp_openclaw_node_register_command(node_, &command);
  if (err != ESP_OK) {
    ESP_LOGE(TAG, "Native setup failed: %s (HA/audio not changed)", esp_err_to_name(err));
    if (node_ != nullptr) { esp_openclaw_node_destroy(node_); node_ = nullptr; }
    mark_failed();
  }
}

void NativeNode::event_(esp_openclaw_node_handle_t, esp_openclaw_node_event_t event, const void *data, void *ctx) {
  auto *self = static_cast<NativeNode *>(ctx);
  // Official callbacks run on its worker, never call ESPHome scheduler/audio here.
  if (event == ESP_OPENCLAW_NODE_EVENT_CONNECTED) {
    self->state_.store(READY);
    return;
  }
  if (event == ESP_OPENCLAW_NODE_EVENT_CONNECT_FAILED && data != nullptr) {
    const auto *failure = static_cast<const esp_openclaw_node_connect_failed_event_t *>(data);
    if (failure->reason == ESP_OPENCLAW_NODE_CONNECT_FAILURE_AUTH_REJECTED ||
        failure->reason == ESP_OPENCLAW_NODE_CONNECT_FAILURE_SESSION_FINALIZATION_FAILED)
      self->auth_blocked_.store(true);
  }
  self->last_terminal_ms_.store(now_ms());
  self->state_.store(IDLE);
}

void NativeNode::update() {
  if (node_ == nullptr || auth_blocked_.load()) return;
  auto state = state_.load();
  if (!network::is_connected()) {
    // A worker callback may complete before request_disconnect returns.
    if ((state == READY || state == CONNECTING) && state_.compare_exchange_strong(state, DISCONNECTING)) {
      if (esp_openclaw_node_request_disconnect(node_) != ESP_OK) {
        State pending = DISCONNECTING;
        state_.compare_exchange_strong(pending, state);
      }
    }
    return;
  }
  if (state != IDLE || (attempted_ && now_ms() - last_terminal_ms_.load() < 30000)) return;

  esp_openclaw_node_connect_request_t request{};
  if (esp_openclaw_node_has_saved_session(node_)) {
    char *saved_url = esp_openclaw_node_dup_gateway_uri(node_);
    bool matches = saved_url != nullptr && gateway_url_ == saved_url;
    free(saved_url);
    if (!matches) {
      ESP_LOGE(TAG, "Saved Gateway differs from provisioned URL; explicit operator reprovisioning required");
      auth_blocked_.store(true);
      return;
    }
    request.source = ESP_OPENCLAW_NODE_CONNECT_SOURCE_SAVED_SESSION;
  } else if (!bootstrap_used_ && (!setup_code_.empty() || !device_token_.empty())) {
    bootstrap_used_ = true;  // Never replay a bootstrap/explicit secret in a reconnect loop.
    if (!setup_code_.empty()) {
      request.source = ESP_OPENCLAW_NODE_CONNECT_SOURCE_SETUP_CODE;
      request.value = setup_code_.c_str();
    } else {
      request.source = ESP_OPENCLAW_NODE_CONNECT_SOURCE_DEVICE_TOKEN;
      request.gateway_uri = gateway_url_.c_str();
      request.value = device_token_.c_str();
    }
  } else {
    ESP_LOGW(TAG, "No saved node session; operator provisioning required (no owner/no-auth fallback)");
    auth_blocked_.store(true);
    return;
  }
  attempted_ = true;
  last_terminal_ms_.store(now_ms());
  state_.store(CONNECTING);  // Set before submission: terminal callback can run immediately.
  const esp_err_t err = esp_openclaw_node_request_connect(node_, &request);
  if (err != ESP_OK) {
    State pending = CONNECTING;
    state_.compare_exchange_strong(pending, IDLE);
    ESP_LOGW(TAG, "Connect submission failed: %s", esp_err_to_name(err));
  }
}

esp_err_t NativeNode::status_(esp_openclaw_node_handle_t, void *, const char *params, size_t len,
                             char **out, esp_openclaw_node_error_t *error) {
  // Read-only, bounded; reject non-empty/invalid parameters instead of accepting actions.
  if (len > 64) {
    *error = {"INVALID_REQUEST", "device.status accepts an empty object only"};
    return ESP_ERR_INVALID_ARG;
  }
  cJSON *input = cJSON_ParseWithLengthOpts(params, len + 1, nullptr, true);
  bool valid = cJSON_IsObject(input) && cJSON_GetArraySize(input) == 0;
  cJSON_Delete(input);
  if (!valid) {
    *error = {"INVALID_REQUEST", "device.status accepts an empty object only"};
    return ESP_ERR_INVALID_ARG;
  }
  cJSON *root = cJSON_CreateObject();
  if (root == nullptr) return ESP_ERR_NO_MEM;
  bool ok = cJSON_AddStringToObject(root, "board", "waveshare-esp32-s3-audio") != nullptr &&
      cJSON_AddNumberToObject(root, "uptime_ms", esp_timer_get_time() / 1000) != nullptr &&
      cJSON_AddNumberToObject(root, "internal_free_bytes", heap_caps_get_free_size(MALLOC_CAP_INTERNAL)) != nullptr &&
      cJSON_AddNumberToObject(root, "internal_min_free_bytes", heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL)) != nullptr &&
      cJSON_AddNumberToObject(root, "internal_largest_free_bytes", heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL)) != nullptr &&
      cJSON_AddNumberToObject(root, "psram_free_bytes", heap_caps_get_free_size(MALLOC_CAP_SPIRAM)) != nullptr &&
      cJSON_AddStringToObject(root, "audio_owner", "esphome-ha-assist") != nullptr &&
      cJSON_AddBoolToObject(root, "native_audio_commands", false) != nullptr;
  if (ok) *out = cJSON_PrintUnformatted(root);  // Official handler contract takes malloc-compatible ownership.
  cJSON_Delete(root);
  return ok && *out != nullptr ? ESP_OK : ESP_ERR_NO_MEM;
}

void NativeNode::on_shutdown() {
  // Best-effort queued disconnect only: do not block ESPHome safe reboot/OTA on networking.
  if (node_ != nullptr) esp_openclaw_node_request_disconnect(node_);
}
void NativeNode::dump_config() {
  ESP_LOGCONFIG(TAG, "Native node candidate: S3 AUDIO, only device.status; state=%d", int(state_.load()));
  // Do not log setup code, token, URI, PEM or peer payloads.
}
}  // namespace esphome::openclaw_node
