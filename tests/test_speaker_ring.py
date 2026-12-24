"""Behavioral and C++ compilation tests for verified speaker-ring LED feedback.

Extracts the real ESPHome C++ lambdas and substitutions directly from
firmware/core/core.yaml, compiles them with g++ (-std=c++20 -Wall -Wextra -Werror)
against a lightweight ESPHome runtime stub, and exercises marker parsing,
animation compatibility, precedence, night brightness, and stale-state resets.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "firmware" / "core" / "core.yaml"
FIRMWARE = ROOT / "firmware" / "sovereign-voice.yaml"
VALIDATOR = ROOT / "firmware" / "core" / "validate.py"

SUB_REF = re.compile(r"\$\{(\w+)\}|\$(\w+)")

VALID_MARKERS = {
    "orange": "[sv:orange] ",
    "purple": "[sv:purple] ",
    "pink": "[sv:pink] ",
    "blue": "[sv:blue] ",
}

COMPATIBLE_EFFECTS = [
    "solid",
    "Pulse Slow",
    "Pulse Medium",
    "Pulse Fast",
    "Breathe",
    "Scan",
    "Spinner",
    "Comet",
    "Twinkle",
]

OVERRIDING_EFFECTS = [
    "Wipe",
    "Random Twinkle",
    "Fireworks",
    "Fire",
    "Rainbow Slow",
    "Rainbow Fast",
]


def _load_core_yaml() -> dict:
    """Parse firmware/core/core.yaml while preserving !lambda string values."""

    class PreserveTagLoader(yaml.SafeLoader):
        pass

    def _keep_scalar(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node):
        if isinstance(node, yaml.ScalarNode):
            return loader.construct_scalar(node)
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node)
        return loader.construct_mapping(node)

    PreserveTagLoader.add_multi_constructor("!", _keep_scalar)
    return yaml.load(CORE.read_text(encoding="utf-8"), Loader=PreserveTagLoader)


def _expand_subs(text: str, subs: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        key = match.group(1) or match.group(2)
        if key not in subs:
            raise KeyError(f"Unknown substitution in core.yaml: {key}")
        return str(subs[key])

    return SUB_REF.sub(repl, text)


def _find_by_id(items: list[dict], target_id: str) -> dict:
    for item in items:
        if item.get("id") == target_id:
            return item
    raise KeyError(f"Component id '{target_id}' not found in core.yaml")


def _extract_lambdas(doc: dict) -> dict[str, str]:
    """Resolve the actual ESPHome trigger bodies, not replicas of their logic."""
    va = doc["voice_assistant"]
    actions = {a["action"]: a["then"] for a in doc["api"]["actions"]}
    mic = _find_by_id(doc["switch"], "diag_disable_mic")
    progress = va["on_intent_progress"][0]["if"]
    error = va["on_error"][1]["if"]
    quiet = error["else"][0]["if"]

    # Wake word -> unmuted -> no ringing timer -> Stop or barge-in.
    unmuted = doc["micro_wake_word"]["on_wake_word_detected"][1]["if"]["then"]
    stop = unmuted[0]["if"]["else"][0]["if"]
    barge = stop["else"][0]["if"]["else"]

    def body(action: dict) -> str:
        return _expand_subs(action["lambda"], doc["substitutions"])

    return {
        "control_leds": body(_find_by_id(doc["script"], "control_leds")["then"][0]),
        "led_set_effect_setup": body(_find_by_id(doc["script"], "led_set_effect")["then"][0]),
        **{name: body(va[name][0]) for name in (
            "on_start", "on_listening", "on_stt_vad_start", "on_stt_vad_end", "on_tts_start"
        )},
        "on_intent_cond": body(progress["condition"]),
        "on_intent_then": body(progress["then"][0]),
        "on_error_clear": body(va["on_error"][0]),
        **{f"on_error_cond_{i}": body(c) for i, c in enumerate(error["condition"]["and"])},
        "on_error_then": body(error["then"][0]),
        "on_error_else_cond": body(quiet["condition"]),
        "on_error_else_then": body(quiet["then"][0]),
        "on_end_clear": body(va["on_end"][3]),
        "on_va_connected": body(va["on_client_connected"][1]),
        "on_va_connected_phase": body(va["on_client_connected"][3]),
        "on_va_disconnected": body(va["on_client_disconnected"][1]),
        "wifi_disconnect": body(doc["wifi"]["on_disconnect"][0]),
        "api_disconnect": body(doc["api"]["on_client_disconnected"][0]),
        "start_va": body(actions["start_va"][0]["if"]["then"][0]),
        "stop_va": body(actions["stop_va"][1]),
        "diag_mic_on": body(mic["on_turn_on"][0]["if"]["then"][3]),
        "stop_wake": body(stop["then"][2]),
        "barge_in": body(barge[0]["if"]["then"][0]),
        "wake_start_assist": body(barge[2]),
    }


def _generate_harness_cpp(lambdas: dict[str, str], subs: dict[str, str]) -> str:
    """Wrap the extracted core.yaml C++ lambdas into a standalone test binary."""

    def indent(code: str, spaces: int = 4) -> str:
        pad = " " * spaces
        return "\n".join(pad + line if line else "" for line in code.splitlines())

    return f"""#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#define ESP_LOGD(tag, fmt, ...) do {{ (void)(tag); std::snprintf(log_buf, sizeof(log_buf), fmt, ##__VA_ARGS__); }} while (0)
#define ESP_LOGI(tag, fmt, ...) do {{ (void)(tag); std::snprintf(log_buf, sizeof(log_buf), fmt, ##__VA_ARGS__); }} while (0)

static char log_buf[512];

static uint32_t random_uint32() {{
  static uint32_t seq = 0x12345678u;
  seq = seq * 1664525u + 1013904223u;
  return seq;
}}

static std::string format_hex(uint32_t v) {{
  char buf[16];
  std::snprintf(buf, sizeof(buf), "%08x", v);
  return std::string(buf);
}}

struct ConnStub {{
  bool connected = true;
  bool is_connected() const {{ return connected; }}
}};

struct SwitchStub {{
  bool state = false;
}};

struct NumberStub {{
  float state = 0.8f;
}};

struct SelectStub {{
  std::string option;
  std::string current_option() const {{ return option; }}
}};

struct ColorValuesStub {{
  float r = 1.0f, g = 0.0f, b = 1.0f;
  float get_red() const {{ return r; }}
  float get_green() const {{ return g; }}
  float get_blue() const {{ return b; }}
}};

struct LightColorStub {{
  ColorValuesStub remote_values;
}};

struct VoiceAssistantStub {{
  bool running = false;
  bool is_running_or_continuous() const {{ return running; }}
}};

struct VoidScriptStub {{
  std::function<void()> fn;
  void execute() {{ if (fn) fn(); }}
}};

struct LedSetScriptStub {{
  std::function<void(const std::string &, float, float, float)> fn;
  void execute(const std::string &effect, float r, float g, float b) {{
    if (fn) fn(effect, r, g, b);
  }}
}};

struct PaintRecord {{
  bool is_on = false;
  std::string requested_effect;
  std::string light_effect;
  float r = 0.0f;
  float g = 0.0f;
  float b = 0.0f;
  float brightness = 0.0f;
}};

struct DeviceState {{
  ConnStub wifi_id;
  ConnStub api_id;
  SwitchStub timer_ringing;
  SwitchStub night_mode;
  SwitchStub timer_countdown_ring{{true}};
  NumberStub led_ring_brightness{{0.8f}};
  NumberStub night_led_brightness{{0.3f}};
  SelectStub listening_effect{{"Comet"}};
  SelectStub thinking_effect{{"Pulse Fast"}};
  SelectStub replying_effect{{"Wipe"}};
  LightColorStub ring_colour;
  VoiceAssistantStub va;

  bool improv_ble_in_progress = false;
  bool init_in_progress = false;
  bool is_timer_active = false;
  int voice_assistant_phase = {subs["voice_assist_idle_phase_id"]};
  int reply_speaker_color = {subs["speaker_ring_color_none"]};
  std::string diagnostic_turn_id;

  float led_ring_color_r = 1.0f;
  float led_ring_color_g = 0.0f;
  float led_ring_color_b = 1.0f;
  float led_ring_level = 0.8f;

  VoidScriptStub check_if_timers_active;
  VoidScriptStub control_leds;
  LedSetScriptStub led_set_effect;

  bool timers_active_fixture = false;
  int control_leds_calls = 0;
  PaintRecord last_paint;
  std::vector<PaintRecord> paints;
}};

static DeviceState state;

#define id(x) (state.x)

static void run_led_set_effect(std::string effect, float r, float g, float b) {{
{indent(lambdas["led_set_effect_setup"])}
  PaintRecord rec;
  rec.requested_effect = effect;
  if (effect == "off") {{
    rec.is_on = false;
    rec.light_effect = "off";
    rec.r = 0.0f;
    rec.g = 0.0f;
    rec.b = 0.0f;
    rec.brightness = 0.0f;
  }} else {{
    rec.is_on = true;
    rec.light_effect = effect == "solid" ? "None" : effect;
    rec.r = id(led_ring_color_r);
    rec.g = id(led_ring_color_g);
    rec.b = id(led_ring_color_b);
    rec.brightness = id(led_ring_level);
  }}
  state.last_paint = rec;
  state.paints.push_back(rec);
}}

static void run_control_leds() {{
  state.control_leds_calls++;
{indent(lambdas["control_leds"])}
}}

static void trigger_on_start() {{
{indent(lambdas["on_start"])}
}}

static void trigger_on_listening() {{
{indent(lambdas["on_listening"])}
  id(control_leds).execute();
}}

static void trigger_on_stt_vad_start() {{
{indent(lambdas["on_stt_vad_start"])}
  id(control_leds).execute();
}}

static void trigger_on_stt_vad_end() {{
{indent(lambdas["on_stt_vad_end"])}
  id(control_leds).execute();
}}

static void trigger_on_intent_progress(const std::string &x) {{
  auto cond = [&]() -> bool {{
{indent(lambdas["on_intent_cond"], 4)}
  }};
  if (cond()) {{
{indent(lambdas["on_intent_then"], 4)}
    id(control_leds).execute();
  }}
}}

static void trigger_on_tts_start(const std::string &x) {{
{indent(lambdas["on_tts_start"])}
}}

static void trigger_on_error(const std::string &code) {{
{indent(lambdas["on_error_clear"])}
  auto c0 = [&]() -> bool {{ {lambdas["on_error_cond_0"]} }};
  auto c1 = [&]() -> bool {{ {lambdas["on_error_cond_1"]} }};
  auto c2 = [&]() -> bool {{ {lambdas["on_error_cond_2"]} }};
  if (c0() && c1() && c2()) {{
{indent(lambdas["on_error_then"], 4)}
    id(control_leds).execute();
  }} else {{
    auto ec = [&]() -> bool {{ {lambdas["on_error_else_cond"]} }};
    if (ec()) {{
{indent(lambdas["on_error_else_then"], 6)}
      id(control_leds).execute();
    }}
  }}
}}

static void trigger_on_end() {{
{indent(lambdas["on_end_clear"])}
  id(control_leds).execute();
}}

static void trigger_va_connected() {{
{indent(lambdas["on_va_connected"])}
{indent(lambdas["on_va_connected_phase"])}
  id(control_leds).execute();
}}

static void trigger_va_disconnected() {{
{indent(lambdas["on_va_disconnected"])}
  id(control_leds).execute();
}}

static void trigger_wifi_disconnect() {{
  state.wifi_id.connected = false;
{indent(lambdas["wifi_disconnect"])}
  id(control_leds).execute();
}}

static void trigger_api_disconnect() {{
  state.api_id.connected = false;
{indent(lambdas["api_disconnect"])}
  id(control_leds).execute();
}}

static void trigger_api_start_va() {{
{indent(lambdas["start_va"])}
}}

static void trigger_api_stop_va() {{
{indent(lambdas["stop_va"])}
  id(control_leds).execute();
}}

static void trigger_diag_mic_on() {{
  if (!id(init_in_progress)) {{
{indent(lambdas["diag_mic_on"], 4)}
    id(control_leds).execute();
  }}
}}

static void trigger_stop_wake() {{
{indent(lambdas["stop_wake"])}
  id(control_leds).execute();
}}

static void trigger_barge_in() {{
{indent(lambdas["barge_in"])}
  id(control_leds).execute();
}}

static void trigger_wake_start_assist() {{
{indent(lambdas["wake_start_assist"])}
}}

static std::string json_escape(const std::string &s) {{
  std::string out;
  for (char c : s) {{
    if (c == '\\\\' || c == '"') out.push_back('\\\\');
    out.push_back(c);
  }}
  return out;
}}

static void print_snapshot() {{
  std::cout << std::fixed << std::setprecision(6)
            << "{{"
            << "\\"phase\\":" << state.voice_assistant_phase << ","
            << "\\"reply_speaker_color\\":" << state.reply_speaker_color << ","
            << "\\"control_leds_calls\\":" << state.control_leds_calls << ","
            << "\\"paint_count\\":" << state.paints.size() << ","
            << "\\"is_on\\":" << (state.last_paint.is_on ? "true" : "false") << ","
            << "\\"requested_effect\\":\\"" << json_escape(state.last_paint.requested_effect) << "\\","
            << "\\"light_effect\\":\\"" << json_escape(state.last_paint.light_effect) << "\\","
            << "\\"r\\":" << state.last_paint.r << ","
            << "\\"g\\":" << state.last_paint.g << ","
            << "\\"b\\":" << state.last_paint.b << ","
            << "\\"brightness\\":" << state.last_paint.brightness
            << "}}\\n";
  std::cout.flush();
}}

static std::string unescape_arg(const std::string &in) {{
  std::string out;
  for (size_t i = 0; i < in.size(); ++i) {{
    if (in[i] == '\\\\' && i + 1 < in.size()) {{
      char n = in[++i];
      if (n == 'n') out.push_back('\\n');
      else if (n == 't') out.push_back('\\t');
      else if (n == 'r') out.push_back('\\r');
      else out.push_back(n);
    }} else {{
      out.push_back(in[i]);
    }}
  }}
  return out;
}}

static void reset_state() {{
  state = DeviceState{{}};
  state.check_if_timers_active.fn = []() {{ state.is_timer_active = state.timers_active_fixture; }};
  state.control_leds.fn = run_control_leds;
  state.led_set_effect.fn = run_led_set_effect;
}}

int main() {{
  reset_state();
  std::string line;
  while (std::getline(std::cin, line)) {{
    if (line.empty()) continue;
    size_t sp = line.find(' ');
    std::string cmd = (sp == std::string::npos) ? line : line.substr(0, sp);
    std::string arg = (sp == std::string::npos) ? "" : unescape_arg(line.substr(sp + 1));

    if (cmd == "reset") {{
      reset_state();
    }} else if (cmd == "set_bool") {{
      size_t s2 = arg.find(' ');
      std::string k = arg.substr(0, s2);
      bool v = (arg.substr(s2 + 1) == "1");
      if (k == "wifi") state.wifi_id.connected = v;
      else if (k == "api") state.api_id.connected = v;
      else if (k == "improv") state.improv_ble_in_progress = v;
      else if (k == "init") state.init_in_progress = v;
      else if (k == "ringing") state.timer_ringing.state = v;
      else if (k == "timers_active") state.timers_active_fixture = v;
      else if (k == "timer_countdown_ring") state.timer_countdown_ring.state = v;
      else if (k == "night_mode") state.night_mode.state = v;
      else if (k == "va_running") state.va.running = v;
    }} else if (cmd == "set_float") {{
      size_t s2 = arg.find(' ');
      std::string k = arg.substr(0, s2);
      float v = std::stof(arg.substr(s2 + 1));
      if (k == "day_brightness") state.led_ring_brightness.state = v;
      else if (k == "night_brightness") state.night_led_brightness.state = v;
    }} else if (cmd == "set_ring_colour") {{
      std::istringstream iss(arg);
      iss >> state.ring_colour.remote_values.r
          >> state.ring_colour.remote_values.g
          >> state.ring_colour.remote_values.b;
    }} else if (cmd == "set_option") {{
      size_t s2 = arg.find(' ');
      std::string k = arg.substr(0, s2);
      std::string v = arg.substr(s2 + 1);
      if (k == "listening") state.listening_effect.option = v;
      else if (k == "thinking") state.thinking_effect.option = v;
      else if (k == "replying") state.replying_effect.option = v;
    }} else if (cmd == "set_phase") {{
      state.voice_assistant_phase = std::stoi(arg);
    }} else if (cmd == "control_leds") {{
      run_control_leds();
    }} else if (cmd == "on_start") {{
      trigger_on_start();
    }} else if (cmd == "on_listening") {{
      trigger_on_listening();
    }} else if (cmd == "on_stt_vad_start") {{
      trigger_on_stt_vad_start();
    }} else if (cmd == "on_stt_vad_end") {{
      trigger_on_stt_vad_end();
    }} else if (cmd == "on_intent_progress") {{
      trigger_on_intent_progress(arg);
    }} else if (cmd == "on_tts_start") {{
      trigger_on_tts_start(arg);
    }} else if (cmd == "on_error") {{
      trigger_on_error(arg);
    }} else if (cmd == "on_end") {{
      trigger_on_end();
    }} else if (cmd == "va_connected") {{
      trigger_va_connected();
    }} else if (cmd == "va_disconnected") {{
      trigger_va_disconnected();
    }} else if (cmd == "wifi_disconnect") {{
      trigger_wifi_disconnect();
    }} else if (cmd == "api_disconnect") {{
      trigger_api_disconnect();
    }} else if (cmd == "api_start_va") {{
      trigger_api_start_va();
    }} else if (cmd == "api_stop_va") {{
      trigger_api_stop_va();
    }} else if (cmd == "diag_mic_on") {{
      trigger_diag_mic_on();
    }} else if (cmd == "stop_wake") {{
      trigger_stop_wake();
    }} else if (cmd == "barge_in") {{
      trigger_barge_in();
    }} else if (cmd == "wake_start_assist") {{
      trigger_wake_start_assist();
    }} else if (cmd == "snapshot") {{
      print_snapshot();
      continue;
    }} else {{
      std::cerr << "Unknown command: " << cmd << "\\n";
      return 2;
    }}
    print_snapshot();
  }}
  return 0;
}}
"""


class FirmwareSim:
    """Interactive driver around the compiled core.yaml C++ test binary."""

    def __init__(self, binary: Path):
        self._binary = binary

    @staticmethod
    def _escape(text: str) -> str:
        return (
            text.replace("\\", "\\\\")
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )

    def run(self, commands: list[str]) -> list[dict]:
        payload = "\n".join(commands) + "\n"
        proc = subprocess.run(
            [str(self._binary)],
            input=payload,
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
        return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def step(self, commands: list[str]) -> dict:
        return self.run(commands)[-1]

    def tts_cmd(self, text: str) -> str:
        if text == "":
            return "on_tts_start"
        return f"on_tts_start {self._escape(text)}"


@pytest.fixture(scope="session")
def core_doc() -> dict:
    return _load_core_yaml()


@pytest.fixture(scope="session")
def sim(tmp_path_factory, core_doc: dict) -> FirmwareSim:
    compiler = shutil.which("g++")
    if not compiler:
        pytest.skip("g++ is required to compile extracted firmware C++ lambdas")
    work = tmp_path_factory.mktemp("speaker_ring_cpp")
    lambdas = _extract_lambdas(core_doc)
    src = work / "speaker_ring_harness.cpp"
    exe = work / "speaker_ring_harness"
    src.write_text(_generate_harness_cpp(lambdas, core_doc["substitutions"]), encoding="utf-8")
    result = subprocess.run(
        [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(exe)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, f"C++ compilation failed:\n{result.stderr}"
    return FirmwareSim(exe)


def _rgb(snap: dict) -> tuple[float, float, float]:
    return (snap["r"], snap["g"], snap["b"])


def _approx_rgb(actual: tuple[float, float, float], expected: tuple[float, float, float]) -> bool:
    return all(math.isclose(a, e, abs_tol=1e-4) for a, e in zip(actual, expected))


# ---------------------------------------------------------------------------
# 1. Static YAML / validator / effect-table consistency
# ---------------------------------------------------------------------------


def test_offline_esphome_validator_passes() -> None:
    proc = subprocess.run(
        [sys.executable, str(VALIDATOR), str(CORE), str(FIRMWARE)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"validate.py failed:\n{proc.stdout}\n{proc.stderr}"
    assert "WARN" not in proc.stdout
    assert "ALL GOOD" in proc.stdout


def test_reply_speaker_color_global_is_transient(core_doc: dict) -> None:
    glob = _find_by_id(core_doc["globals"], "reply_speaker_color")
    assert glob["type"] == "int"
    assert glob["restore_value"] is False
    assert _expand_subs(str(glob["initial_value"]), core_doc["substitutions"]) == "0"


def test_effect_lists_match_light_definition(core_doc: dict) -> None:
    reply_select = _find_by_id(core_doc["select"], "replying_effect")
    options = set(reply_select["options"])
    assert set(COMPATIBLE_EFFECTS) | set(OVERRIDING_EFFECTS) == options
    assert set(COMPATIBLE_EFFECTS).isdisjoint(OVERRIDING_EFFECTS)

    ring_light = _find_by_id(core_doc["light"], "status_ring")
    defined_effects: dict[str, tuple[str, dict]] = {}
    for entry in ring_light["effects"]:
        for kind, cfg in entry.items():
            defined_effects[cfg["name"]] = (kind, cfg)

    for fx in COMPATIBLE_EFFECTS:
        if fx == "solid":
            continue
        assert fx in defined_effects, f"Compatible effect '{fx}' missing from status_ring"
        kind, cfg = defined_effects[fx]
        assert kind not in ("addressable_rainbow", "addressable_color_wipe", "addressable_random_twinkle")
        if kind == "addressable_lambda":
            assert "current_color" in cfg["lambda"], f"Compatible lambda effect '{fx}' ignores current_color"

    assert "Breathe" in defined_effects
    for fx in OVERRIDING_EFFECTS:
        assert fx in defined_effects
        kind, cfg = defined_effects[fx]
        if kind == "addressable_lambda":
            assert "current_color" not in cfg["lambda"]
        elif kind == "addressable_fireworks":
            assert cfg.get("use_random_color") is True
        else:
            assert kind in ("addressable_rainbow", "addressable_color_wipe", "addressable_random_twinkle")


# ---------------------------------------------------------------------------
# 2. Exact leading marker contract and distinct colours
# ---------------------------------------------------------------------------


def test_valid_markers_map_to_four_distinct_reply_colours(sim: FirmwareSim) -> None:
    observed: dict[str, tuple[float, float, float]] = {}
    for colour, marker in VALID_MARKERS.items():
        snap = sim.step([
            "reset",
            "set_ring_colour 0.0 1.0 0.5",  # distinct user accent (mint)
            "set_option replying Comet",
            "on_start",
            "on_listening",
            "on_stt_vad_start",
            "on_stt_vad_end",
            sim.tts_cmd(f"{marker}Here is your answer."),
        ])
        assert snap["phase"] == 5
        assert snap["reply_speaker_color"] != 0
        assert snap["is_on"] is True
        assert snap["requested_effect"] == "Comet"
        assert snap["light_effect"] == "Comet"
        rgb = _rgb(snap)
        # Must differ from the configured mint accent (0.0, 0.6, 0.3).
        assert not _approx_rgb(rgb, (0.0, 0.6, 0.3)), f"{colour} fell back to user accent"
        # Must differ from error red (1,0,0) and volume green (0,1,0).
        assert not _approx_rgb(rgb, (1.0, 0.0, 0.0))
        assert not _approx_rgb(rgb, (0.0, 1.0, 0.0))
        observed[colour] = rgb

    # Verify semantic channel signatures and clear pairwise Euclidean separation.
    or_r, or_g, or_b = observed["orange"]
    assert or_r > or_g > 0.0 and or_b == 0.0
    pu_r, pu_g, pu_b = observed["purple"]
    assert pu_b > pu_r > 0.0 and pu_g == 0.0
    pi_r, pi_g, pi_b = observed["pink"]
    assert pi_r > pi_b > pi_g > 0.0
    bl_r, bl_g, bl_b = observed["blue"]
    assert bl_b > bl_g >= 0.0 and bl_r == 0.0

    names = list(observed)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            dist = math.dist(observed[a], observed[b])
            assert dist >= 0.25, f"{a} {observed[a]} and {b} {observed[b]} are too close (dist={dist:.3f})"


@pytest.mark.parametrize("marker", list(VALID_MARKERS.values()))
def test_exact_marker_with_empty_or_utf8_body_still_matches(sim: FirmwareSim, marker: str) -> None:
    for body in ("", "   ", "Café 21°C — done."):
        snap = sim.step([
            "reset",
            "on_stt_vad_end",
            sim.tts_cmd(marker + body),
        ])
        assert snap["phase"] == 5
        assert snap["reply_speaker_color"] != 0


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Hello there, the timer is set.",
        "Good morning Alex, the lights are off.",
        "Hi Sam, your reminder is ready.",
        "The sky is blue and orange today.",
        "Purple and pink flowers are blooming.",
        "[sv:orange]",
        "[sv:purple]",
        "[sv:pink]",
        "[sv:blue]",
        "[sv:orange]Hello",
        "[sv:purple]Hello",
        "[sv:pink]Hello",
        "[sv:blue]Hello",
        "[sv:orange]\tHello",
        "[sv:orange]\nHello",
        " [sv:orange] Hello",
        "\n[sv:blue] Hello",
        "Sure, [sv:orange] Hello",
        "Wait [sv:pink] there",
        "[SV:orange] Hello",
        "[sv:Orange] Hello",
        "[sv:BLUE] Hello",
        "[sv: orange] Hello",
        "[sv:orange ] Hello",
        "[ sv:orange] Hello",
        "[sv:red] Hello",
        "[sv:green] Hello",
        "[sv:yellow] Hello",
        "[sv:unknown] Hello",
        "[sv:] Hello",
        "[sv:orang] Hello",
        "[sv:oranges] Hello",
        "sv:orange Hello",
        "[sv:orange Hello",
    ],
)
def test_untagged_invalid_and_bare_name_text_uses_normal_accent(sim: FirmwareSim, text: str) -> None:
    snap = sim.step([
        "reset",
        "set_ring_colour 0.0 0.5 1.0",  # custom accent -> normalized (0.0, 0.5, 1.0), reply *0.6 -> (0.0, 0.3, 0.6)
        "set_option replying Rainbow Fast",
        "on_stt_vad_end",
        sim.tts_cmd(text),
    ])
    assert snap["phase"] == 5
    assert snap["reply_speaker_color"] == 0
    assert snap["requested_effect"] == "Rainbow Fast"
    assert snap["light_effect"] == "Rainbow Fast"
    assert _approx_rgb(_rgb(snap), (0.0, 0.3, 0.6))


# ---------------------------------------------------------------------------
# 3. Streaming TTS: on_tts_start updates ring even after on_intent_progress
# ---------------------------------------------------------------------------


def test_on_tts_start_updates_ring_after_on_intent_progress_set_replying(sim: FirmwareSim) -> None:
    snaps = sim.run([
        "reset",
        "set_ring_colour 0.0 1.0 0.0",  # green user accent
        "set_option replying Wipe",     # default replying effect (random colour)
        "on_start",
        "on_listening",
        "on_stt_vad_start",
        "on_stt_vad_end",
        "on_intent_progress http://ha.local/api/tts_proxy/stream.flac",
        sim.tts_cmd("[sv:purple] Streaming answer now."),
    ])
    after_progress = snaps[-2]
    after_tts_start = snaps[-1]

    # on_intent_progress entered replying with neutral accent & configured Wipe.
    assert after_progress["phase"] == 5
    assert after_progress["reply_speaker_color"] == 0
    assert after_progress["requested_effect"] == "Wipe"
    assert _approx_rgb(_rgb(after_progress), (0.0, 0.6, 0.0))

    # on_tts_start MUST repaint even though phase was already 5.
    assert after_tts_start["phase"] == 5
    assert after_tts_start["reply_speaker_color"] == 2
    assert after_tts_start["control_leds_calls"] == after_progress["control_leds_calls"] + 1
    assert after_tts_start["requested_effect"] == "Breathe"
    assert _approx_rgb(_rgb(after_tts_start), (0.65 * 0.6, 0.0, 1.0 * 0.6))


def test_on_intent_progress_empty_url_does_not_enter_replying(sim: FirmwareSim) -> None:
    snaps = sim.run([
        "reset",
        "on_stt_vad_end",
        "on_intent_progress",
    ])
    assert snaps[-1]["phase"] == 4
    assert snaps[-1]["control_leds_calls"] == snaps[-2]["control_leds_calls"]


def test_on_intent_progress_then_untagged_tts_stays_neutral_without_flicker(sim: FirmwareSim) -> None:
    snaps = sim.run([
        "reset",
        "set_option replying Rainbow Slow",
        "on_stt_vad_end",
        "on_intent_progress http://ha.local/api/tts_proxy/stream.flac",
        sim.tts_cmd("Neutral streaming response."),
    ])
    after_progress = snaps[-2]
    after_tts_start = snaps[-1]
    assert after_progress["phase"] == 5
    assert after_tts_start["phase"] == 5
    assert after_tts_start["reply_speaker_color"] == 0
    assert after_tts_start["requested_effect"] == "Rainbow Slow"
    assert after_tts_start["control_leds_calls"] == after_progress["control_leds_calls"]


def test_consecutive_tts_start_can_switch_or_clear_speaker_colour(sim: FirmwareSim) -> None:
    snaps = sim.run([
        "reset",
        "set_ring_colour 0.0 1.0 0.0",
        "set_option replying Wipe",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] First tagged reply."),
        sim.tts_cmd("[sv:blue] Second tagged reply."),
        sim.tts_cmd("Untagged follow-up."),
    ])
    first, second, third = snaps[-3], snaps[-2], snaps[-1]
    assert first["reply_speaker_color"] == 1
    assert first["requested_effect"] == "Breathe"
    assert second["reply_speaker_color"] == 4
    assert second["requested_effect"] == "Breathe"
    assert not _approx_rgb(_rgb(first), _rgb(second))
    assert third["reply_speaker_color"] == 0
    assert third["requested_effect"] == "Wipe"
    assert _approx_rgb(_rgb(third), (0.0, 0.6, 0.0))


# ---------------------------------------------------------------------------
# 4. Animation compatibility vs rainbow/random/fixed-palette blocking
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("effect", COMPATIBLE_EFFECTS)
def test_compatible_reply_animation_is_retained_with_speaker_colour(sim: FirmwareSim, effect: str) -> None:
    snap = sim.step([
        "reset",
        f"set_option replying {effect}",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:pink] Verified reply."),
    ])
    assert snap["phase"] == 5
    assert snap["reply_speaker_color"] == 3
    assert snap["requested_effect"] == effect
    expected_light_fx = "None" if effect == "solid" else effect
    assert snap["light_effect"] == expected_light_fx
    assert _approx_rgb(_rgb(snap), (1.0 * 0.6, 0.35 * 0.6, 0.70 * 0.6))


@pytest.mark.parametrize("effect", OVERRIDING_EFFECTS)
def test_overriding_reply_effect_falls_back_only_when_speaker_tagged(sim: FirmwareSim, effect: str) -> None:
    tagged = sim.step([
        "reset",
        "set_ring_colour 0.0 1.0 0.0",
        f"set_option replying {effect}",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:blue] Verified reply."),
    ])
    assert tagged["reply_speaker_color"] == 4
    assert tagged["requested_effect"] == "Breathe"
    assert tagged["light_effect"] == "Breathe"
    assert _approx_rgb(_rgb(tagged), (0.0, 0.35 * 0.6, 1.0 * 0.6))

    neutral = sim.step([
        "reset",
        "set_ring_colour 0.0 1.0 0.0",
        f"set_option replying {effect}",
        "on_stt_vad_end",
        sim.tts_cmd("Neutral reply."),
    ])
    assert neutral["reply_speaker_color"] == 0
    assert neutral["requested_effect"] == effect
    assert neutral["light_effect"] == effect
    assert _approx_rgb(_rgb(neutral), (0.0, 0.6, 0.0))


# ---------------------------------------------------------------------------
# 5. Night brightness, user settings, other phases, and precedence
# ---------------------------------------------------------------------------


def test_day_and_night_brightness_preserved_for_speaker_reply(sim: FirmwareSim) -> None:
    day = sim.step([
        "reset",
        "set_bool night_mode 0",
        "set_float day_brightness 0.85",
        "set_float night_brightness 0.25",
        "set_option replying Comet",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] Daytime reply."),
    ])
    assert math.isclose(day["brightness"], 0.85, abs_tol=1e-4)
    assert _approx_rgb(_rgb(day), (0.60, 0.30, 0.0))

    # Non-Pulse effect in Night mode uses night_led_brightness directly.
    night_breathe = sim.step([
        "reset",
        "set_bool night_mode 1",
        "set_float day_brightness 0.85",
        "set_float night_brightness 0.25",
        "set_option replying Rainbow Fast",  # falls back to Breathe
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] Night reply."),
    ])
    assert night_breathe["requested_effect"] == "Breathe"
    assert math.isclose(night_breathe["brightness"], 0.25, abs_tol=1e-4)
    assert _approx_rgb(_rgb(night_breathe), (0.60, 0.30, 0.0))

    # Pulse effect in Night mode preserves the existing RGB night-dimming factor.
    night_pulse = sim.step([
        "reset",
        "set_bool night_mode 1",
        "set_float day_brightness 0.85",
        "set_float night_brightness 0.25",
        "set_option replying Pulse Fast",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] Night pulse reply."),
    ])
    assert night_pulse["requested_effect"] == "Pulse Fast"
    assert math.isclose(night_pulse["brightness"], 0.25, abs_tol=1e-4)
    assert _approx_rgb(_rgb(night_pulse), (0.60 * 0.25, 0.30 * 0.25, 0.0))


def test_live_night_mode_and_effect_changes_during_tagged_reply(sim: FirmwareSim) -> None:
    snaps = sim.run([
        "reset",
        "set_float day_brightness 0.90",
        "set_float night_brightness 0.20",
        "set_option replying Comet",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:purple] Long reply."),
        "set_bool night_mode 1",
        "control_leds",
        "set_option replying Rainbow Slow",
        "control_leds",
    ])
    day_comet = snaps[-5]
    night_comet = snaps[-3]
    night_fallback = snaps[-1]

    assert day_comet["requested_effect"] == "Comet"
    assert math.isclose(day_comet["brightness"], 0.90, abs_tol=1e-4)
    assert night_comet["requested_effect"] == "Comet"
    assert math.isclose(night_comet["brightness"], 0.20, abs_tol=1e-4)
    assert _approx_rgb(_rgb(night_comet), (0.65 * 0.6, 0.0, 1.0 * 0.6))
    assert night_fallback["requested_effect"] == "Breathe"
    assert math.isclose(night_fallback["brightness"], 0.20, abs_tol=1e-4)
    assert _approx_rgb(_rgb(night_fallback), (0.65 * 0.6, 0.0, 1.0 * 0.6))


def test_precedence_preserved_for_boot_disconnect_timer_and_error(sim: FirmwareSim) -> None:
    # Timer ringing takes precedence over a tagged reply, and clearing it restores reply colour.
    snaps = sim.run([
        "reset",
        "set_ring_colour 0.0 1.0 0.0",
        "set_option replying Comet",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:blue] Reply during timer."),
        "set_bool ringing 1",
        "control_leds",
        "set_bool ringing 0",
        "control_leds",
    ])
    replying = snaps[-5]
    ringing = snaps[-3]
    resumed = snaps[-1]

    assert _approx_rgb(_rgb(replying), (0.0, 0.35 * 0.6, 1.0 * 0.6))
    assert ringing["requested_effect"] == "Pulse Fast"
    assert _approx_rgb(_rgb(ringing), (0.0, 0.6, 0.0))  # user accent, not blue
    assert resumed["requested_effect"] == "Comet"
    assert _approx_rgb(_rgb(resumed), (0.0, 0.35 * 0.6, 1.0 * 0.6))

    # init_in_progress and improv_ble and !wifi/!api take precedence over replying.
    booting = sim.step([
        "reset",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] Early."),
        "set_bool init 1",
        "control_leds",
    ])
    assert booting["requested_effect"] == "Rainbow Slow"

    improv = sim.step([
        "reset",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] Improv."),
        "set_bool improv 1",
        "control_leds",
    ])
    assert improv["requested_effect"] == "Pulse Medium"
    assert _approx_rgb(_rgb(improv), (1.0, 0.89, 0.71))

    offline = sim.step([
        "reset",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] Offline."),
        "set_bool api 0",
        "control_leds",
    ])
    assert offline["requested_effect"] == "Pulse Medium"
    assert _approx_rgb(_rgb(offline), (1.0, 0.0, 0.0))


def test_other_phases_and_timer_countdown_never_use_speaker_colour(sim: FirmwareSim) -> None:
    snaps = sim.run([
        "reset",
        "set_ring_colour 0.0 1.0 0.0",
        "set_bool timers_active 1",
        "set_bool timer_countdown_ring 1",
        "set_option listening Scan",
        "set_option thinking Spinner",
        "set_option replying Comet",
        "on_start",
        "on_listening",
        "on_stt_vad_start",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:pink] Verified reply."),
        "on_end",
    ])
    listening = snaps[-5]
    vad_start = snaps[-4]
    thinking = snaps[-3]
    replying = snaps[-2]
    after_end = snaps[-1]

    assert listening["requested_effect"] == "Scan"
    assert _approx_rgb(_rgb(listening), (0.0, 0.8, 0.0))
    assert vad_start["requested_effect"] == "Scan"
    assert _approx_rgb(_rgb(vad_start), (0.0, 0.8, 0.0))
    assert thinking["requested_effect"] == "Spinner"
    assert _approx_rgb(_rgb(thinking), (0.0, 0.6, 0.0))
    assert replying["requested_effect"] == "Comet"
    assert _approx_rgb(_rgb(replying), (1.0 * 0.6, 0.35 * 0.6, 0.70 * 0.6))
    # After reply ends, timer countdown uses normal configured accent, not pink.
    assert after_end["phase"] == 1
    assert after_end["reply_speaker_color"] == 0
    assert after_end["requested_effect"] == "Pulse Slow"
    assert _approx_rgb(_rgb(after_end), (0.0, 0.6, 0.0))


# ---------------------------------------------------------------------------
# 6. No stale carryover across abort, errors, interruption, new turn,
#    disconnect, and end
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exit_cmds", "expected_phase", "expected_effect", "expected_rgb"),
    [
        # Normal end -> idle off
        (["on_end"], 1, "off", (0.0, 0.0, 0.0)),
        # Real pipeline error -> red Pulse Fast
        (["on_error tts-failed"], 11, "Pulse Fast", (1.0, 0.0, 0.0)),
        # Ignored error during reply -> leaves replying cleanly, no red flash
        (["on_error stt-no-text-recognized"], 1, "off", (0.0, 0.0, 0.0)),
        (["on_error duplicate_wake_up_detected"], 1, "off", (0.0, 0.0, 0.0)),
        # "Stop" wake word interruption -> idle off immediately
        (["stop_wake"], 1, "off", (0.0, 0.0, 0.0)),
        # Barge-in interruption -> idle off immediately
        (["barge_in"], 1, "off", (0.0, 0.0, 0.0)),
        # HA stop_va service abort -> idle off immediately
        (["api_stop_va"], 1, "off", (0.0, 0.0, 0.0)),
        # Diagnostic mic disable -> idle off immediately
        (["diag_mic_on"], 1, "off", (0.0, 0.0, 0.0)),
        # VA client disconnect -> not_ready red
        (["va_disconnected"], 10, "Pulse Slow", (1.0, 0.0, 0.0)),
        # Wi-Fi drop -> HA unreachable red
        (["wifi_disconnect"], 5, "Pulse Medium", (1.0, 0.0, 0.0)),
        # API drop -> HA unreachable red
        (["api_disconnect"], 5, "Pulse Medium", (1.0, 0.0, 0.0)),
        # Direct new turn (e.g. continue_conversation) -> listening accent
        (["on_start", "on_listening"], 2, "Comet", (0.0, 0.8, 0.0)),
        # Direct jump to VAD start / thinking -> normal accent
        (["on_stt_vad_start"], 3, "Comet", (0.0, 0.8, 0.0)),
        (["on_stt_vad_end"], 4, "Pulse Fast", (0.0, 0.6, 0.0)),
    ],
)
def test_no_stale_carryover_after_exit_or_interruption(
    sim: FirmwareSim,
    exit_cmds: list[str],
    expected_phase: int,
    expected_effect: str,
    expected_rgb: tuple[float, float, float],
) -> None:
    cmds = [
        "reset",
        "set_ring_colour 0.0 1.0 0.0",
        "set_option replying Wipe",
        "on_start",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:orange] Verified turn one."),
        *exit_cmds,
    ]
    after_exit = sim.step(cmds)
    assert after_exit["reply_speaker_color"] == 0
    assert after_exit["phase"] == expected_phase
    assert after_exit["requested_effect"] == expected_effect
    assert _approx_rgb(_rgb(after_exit), expected_rgb)

    # Restore connectivity and run a subsequent streaming neutral turn:
    # must NEVER carry over orange from turn one.
    followup = sim.step([
        *cmds,
        "set_bool wifi 1",
        "set_bool api 1",
        "va_connected",
        "on_start",
        "on_listening",
        "on_stt_vad_end",
        "on_intent_progress http://ha.local/api/tts_proxy/turn2.flac",
        sim.tts_cmd("Neutral turn two."),
    ])
    assert followup["phase"] == 5
    assert followup["reply_speaker_color"] == 0
    assert followup["requested_effect"] == "Wipe"
    assert _approx_rgb(_rgb(followup), (0.0, 0.6, 0.0))


def test_start_va_and_wake_handoff_clear_any_lingering_speaker_color(sim: FirmwareSim) -> None:
    for cmd in ("api_start_va", "wake_start_assist"):
        snap = sim.step([
            "reset",
            "on_stt_vad_end",
            sim.tts_cmd("[sv:pink] Prior reply."),
            cmd,
        ])
        assert snap["reply_speaker_color"] == 0


def test_control_leds_defensively_clears_speaker_color_outside_reply_phase(sim: FirmwareSim) -> None:
    snap = sim.step([
        "reset",
        "on_stt_vad_end",
        sim.tts_cmd("[sv:blue] Active reply."),
        "set_phase 4",  # simulate external phase change without trigger cleanup
        "control_leds",
    ])
    assert snap["phase"] == 4
    assert snap["reply_speaker_color"] == 0
    assert snap["requested_effect"] == "Pulse Fast"
