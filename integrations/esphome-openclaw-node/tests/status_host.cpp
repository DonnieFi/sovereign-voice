#include <cassert>
#include <cstdlib>
#include <cstring>
#include <string>
#include "cJSON.h"
#include "openclaw_node.h"

int64_t clock_us = 123456000;
namespace esphome::network { bool online = false; }
struct esp_openclaw_node {};
static esp_openclaw_node node;
static esp_openclaw_node_command_t command{};
static esp_openclaw_node_event_cb_t callback;
static void *context;
static unsigned connects = 0;
static auto expected_source = ESP_OPENCLAW_NODE_CONNECT_SOURCE_SETUP_CODE;
static esp_err_t submit_result = ESP_OK;
static const char *saved_url = nullptr;
static unsigned capabilities = 0, commands = 0;

void esp_openclaw_node_config_init_default(esp_openclaw_node_config_t *config) { *config = {}; }
esp_err_t esp_openclaw_node_create(const esp_openclaw_node_config_t *config, esp_openclaw_node_handle_t *out) {
  assert(std::strcmp(config->device_family, "waveshare-esp32-s3-audio") == 0);
  callback = config->event_cb;
  context = config->event_user_ctx;
  *out = &node;
  return ESP_OK;
}
esp_err_t esp_openclaw_node_register_capability(esp_openclaw_node_handle_t, const char *capability) {
  ++capabilities;
  assert(std::strcmp(capability, "device") == 0);
  return ESP_OK;
}
esp_err_t esp_openclaw_node_register_command(esp_openclaw_node_handle_t, const esp_openclaw_node_command_t *value) {
  ++commands;
  command = *value;
  return ESP_OK;
}
esp_err_t esp_openclaw_node_destroy(esp_openclaw_node_handle_t) { return ESP_OK; }
esp_err_t esp_openclaw_node_request_connect(esp_openclaw_node_handle_t, const esp_openclaw_node_connect_request_t *req) {
  ++connects;
  assert(req->source == expected_source);
  if (expected_source == ESP_OPENCLAW_NODE_CONNECT_SOURCE_SAVED_SESSION) {
    assert(!req->value && !req->gateway_uri);
  } else if (expected_source == ESP_OPENCLAW_NODE_CONNECT_SOURCE_SETUP_CODE) {
    assert(!req->gateway_uri && std::strcmp(req->value, "fixture") == 0);
  } else {
    assert(std::strcmp(req->gateway_uri, "wss://example/") == 0);
    assert(std::strcmp(req->value, "fixture-device-token") == 0);
  }
  if (submit_result != ESP_OK) return submit_result;
  callback(&node, ESP_OPENCLAW_NODE_EVENT_CONNECTED, nullptr, context);
  return ESP_OK;
}
esp_err_t esp_openclaw_node_request_disconnect(esp_openclaw_node_handle_t) {
  // The worker finished disconnecting just before the queue rejected our redundant request.
  callback(&node, ESP_OPENCLAW_NODE_EVENT_DISCONNECTED, nullptr, context);
  return ESP_ERR_INVALID_ARG;
}
bool esp_openclaw_node_has_saved_session(esp_openclaw_node_handle_t) { return saved_url != nullptr; }
char *esp_openclaw_node_dup_gateway_uri(esp_openclaw_node_handle_t) { return strdup(saved_url); }

int main() {
  using esphome::network::online;
  esphome::openclaw_node::NativeNode adapter;
  adapter.setup();
  assert(capabilities == 1 && commands == 1);
  assert(std::strcmp(command.name, "device.status") == 0 && command.context == &adapter);

  auto invoke = [&](const std::string &params, char **out, esp_openclaw_node_error_t *error) {
    return command.handler(&node, command.context, params.c_str(), params.size(), out, error);
  };
  for (const std::string params : {"{}", " { } "}) {
    char *out = nullptr;
    esp_openclaw_node_error_t error{};
    assert(invoke(params, &out, &error) == ESP_OK);
    auto *payload = cJSON_Parse(out);
    assert(payload != nullptr && cJSON_GetArraySize(payload) == 8);
    auto field = [&](const char *name) { return cJSON_GetObjectItemCaseSensitive(payload, name); };
    assert(std::strcmp(cJSON_GetStringValue(field("board")), "waveshare-esp32-s3-audio") == 0);
    assert(std::strcmp(cJSON_GetStringValue(field("audio_owner")), "esphome-ha-assist") == 0);
    assert(cJSON_GetNumberValue(field("uptime_ms")) == 123456);
    assert(cJSON_GetNumberValue(field("internal_free_bytes")) == 50000);
    assert(cJSON_GetNumberValue(field("internal_min_free_bytes")) == 45000);
    assert(cJSON_GetNumberValue(field("internal_largest_free_bytes")) == 20000);
    assert(cJSON_GetNumberValue(field("psram_free_bytes")) == 5000000);
    assert(cJSON_IsFalse(field("native_audio_commands")));
    cJSON_Delete(payload);
    std::free(out);
  }

  for (const auto &params : {std::string(), std::string("[]"), std::string("{\"led\":true}"),
                             std::string("{"), std::string("{}!"), std::string(65, ' ') + "{}"}) {
    char *out = nullptr;
    esp_openclaw_node_error_t error{};
    assert(invoke(params, &out, &error) == ESP_ERR_INVALID_ARG);
    assert(out == nullptr && std::strcmp(error.code, "INVALID_REQUEST") == 0);
  }

  adapter.set_gateway_url("wss://example/");
  adapter.set_setup_code("fixture");
  adapter.update();
  assert(connects == 0);
  online = true;
  adapter.update();
  assert(connects == 1);
  expected_source = ESP_OPENCLAW_NODE_CONNECT_SOURCE_SAVED_SESSION;
  saved_url = "wss://example/";
  online = false;
  adapter.update();
  online = true;
  clock_us += 29999000;
  adapter.update();
  assert(connects == 1);
  clock_us += 1000;
  adapter.update();
  assert(connects == 2);
}
