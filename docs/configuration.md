# Configuration and upgrades

Use [the device runbook](device-runbook.md) for hardware, [the bridge pair](../integrations/openclaw-home-assistant/README.md) for exact revisions and [the HA guide](../ha/README.md) for optional diagnostics.

| Module | Baseline | Operator action |
| --- | --- | --- |
| Firmware | Locally supplied wake model, Stop, VAD, INFO, gain limits 0.5–0.8 | Use a private secrets file, set a unique AP password, and keep API and OTA encryption enabled |
| [ASR](../integrations/wyoming-onnx-asr/README.md) | CPU Parakeet v2 INT8 on 127.0.0.1 port 10300 | Verify wrapper hash and model files |
| [Tee](../integrations/clawvoice-speaker-id/README.md) | 10301, four background tasks, five-second diagnostic lifetime | Limit access to HA, set DEVICE_ID and leave CAPTURE_USER empty |
| [Speaker replies](speaker-replies.md) | Disabled; standard ESPHome puck and HA Core 2026.12.3 | Enroll with consent, configure the per-device key and local names/colours, and verify the adapter before enabling it |
| Speaker embedder | 127.0.0.1 port 8099, SHA checks enabled, ReDimNet 0.55/0.72, SHADOW=1 | Keep local calibration private. TitaNet and speech trimming are optional |
| Piper | CPU, en_US-lessac-medium, port 10200 | Set SOVEREIGN_PIPER_URI to an HA-reachable trusted interface and SOVEREIGN_PIPER_VOICE if needed |
| HA companion | Optional speaker sensor disabled | Use per_conversation. Only Gateway-supported choices appear when connected |
| Gateway | Explicit agentId, inherited language en | Omit persistentSession with runPolicy. Use exact tool and skill lists and lightweight bootstrap |
| Family Pack | Optional member haUserId and speakerId | Clear reserved placeholders before upgrade. Only a bound HA user can unlock personal reads |
| [Puck host](../integrations/openclaw-puck-node/README.md) | Optional four commands with a five-second deadline | Configure the five PUCK_* environment values on the dedicated host |
| [Native node](../integrations/esphome-openclaw-node/README.md) | Experimental device.status only | Keep separate from the normal firmware build |

The 0.0.7 Gateway run policy supports the exact OpenClaw versions 2026.12.6-beta.1 and 2026.12.7. The optional puck host is pinned separately to 2026.12.6-beta.1. Confirm Family Pack compatibility against its own package and the deployed SDK before co-installing it.

## Local and hosted inference

Run `scripts/mode-sync.py` with aiohttp. Create a dedicated long-lived token in the HA profile, put it in a private file with mode `0600` and set `SOVEREIGN_HA_TOKEN_FILE` to that path. Use one watcher per Gateway profile. Configure exactly one HA connection.

- Set `SOVEREIGN_HA_URL` to an HTTPS base URL whose certificate is trusted by this host. Redirects are refused.
- For a local HA host without HTTPS, set `SOVEREIGN_HA_SSH_HOST` to an existing SSH alias with verified host keys and unattended access. The HA host must have Python 3 and its API on loopback port 8123. The watcher runs [a helper](../scripts/ha-mode-control.py) over SSH standard input and output. The token travels inside that connection and stays out of arguments, remote files and logs. The helper reads the two controls below and can select only the configured pipelines. It opens no listening port. The SSH account and HA token retain their own permissions. Use dedicated, restricted accounts where available.

Set `SOVEREIGN_OPENCLAW_BIN` if needed and include the correct Node executable on the service PATH. Keep `SOVEREIGN_MODE_STATE` private and writable. The default is `$HOME/.local/state/sovereign-voice/frontier.json`. The watcher stores the latest observed owner overrides and revision before switching. A failed update refreshes this snapshot on the next non-local revision. After a successful switch, a pipeline retry preserves the snapshot. Rotate the HA token before expiry and restart the watcher after changing credentials.

| Environment variable | Default |
| --- | --- |
| SOVEREIGN_TOGGLE_ENTITY | input_boolean.bernie_offline_mode |
| SOVEREIGN_PUCK_SELECT | select.sovereign_voice_assistant |
| SOVEREIGN_FRONTIER_PIPELINE | Sovereign Bernie |
| SOVEREIGN_OFFLINE_PIPELINE | Sovereign Bernie (Offline) |
| SOVEREIGN_LOCAL_MODEL | ollama/gemma4-12b:latest |

Configure local Parakeet and Piper in the local pipeline. The watcher applies the Ollama model with thinking and fast mode off. It verifies both hosts, retries failed transitions after two seconds and checks for drift each minute. A switch spans two systems and can be partially applied during an outage. Wait for verified state before use. Returning to Frontier restores saved preferences. If the watcher first encounters an already-local profile without a snapshot it restores Gateway defaults.

Local routing does not disable network tools. For a disconnected installation restrict the agent’s tools, remove hosted fallbacks and verify operation with outbound access disabled.
