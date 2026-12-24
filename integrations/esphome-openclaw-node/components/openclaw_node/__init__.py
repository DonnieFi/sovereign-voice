"""Opt-in native transport only; pinned official implementation, never an audio owner."""
import base64
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import esp32, socket
from esphome.const import CONF_ID
import esphome.final_validate as fv

DEPENDENCIES = ["esp32", "wifi"]
PIN = "9d905d30e5499e7d0d42a566b0f6bbf5c08c42f6"
DOMAIN = "openclaw_node"
ns = cg.esphome_ns.namespace(DOMAIN)
NativeNode = ns.class_("NativeNode", cg.PollingComponent)


def gateway_url(value):
    value = cv.string_strict(value)
    try:
        u = urlsplit(value)
        if (not value.startswith("wss://") or not u.hostname or u.port == 0 or u.netloc.endswith(":")
                or u.username is not None or "?" in value or "#" in value
                or any(c.isspace() or not c.isprintable() for c in value)):
            raise ValueError
    except ValueError:
        raise cv.Invalid("requires wss:// with a valid host and port and no credentials, query or fragment") from None
    return value


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def auth_material(config):
    if "setup_code" in config and "device_token" in config:
        raise cv.Invalid("choose setup_code OR device_token, never both")
    if "setup_code" in config:
        try:
            code = config["setup_code"]
            raw = base64.b64decode(code + "=" * (-len(code) % 4), altchars=b"-_", validate=True)
            payload = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
            # The official decoder supports owner/shared secrets too; this adapter does NOT.
            if (not isinstance(payload, dict)
                    or set(payload) != {"url", "bootstrapToken"}
                    or not isinstance(payload["bootstrapToken"], str)
                    or not payload["bootstrapToken"].strip()
                    or "\x00" in payload["bootstrapToken"]
                    or payload["url"] != config["gateway_url"]):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise cv.Invalid("setup_code must contain only matching url and nonempty bootstrapToken (no owner token/password)") from None
    return config


def official_source(value):
    root = Path(cv.directory(value)).resolve()
    try:
        sha = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True, timeout=10).strip()
        # Check only the native component, not unrelated known-dirty third_party.
        changed = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--", "components/esp-openclaw-node"], text=True, timeout=10)
    except (subprocess.SubprocessError, OSError):
        raise cv.Invalid("cannot verify local official source pin") from None
    if sha != PIN or changed:
        raise cv.Invalid(f"requires clean components/esp-openclaw-node at {PIN}; do not reset unrelated files")
    if not (root / "components/esp-openclaw-node/include/esp_openclaw_node.h").is_file():
        raise cv.Invalid("missing official public API")
    return str(root)


def nonblank(value):
    value = cv.string_strict(value)
    if not value.strip() or "\x00" in value:
        raise cv.Invalid("expected a nonblank string without NUL characters")
    return value


CONFIG_SCHEMA = cv.All(cv.Schema({
    cv.GenerateID(): cv.declare_id(NativeNode),
    cv.Required("board_profile"): cv.one_of("waveshare-esp32-s3-audio"),
    cv.Required("official_source"): official_source,
    cv.Required("gateway_url"): gateway_url,
    cv.Required("display_name"): nonblank,
    cv.Optional("setup_code"): cv.string_strict,
    cv.Optional("device_token"): nonblank,
    cv.Optional("tls_ca_pem"): nonblank,
}).extend(cv.polling_component_schema("1s")), cv.only_with_framework("esp-idf"), auth_material, socket.consume_sockets(1, DOMAIN))


def exact_board(config):
    full = fv.full_config.get()
    hw = full["esp32"]
    if hw["variant"] != "ESP32S3" or hw["board"] != "esp32-s3-devkitc-1" or hw["flash_size"] != "16MB":
        raise cv.Invalid("candidate is only for the existing S3 AUDIO board (S3 devkit profile, 16MB)")
    for required in ("aec_speexdsp", "voice_assistant", "api", "psram"):
        if required not in full:
            raise cv.Invalid(f"candidate requires preserved baseline {required}")
    return config


FINAL_VALIDATE_SCHEMA = exact_board


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_gateway_url(config["gateway_url"]))
    cg.add(var.set_display_name(config["display_name"]))
    for field in ("setup_code", "device_token", "tls_ca_pem"):
        if field in config:
            cg.add(getattr(var, f"set_{field}")(config[field]))
    esp32.add_idf_component(name="esp-openclaw-node", path=str(Path(config["official_source"]) / "components/esp-openclaw-node"))
    # Supported ESPHome API, not an injected app_main, network init, or I2S driver.
    esp32.request_tls()
    esp32.add_idf_sdkconfig_option("CONFIG_MBEDTLS_CERTIFICATE_BUNDLE", True)
    esp32.add_idf_sdkconfig_option("CONFIG_ESP_OPENCLAW_NODE_MAX_INBOUND_MESSAGE_SIZE", 32768)
    esp32.add_src_cmake('target_link_libraries(${COMPONENT_LIB} PUBLIC idf::esp-openclaw-node)')
