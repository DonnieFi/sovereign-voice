![Sovereign Voice, a local-first voice satellite for ESP32-S3 and OpenClaw](docs/assets/sovereign-voice-banner.jpg)

# Sovereign Voice

**Source preview · v0.0.9 + unreleased changes** · [Version](VERSION) · [Changes](CHANGELOG.md) · [Acknowledgments](CREDITS.md)

Sovereign Voice turns a **Waveshare ESP32-S3-AUDIO-Board** into a Home Assistant Assist satellite for an existing OpenClaw agent. Home Assistant owns the Assist pipeline, and you can choose local or hosted speech and model providers. The reference build listens for **Hey Bernie**; [provide your own wake model](firmware/wake-words/hey-bernie/README.md) before building. This is a source baseline, not a prebuilt firmware release. Provisioned images, device logs, and captured household voice data are kept outside the source tree.

## What runs where

| Layer | What it does |
| --- | --- |
| **ESPHome puck** | The [AUDIO-board firmware](firmware/sovereign-voice.yaml) uses the audited ESPHome audio core with SpeexDSP echo cancellation and the on-device [local wake model](firmware/wake-words/hey-bernie). **Stop** and voice activity detection remain available. |
| **Home Assistant Assist** | Owns pipelines, device exposure, and playback. The Wyoming audio tee forwards speech to local INT8 Parakeet STT and copies audio to ReDimNet for optional speaker recognition. |
| **Home Assistant bridge** | [DonnieFi/openclaw-assist-bridge](https://github.com/DonnieFi/openclaw-assist-bridge) adds the conversation, STT and TTS entities and connects to the Gateway. |
| **OpenClaw Gateway** | [DonnieFi/openclaw-home-assistant](https://github.com/DonnieFi/openclaw-home-assistant) pairs with the bridge and routes each turn to the chosen agent. Deploy the matching **v0.0.7** source pair for this baseline. |
| **Optional household routing** | [oc-family-pack](https://github.com/DonnieFi/oc-family-pack) can map optional HA user IDs and voice speaker IDs to family members. Neither project requires the other. Only signed-in HA accounts in caller-bound per-conversation sessions can receive private reads. Speaker labels are presentation hints. |

**Frontier** mode combines local speech recognition with configured hosted services. **Offline** mode uses local Parakeet, a local Ollama model, and Wyoming Piper. The [mode switch](scripts/mode-sync.py) verifies the pipeline and model selection. This does not assert that every agent tool runs without network access. The [hybrid ESPHome/native OpenClaw node](integrations/esphome-openclaw-node/README.md) is a separate candidate, not a prerequisite or a hardware-qualified release.

## Verify the source

Use the [cross-repository checks](docs/tear-review/checks/README.md) for synthetic conversation, session, announcement and configuration tests.

Run `scripts/test.sh` in a Python environment with pytest, aiohttp, NumPy and PyYAML. Hardware checks skip unless their private inputs exist. Run the [speaker suite](integrations/clawvoice-speaker-id/README.md#tests) separately with its pinned test dependencies. In `integrations/openclaw-puck-node` run `npm test` and `npm run check:package` with npm 11 (npm 12 changed the pack report format). The [hybrid build](integrations/esphome-openclaw-node/README.md) requires ESPHome and native dependency caches.

## Set up

**Supply your own wake model before building.** This source preview excludes the private Hey Bernie weights. See the [local model instructions](firmware/wake-words/hey-bernie/README.md) for the required files. The linked qualification report describes the original model, not a substitute.

For optional name-first responses with a matching LED ring, see
[speaker-specific replies](docs/speaker-replies.md). This uses a fresh
per-question match, not the global speaker sensor.

1. Use the [device runbook](docs/device-runbook.md) to provision and build the AUDIO-board firmware. Use the [wake-word qualification report](docs/hey-bernie-qualification-report.html) for offline evidence. The [Jarvis/Bernie A/B snippet](firmware/wake-words/hey-bernie/esphome-ab-snippet.yaml) is a separate experiment, not the default wake-word list.
2. Set up Home Assistant Assist and your speech engines. The [speaker-ID integration](integrations/clawvoice-speaker-id/README.md) and [HA diagnostics](ha/README.md) are optional. The diagnostics package alone cannot personalize replies.
3. Install the [HA bridge](https://github.com/DonnieFi/openclaw-assist-bridge/blob/main/docs/INSTALL.md) and [Gateway plugin](https://github.com/DonnieFi/openclaw-home-assistant/blob/main/docs/INSTALL.md) from matching, reviewed source revisions. The public upstream releases are not the DonnieFi pair.
4. Pair the two hosts and test an explicit Assist pipeline on one device before changing any defaults.

For the mode watcher, select a [verified HTTPS or SSH connection](docs/configuration.md#local-and-hosted-inference).
Set `SOVEREIGN_HA_TOKEN_FILE` to an owner-only file containing its dedicated HA token. It uses `openclaw` on PATH, or the executable in `SOVEREIGN_OPENCLAW_BIN`.
The matched pair does not qualify a common host for optional Family
Pack co-installation. Consult each plugin’s declared host range.

See the [current architecture](docs/architecture.md), [configuration and upgrade guide](docs/configuration.md), [privacy rules](docs/privacy-and-permissions.md) and [performance checks](docs/performance.md).

## License

Sovereign Voice is available under the [MIT License](LICENSE). Retain the [upstream notices](CREDITS.md) for bundled components. External models, datasets, audio assets and dependencies have their own terms. No wake-model weights or provisioned firmware are distributed here.

## Acknowledgments

Thanks to **Vito / VACInc** for the vendored Wyoming tee and speaker-ID foundation, **Marvin** for the Waveshare voice-stack reference, **Michał Zaniewicz** for the ESPHome firmware baseline, and **Seth Ratner** for both upstream Assist bridge projects. The [full acknowledgments](CREDITS.md) distinguish incorporated work, dependencies and projects we evaluated.
