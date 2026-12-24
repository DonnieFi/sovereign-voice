"""Run the native status adapter and signing-provider tests without hardware."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from offline_configure import NATIVE, OUT

TESTS = Path(__file__).resolve().parent
ADAPTER = TESTS.parent / "components/openclaw_node"

STUBS = {
    "esp_err.h": """#pragma once
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_ERR_NO_MEM 0x101
#define ESP_ERR_INVALID_ARG 0x102
""",
    "esp_timer.h": """#include <cstdint>
extern int64_t clock_us;
inline int64_t esp_timer_get_time() { return clock_us; }
""",
    "esp_heap_caps.h": """#include <cstddef>
const unsigned MALLOC_CAP_INTERNAL = 1, MALLOC_CAP_SPIRAM = 2;
inline size_t heap_caps_get_free_size(unsigned caps) { return caps == MALLOC_CAP_INTERNAL ? 50000 : 5000000; }
inline size_t heap_caps_get_minimum_free_size(unsigned) { return 45000; }
inline size_t heap_caps_get_largest_free_block(unsigned) { return 20000; }
""",
    "esphome/core/log.h": """#define ESP_LOGE(...)
#define ESP_LOGW(...)
#define ESP_LOGCONFIG(...)
""",
    "esphome/components/network/util.h": """namespace esphome::network {
extern bool online;
inline bool is_connected() { return online; }
}
""",
    "esphome/core/component.h": """namespace esphome {
namespace setup_priority { inline constexpr float AFTER_WIFI = 1; }
class PollingComponent {
 public:
  virtual ~PollingComponent() = default;
  virtual float get_setup_priority() const = 0;
  virtual void setup() = 0;
  virtual void update() = 0;
  virtual void dump_config() = 0;
  virtual void on_shutdown() = 0;
  void mark_failed() {}
};
}
""",
}


class HostStatusTest(unittest.TestCase):
    def test_pinned_sodium_signing_vector(self):
        sodium = OUT / "offline_components/esphome__libsodium"
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            (tmp / "CMakeLists.txt").write_text(f'''cmake_minimum_required(VERSION 3.16)
project(host_sodium C ASM)
add_subdirectory("{sodium}" sodium)
add_executable(signing-test "{TESTS / "sodium_host.c"}")
target_link_libraries(signing-test PRIVATE esphome::sodium)
''')
            for command in (["cmake", "-S", tmp, "-B", tmp / "build"],
                            ["cmake", "--build", tmp / "build", "-j", "4"],
                            [tmp / "build/signing-test"]):
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_compiled_registration_and_handler(self):
        cjson = OUT / "offline_components/espressif__cjson/cJSON"
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            for filename, content in STUBS.items():
                path = tmp / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            subprocess.run(["cc", "-std=c99", "-c", cjson / "cJSON.c",
                            "-o", tmp / "cJSON.o"], check=True)
            subprocess.run(["c++", "-std=c++20", "-I", tmp, "-I", ADAPTER, "-I", cjson,
                            "-I", NATIVE / "components/esp-openclaw-node/include",
                            ADAPTER / "openclaw_node.cpp", TESTS / "status_host.cpp",
                            tmp / "cJSON.o", "-o", tmp / "status-test"], check=True)
            subprocess.run([tmp / "status-test"], check=True)


if __name__ == "__main__":
    unittest.main()
