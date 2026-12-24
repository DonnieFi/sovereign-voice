# Native ESP puck transport — opt-in build candidate

This source integrates the **official** `esp-openclaw-node` component into the
existing ESPHome ESP-IDF application. It is not the Linux/HA-backed node adapter,
not Room/Talk firmware and not another audio driver. It has **not been flashed,
paired or accepted on hardware**. Default firmware files are untouched.

## Current scope

- Only native `device.status`: bounded read-only uptime/heap observations. No
  shell, native audio, volume, mute or announcement commands are advertised.
- ESPHome continues owning networking, NVS initialization and microphone/AEC/
  speaker/HA Assist. Reuses official identity, pairing and saved-session APIs.
- Requires verified `wss://`, optional private CA PEM and the pinned clean native
  component at `9d905d30e5499e7d0d42a566b0f6bbf5c08c42f6`.
- Accepts bootstrap-only setup codes or an existing node device token, never an
  owner token/password or insecure/identity-header fallback. Reconnect uses the
  official saved session and refuses a silently changed Gateway URL. Authentication
  rejection requires operator attention rather than looping credentials.
- Node worker callbacks do not invoke ESPHome audio/scheduler operations. Only
  atomics cross into the ESPHome polling lifecycle.

`firmware/sovereign-voice-native-node.example.yaml` is a private-copy template
layered on the existing exact-board firmware. Do not populate secrets in Git or
publish its resulting image. Its board-profile validation checks expected
configuration, **not physical wiring or board identity**. No flashed capability
or runtime memory claim follows from code generation or compilation.

## Offline exact-board build

Build from the worktree root with the cached ESPHome 2026.11.2 environment
and ESP-IDF 5.5.6. No real Wi-Fi, API or Gateway credentials are read.
Use a fresh integration `.build/` tree for a clean build.

```sh
# In an activated ESPHome 2026.11.2 environment
py=python
export SOVEREIGN_NATIVE_SOURCE="$PWD/../esp-openclaw-node"
export SOVEREIGN_BASELINE_CACHE="$PWD/firmware/.esphome"
tests=integrations/esphome-openclaw-node/tests
"$py" "$tests/offline_generate.py"
"$py" "$tests/offline_configure.py"
"$py" -m unittest discover -s "$tests" -v
"$py" "$tests/offline_build.py" --kernel-only
"$py" "$tests/offline_build.py" -j 8
```

The generated build uses an isolated ESPHome asset cache copy. The IDF
component manager is off. The baseline component lock selects ESP-NN
1.1.2 for TFLite Micro 1.3.3~1, but in the old offline path CMake skipped
that manifest-only private dependency. The local CMake overlay restores it
and the generated app's direct requirements without global include paths
or changes to the optimized kernels. WebSocket 1.6.1 and cJSON 1.7.19~2
come from the official pinned submodule and an existing component cache,
respectively.

The offline build deliberately uses one libsodium provider. The curated
ESPHome 1.10021.12 component keeps its existing Noise/verification code,
with the bundled Ed25519 signing translation units added and its duplicate
verification-only hash initializer removed. A local `libsodium` IDF
dependency points the unmodified native transport at that provider. The
host tests exercise the actual `device.status` handler and a known Ed25519
signing/verification vector. These tests do not exercise TLS or networking.

Output is under `.build/generated/build/` relative to this directory.
`firmware.factory.bin` contains the IDF flash layout at its generated
offsets. `firmware.ota.bin` is the application image alone. These images
contain synthetic credentials and are build proof only. Exact dependency
versions and substitutions are retained in `.build/offline-dependencies.json`.

## Required before any flash or household use

Independent source/security/lifecycle review and running-image-matched retained
rollback with a verified recovery path. Then require real native pairing and exact
command approval, TLS/restart/auth/reconnect tests, simultaneous audio/Stop/AEC/
OTA/mute regression, minimum internal heap/largest-block/stack measurements under
TLS and voice load, and the physical eight-second wake-to-answer test. Status
heap readings cannot certify any of those alone.

This native transport does not select Bernie, provide household calendar/Frigate
permissions, train Hey Bernie, or change Gateway dispatch.
Check current bridge status separately. No release or public install is claimed.

## Credits

Official transport: [OpenClaw esp-openclaw-node](https://github.com/openclaw/esp-openclaw-node)
at the pin above; preserve its license and its dependencies' notices. ESPHome,
Michał's exact-board audio/AEC baseline and all other reused projects remain
credited in the repository's `CREDITS.md`. This directory's adapter is original
integration work; it does not claim authorship of the official protocol/library.
