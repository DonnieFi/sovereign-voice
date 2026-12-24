"""Generate exact-board ESPHome sources offline using a private fixture and cache copy."""
import base64
import json
import os
from pathlib import Path
import shutil
import socket
import sys

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "integrations/esphome-openclaw-node/.build"
if OUT.is_symlink():
    raise SystemExit("Offline build directory must be local to the checkout")
OUT.mkdir(exist_ok=True)
BASELINE = Path(os.getenv("SOVEREIGN_BASELINE_CACHE",
                          ROOT / "firmware/.esphome"))
# Model references are relative to the generated top-level YAML.
sys.path.insert(0, str(ROOT / "scripts"))
from firmware_assets import stage
stage(BASELINE, offline=True)
for directory in ("wake-words", "assets"):
    target = OUT / directory
    source = ROOT / "firmware" / directory
    if not target.is_symlink() and not target.exists():
        target.symlink_to(source, target_is_directory=True)
    if target.resolve() != source.resolve():
        raise SystemExit(f"Unexpected {directory} path in build directory")
CACHE = OUT / "esphome-cache"
for name in ("external_components",):
    source = BASELINE / name
    if not source.is_dir():
        raise SystemExit(f"Missing ESPHome offline cache: {source}")
    shutil.copytree(source, CACHE / name, dirs_exist_ok=True, symlinks=True,
                    ignore=shutil.ignore_patterns(".git"))
os.environ["ESPHOME_DATA_DIR"] = str(CACHE)
os.environ["GIT_OPTIONAL_LOCKS"] = "0"
NATIVE = Path(os.getenv("SOVEREIGN_NATIVE_SOURCE", ROOT.parent / "esp-openclaw-node"))


def no_network(*args, **kwargs):
    raise RuntimeError("network prohibited for this source/codegen test")


socket.socket.connect = no_network
socket.create_connection = no_network
from esphome import git
from esphome.core import CORE, EsphomeError
from esphome.yaml_util import load_listeners


def cached_git_only(*, url, ref=None, domain, subpath=None, **kwargs):
    path = git._repo_entry_dir(git._cache_key(url, ref), domain, subpath)
    if not path.is_dir():
        raise EsphomeError(f"offline cache missing for {domain}; no clone/download allowed")
    return path, None


git.clone_or_update = cached_git_only
code = base64.urlsafe_b64encode(json.dumps({"url": "wss://gateway.example.invalid/", "bootstrapToken": "fixture-not-a-credential"}).encode()).decode().rstrip("=")
fixture_secrets = OUT / "secrets.yaml"
if fixture_secrets.is_symlink():
    raise SystemExit("Offline secrets fixture must not be a symlink")


def fixture_secrets_only(filename: Path) -> None:
    # ESPHome probes for secrets beside an include first. Reject those probes
    # before opening a file so the loader falls back to our synthetic fixture.
    if filename.name == fixture_secrets.name and filename != fixture_secrets:
        raise EsphomeError("Adjacent secrets are unavailable in offline fixture mode")


load_listeners.append(fixture_secrets_only)
fixture_secrets.write_text('wifi_ssid: "validation-only"\nwifi_password: "validation-only"\nap_password: "validation-only"\napi_encryption_key: "AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA="\n')
config_path = OUT / "validate.yaml"
config_path.write_text(f'''
substitutions:
  name: native-node-validation
packages:
  baseline: !include {ROOT}/firmware/sovereign-voice.yaml
esphome:
  build_path: {OUT}/generated
external_components:
  - source:
      type: local
      path: {ROOT}/integrations/esphome-openclaw-node/components
    components: [openclaw_node]
openclaw_node:
  board_profile: waveshare-esp32-s3-audio
  official_source: {NATIVE}
  gateway_url: wss://gateway.example.invalid/
  display_name: "Offline source candidate"
  setup_code: {code}
''')
CORE.config_path = config_path
from esphome.config import read_config
config = read_config({}, skip_external_update=True)
if config is None:
    raise SystemExit("full exact-board validation failed")
from esphome.__main__ import generate_cpp_contents, write_cpp_file
from esphome.build_gen.espidf import write_project
from offline_configure import IDF, IDF_VERSION
CORE.config = config
generate_cpp_contents(config)
ret = write_cpp_file()
if ret == 0:
    # ESPHome's codegen-only write intentionally omits the builtin requirements.
    # Restore the normal final CMake write, using its cached S3 discovery result.
    idf = IDF / f"frameworks/{IDF_VERSION}"
    builtins = json.loads((idf / ".esphome_component_lists/esp32s3.json").read_text())
    if not builtins or any(not (idf / "components" / name).is_dir() for name in builtins):
        raise SystemExit("Missing or stale cached ESPHome ESP32-S3 builtin component list")
    write_project(minimal=False, builtin_components=builtins)
    # Re-resolve Kconfig choices from the ESPHome inputs, not a previous probe.
    build_path = Path(CORE.build_path)
    sdkconfig = build_path / f"sdkconfig.{CORE.name}"
    shutil.copyfile(sdkconfig.with_suffix(sdkconfig.suffix + ".esphomeinternal"), sdkconfig)
print(f"Full baseline + candidate validation/codegen exit: {ret}; output {CORE.build_path}")
raise SystemExit(ret)
