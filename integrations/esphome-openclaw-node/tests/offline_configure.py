"""Configure the ESPHome-generated app from pinned read-only caches, with no manager."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "integrations/esphome-openclaw-node/.build"
APP = OUT / "generated"
LOCAL = OUT / "offline_components"
BASELINE = Path(os.getenv("SOVEREIGN_BASELINE_CACHE",
                          ROOT / "firmware/.esphome"))
BASE = BASELINE / "build/sovereign-voice"
IDF = Path(os.getenv("SOVEREIGN_IDF_TOOLS", str(Path.home() / ".cache/esphome/idf")))
NATIVE = Path(os.getenv("SOVEREIGN_NATIVE_SOURCE", ROOT.parent / "esp-openclaw-node"))
IDF_VERSION = "5.5.6"
XTENSA = IDF / "tools/xtensa-esp-elf/esp-14.2.0_20260121/xtensa-esp-elf/bin"
NINJA = IDF / "tools/ninja/1.12.1/ninja"
IDF_PYTHON = IDF / f"penvs/{IDF_VERSION}/bin/python"


def offline_env():
    return dict(os.environ, IDF_PATH=str(IDF / f"frameworks/{IDF_VERSION}"),
                IDF_COMPONENT_MANAGER="0", IDF_TOOLS_PATH=str(IDF),
                IDF_PYTHON_ENV_PATH=str(IDF_PYTHON.parent.parent),
                GIT_OPTIONAL_LOCKS="0", PATH=f"{NINJA.parent}:{XTENSA}:{os.environ['PATH']}")


def load(path):
    return yaml.safe_load(path.read_text())


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise SystemExit(f"Cached/generated CMake changed; expected exactly one {old!r}")
    return source.replace(old, new)


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, *args], text=True,
                                   env=offline_env()).strip()


def main():
    LOCAL.mkdir(exist_ok=True)
    lock = load(BASE / "dependencies.lock")
    locked = lock["dependencies"]
    requested = load(APP / "src/idf_component.yml")["dependencies"]
    if lock["target"] != "esp32s3" or locked["idf"]["version"] != IDF_VERSION:
        raise SystemExit("Wrong target or IDF version in baseline lock")
    if set(requested) - {"esp-openclaw-node"} != set(lock["direct_dependencies"]):
        raise SystemExit("Generated requirements no longer match baseline dependency lock")

    paths = {}
    versions = {}
    for name, requirement in requested.items():
        if name == "esp-openclaw-node":
            continue
        spec = locked[name]
        component = name.replace("/", "__")
        source = BASE / "managed_components" / component
        if (str(requirement["version"]) != spec["version"]
                or load(source / "idf_component.yml")["version"] != spec["version"]
                or (source / ".component_hash").read_text().strip() != spec["component_hash"]):
            raise SystemExit(f"Cached component does not match baseline pin: {name}")
        paths[component] = source
        versions[name] = {"version": spec["version"], "component_hash": spec["component_hash"]}

    protocols = NATIVE / "third_party/esp-protocols"
    websocket = protocols / "components/esp_websocket_client"
    protocols_pin = "b7f3de500a4fd4b58e4248093067058959833260"
    if (git(protocols, "rev-parse", "HEAD") != protocols_pin
            or git(protocols, "status", "--porcelain", "--", "components/esp_websocket_client")):
        raise SystemExit("Requires clean official WebSocket 1.6.1 source at pinned submodule HEAD")
    native = Path(requested["esp-openclaw-node"]["path"]).resolve()
    if native != (NATIVE / "components/esp-openclaw-node").resolve():
        raise SystemExit("Unexpected generated native component path")
    if (git(NATIVE, "rev-parse", "HEAD") != "9d905d30e5499e7d0d42a566b0f6bbf5c08c42f6"
            or git(NATIVE, "status", "--porcelain", "--", "components/esp-openclaw-node")):
        raise SystemExit("Requires clean pinned native transport")
    cjson = Path.home() / ".cache/Espressif/ComponentManager/service_d92d8f1e"
    cjson /= "espressif__cjson_1.7.19~2_e7883232"
    native_dependencies = load(native / "idf_component.yml")["dependencies"]
    for name, path in (("espressif/esp_websocket_client", websocket), ("espressif/cjson", cjson)):
        version = load(path / "idf_component.yml")["version"]
        if version != native_dependencies[name]["version"]:
            raise SystemExit(f"Cached native dependency does not match its manifest: {name}")
        versions[name] = {"version": version}
    versions["idf"] = {"version": IDF_VERSION}
    versions["espressif/esp_websocket_client"]["commit"] = protocols_pin
    versions["esp-openclaw-node"] = {"commit": git(NATIVE, "rev-parse", "HEAD")}
    paths.update({"esp-openclaw-node": native, "espressif__cjson": cjson,
                  "esp_websocket_client": websocket})

    # Mirror the manager's private TFLite -> ESP-NN edge. All other non-IDF
    # baseline transitive edges are already in their audited component CMake.
    tflite_deps = locked["espressif/esp-tflite-micro"]["dependencies"]
    edge = [dep for dep in tflite_deps if dep["name"] != "idf"]
    if len(edge) != 1 or edge[0]["name"] != "espressif/esp-nn" or edge[0]["require"] != "private":
        raise SystemExit("TFLite manifest edge changed")
    nn_cmake = paths["espressif__esp-tflite-micro"] / "CMakeLists.txt"

    # ESPHome's curated sodium excludes signing. Enable those files from the
    # same source revision. sign.c provides the hash initializer the port
    # otherwise supplies separately. Do not link a competing sodium archive.
    sodium_cmake = paths["esphome__libsodium"] / "CMakeLists.txt"
    sodium_signing = (
        'libsodium/src/libsodium/crypto_sign/crypto_sign.c',
        "libsodium/src/libsodium/crypto_sign/ed25519/sign_ed25519.c",
        'libsodium/src/libsodium/crypto_sign/ed25519/ref10/keypair.c',
        'libsodium/src/libsodium/crypto_sign/ed25519/ref10/sign.c',
    )
    for filename in sodium_signing:
        if not (sodium_cmake.parent / filename).is_file():
            raise SystemExit(f"Missing cached libsodium signing source: {filename}")
    overrides = {
        "espressif__esp-tflite-micro": replace_once(
            nn_cmake.read_text(), 'PRIV_REQUIRES ${priv_req})',
            'PRIV_REQUIRES ${priv_req} espressif__esp-nn)'),
        "esphome__libsodium": replace_once(
            sodium_cmake.read_text(), '  "port/ed25519_ref10_hinit.c"',
            "\n".join(f'  "{name}"' for name in sodium_signing)),
    }
    for name, source in paths.items():
        if not (source / "CMakeLists.txt").is_file():
            raise SystemExit(f"Offline component missing at {source}")
        dest = LOCAL / name
        if name in overrides:
            dest.mkdir(exist_ok=True)
            for entry in source.iterdir():
                link = dest / entry.name
                if entry.name != "CMakeLists.txt" and not link.is_symlink():
                    link.symlink_to(entry, target_is_directory=entry.is_dir())
            (dest / "CMakeLists.txt").write_text(overrides[name])
        elif not dest.is_symlink():
            dest.symlink_to(source, target_is_directory=True)
        elif dest.resolve() != source.resolve():
            raise SystemExit(f"Stale offline cache symlink: {dest}")

    sodium_alias = LOCAL / "libsodium"
    sodium_alias.mkdir(exist_ok=True)
    (sodium_alias / "CMakeLists.txt").write_text("idf_component_register(REQUIRES esphome__libsodium)\n")
    versions["libsodium_provider"] = {
        "component": "esphome/libsodium",
        "added_sources": sodium_signing,
        "substitutes_for": f'espressif/libsodium {native_dependencies["espressif/libsodium"]["version"]}',
    }
    (OUT / "offline-dependencies.json").write_text(json.dumps(versions, indent=2) + "\n")

    cmake = APP / "CMakeLists.txt"
    src = APP / "src/CMakeLists.txt"
    dirs = 'set(EXTRA_COMPONENT_DIRS ${CMAKE_SOURCE_DIR}/src)'
    dirs_offline = f'set(EXTRA_COMPONENT_DIRS ${{CMAKE_SOURCE_DIR}}/src "{LOCAL}")'
    reqs = 'REQUIRES ${ESPHOME_PROJECT_BUILTIN_COMPONENTS}'
    direct = " ".join(name.replace("/", "__") for name in requested)
    reqs_offline = f'{reqs}\n    PRIV_REQUIRES {direct}'
    for path, old, new in [(cmake, dirs, dirs_offline), (src, reqs, reqs_offline)]:
        contents = path.read_text()
        if new not in contents:
            path.write_text(replace_once(contents, old, new))

    command = ["cmake", "-S", str(APP), "-B", str(APP / "build"), "-G", "Ninja",
               f"-DCMAKE_MAKE_PROGRAM={NINJA}", "-DIDF_TARGET=esp32s3",
               f"-DSDKCONFIG={APP}/sdkconfig.native-node-validation",
               f"-DPYTHON={IDF_PYTHON}", "-DPYTHON_DEPS_CHECKED=1", "-DCCACHE_ENABLE=0"]
    log = OUT / "offline-configure.log"
    with log.open("w") as output:
        result = subprocess.run(command, env=offline_env(), cwd=APP,
                                stdout=output, stderr=subprocess.STDOUT, check=False)
    print(f"Offline CMake exit {result.returncode}; log {log}", flush=True)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
