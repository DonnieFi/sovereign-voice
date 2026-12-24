# Sovereign Voice — device runbook

**Board:** Waveshare ESP32-S3-AUDIO-Board (ESP32-S3R8, 16 MB flash, 8 MB PSRAM)  
The standard firmware uses `firmware/sovereign-voice.yaml` and the audited core at `firmware/core/core.yaml`.

Supply the [local wake model](../firmware/wake-words/hey-bernie/README.md) before running the build. Stop and voice activity detection remain enabled. Hey Bernie was the wake word in the original deployment.

**Related docs:** [wake model qualification](hey-bernie-qualification-report.html) and [speaker identification](speaker-handoff-contract.md).

---

## 0. Connect the board

1. Use a **USB-C data cable** (not a charge-only cable) into the board's USB-C port.
2. On the host:

```bash
lsusb | grep -iE '303a|espressif'
ls -l /dev/ttyACM* /dev/serial/by-id/* 2>/dev/null
```

Expected: an Espressif device (`303a:...`) and `/dev/ttyACM0` (or a `/dev/serial/by-id/usb-Espressif...` link). If you only see CH340/CP210x adapters, the board is not the device enumerating — check the cable/port.

> Verify the device identity before flashing. Do not select a serial port by enumeration order.

---

## 1. Fill local secrets

From the checkout root, create a private file only if one does not exist. Use a unique random AP password and generate the API key with `openssl rand -base64 32`.

```bash
test -e firmware/secrets.yaml || install -m 600 firmware/secrets.example.yaml firmware/secrets.yaml
$EDITOR firmware/secrets.yaml
```

Required keys:

```yaml
wifi_ssid: "..."
wifi_password: "..."
ap_password: "..."                 # first-run fallback AP
api_encryption_key: "..."          # base64 32-byte key; HA will ask for this
```

Do **not** commit `firmware/secrets.yaml`. The example file is `firmware/secrets.example.yaml`.

**First-run option:** if you leave the test Wi-Fi values, the board will fail to join and start `Sovereign Voice Setup` (WPA2, password from `ap_password`). Join it from a phone/laptop and use the captive portal to enter real Wi-Fi. You can also edit the secrets and reflash.

---

## 2. Build

Use ESPHome 2026.11.x on PATH or set `ESPHOME_BIN`. The scripts stage audio assets from cache or HTTPS and verify the SHA-256 lock before building. For diagnostics only, temporarily set the wrapper logger to DEBUG, then restore INFO.

```bash
scripts/build.sh
```

This runs:

- `firmware/core/validate.py` on the core and thin config (expected `ALL GOOD`);
- `esphome compile firmware/sovereign-voice.yaml` with ESPHome 2026.11.x.

Expected: `Successfully compiled program`; no errors. Warnings about GPIO0 strapping and TCA9555 key polling are expected.

---

## 3. First flash over USB

```bash
scripts/flash.sh /dev/ttyACM0
```

If `/dev/ttyACM0` does not exist, omit the argument and let ESPHome auto-detect:

```bash
scripts/flash.sh
```

The first flash writes the bootloader/partition table/factory image. Do not power-cycle during flashing.

---

## 4. Watch the boot

```bash
scripts/logs.sh
```

Expected sequence:

- ESP-IDF boot, PSRAM init;
- Wi-Fi connect (or `Sovereign Voice Setup` AP);
- API connection to HA;
- `wake=Hey Bernie ...` when you say the wake word;
- `voice_assistant` state logs.
- A short boot chime ~4 s after power-up when HA is not connected yet (audible provisioning confirmation).

Keep this log. `tests/test_serial_acceptance.py` reads `logs/serial-latest.log` or `SERIAL_LOG`.

If the board is in AP mode:

1. Join `Sovereign Voice Setup` with `ap_password`.
2. Open `http://192.168.4.1` (captive portal should open).
3. Enter Wi-Fi SSID/password; save; the board reboots and joins your LAN.

---

## 5. Add it to Home Assistant

1. In HA: **Settings → Devices & services → Add integration → ESPHome**.
2. Host: `sovereign-voice.local` (or the IP from your router).
3. When prompted for the API encryption key, use the `api_encryption_key` value from `firmware/secrets.yaml`.
4. Open the device's **Configure** dialog and assign the Assist pipeline (STT + conversation + TTS).
5. Say the wake word. The LED ring should react; the reply should play through the onboard speaker.

If HA cannot find it, check:

```bash
getent hosts sovereign-voice.local
ping sovereign-voice.local
```

and confirm the board and HA are on the same VLAN/subnet.

---

## 6. Capture STT/TTS evidence from HA

Use an owner-only token file and a verified HTTPS address for the capture client. The SSH mode watcher does not expose the HA event bus. Only start a capture during a consented test.

```bash
HA_URL=https://ha.example.invalid python3 scripts/ha_event_capture.py --token-file "$SOVEREIGN_HA_TOKEN_FILE" --seconds 180
```

Wait for “Ready for an Assist turn” and say “Hey Bernie, what time is it?” Listen for the response. Run `scripts/test.sh` within 15 minutes of starting the capture.

The firmware sends `esphome.stt_text` and `esphome.tts_uri` with a common temporary `turn_id`. HA supplies the device ID and event time. The capture client appends a new run marker to `logs/ha-events.jsonl` and records only IDs, event types, times and whether the text or URI was present. The tests require both events from the latest capture, in order, on one device and turn, within 90 seconds. Review the audible result separately and remove the private test log when done.

---

## 7. Run the tests

```bash
scripts/test.sh
```

Test groups:

| Test file | What it proves | Needs |
|---|---|---|
| `tests/test_firmware_config.py` | pinned core, API/OTA encryption, captive portal, AEC/audio parameters, 7 LEDs, private secrets | no hardware |
| `tests/test_reply_audio.py` | short reply, silence, missing frames, stream ordering, interruptions, and meter forwarding | host C++20 compiler |
| `tests/test_serial_acceptance.py` | serial log contains `wake=Hey Bernie` and voice-assistant activity | `logs/serial-latest.log` or `SERIAL_LOG` |
| `tests/test_ha_events.py` | captured HA events contain non-empty STT text and TTS URI | `logs/ha-events.jsonl` or `EVENTS_LOG` |

Without hardware logs, the hardware tests **skip**; they do not falsely pass.

---

## 8. Acceptance checklist

Run these in order and record the result:

- [ ] Boot: cold boot 10 times; mic, LED ring, amp, Wi-Fi/API come up every time.
- [ ] Wake word: say the selected wake word; ring changes to listening.
- [ ] The `esphome.stt_text` event confirms a non-empty transcript.
- [ ] Conversation: HA `intent-end` has a spoken response.
- [ ] The matching `esphome.tts_uri` event confirms a non-empty reply URI and the speaker plays the response.
- [ ] AEC: play music/reply; say wake word during playback; it should interrupt and listen.
- [ ] AEC slot check: `AEC slot 1 level` rises during playback; slot 0/2 follow room sound; slot 3 is dead.
- [ ] Buttons: volume down / play-pause / volume up work; Play/Pause stops a ringing timer.
- [ ] Mute: HA “Microphone Mute” stops wake word; unmute restores it.
- [ ] Timer: “set a timer for 1 minute”; ring counts down; say “Stop” or press Play/Pause to silence.
- [ ] OTA: `scripts/flash.sh` over the network with OTA encryption succeeds.
- [ ] API security: a plaintext ESPHome client cannot connect; HA with the key can.
- [ ] HA heap: serial `internal free` / `min` stay above the agreed floor during a full turn.

Suggested memory floor: **≥30 KB internal free and ≥20 KB largest block** during wake/STT/TTS/AEC. If lower, reduce AEC frame/filter or move buffers to PSRAM; do not increase to 256/1024.

---

## 9. OTA updates

After the first USB flash:

```bash
scripts/flash.sh
```

ESPHome uses the OTA encryption key inherited from the API encryption key. The device must be on the same LAN and reachable at `sovereign-voice.local` or its IP.

---

## 10. Rollback

Before building, save both `firmware.ota.bin` and `firmware.factory.bin` in a
private, read-only directory. Keep a SHA-256 manifest, the matching YAML, core,
secrets, ESPHome version, build metadata and source revision. The binaries and
configuration contain credentials. Keep them out of Git.

### December 23 deployment

The 0.0.9 standard puck firmware was installed by encrypted OTA with ESPHome
2026.11.2. The encrypted API confirmed the same board and the new build.
With the [reply adapter](speaker-replies.md) on HA Core 2026.12.3, three
consecutive questions from one enrolled speaker matched before TTS began.
The puck selected orange during all three replies and turned the ring off
after each. All four colours were tested in simulation, not all in the room.

Those results apply only to the original deployment. Provide your own backups; no images, deployment logs or rollback snapshots are included.

### Verify a recovery image

Check the image hash against your own manifest, the board identity and the corresponding configuration. Rehearse recovery on a test device before relying on OTA. Do not flash a factory image through an application-only OTA path. If you cannot establish image provenance, stop.

HA rollout should add a separate voice pipeline before switching the puck.
Rollback selects the previously recorded pipeline. Preserve config
flow/pipeline values before changing them; never edit HA `.storage` live.

---

## 11. Troubleshooting

### Did the reply reach the speaker circuit?

On builds with `firmware/reply_audio.yaml`, open the puck's **Reply audio**
diagnostic sensor in HA and check its history at the time of the question.
The same summary appears under `reply_audio` at INFO. Compare the **new**
turn ID with the Assist events, not just the last sensor value. Wake chimes
and standalone announcements outside an Assist turn do not start a report.
If the puck loses its HA connection, the latest state may only be delivered
after it reconnects. No diagnostic audio, URL, words or speaker name are saved.

Example (simulated; times in milliseconds):

```text
quiet turn=1234567890abcdef window_ms=1984 sent_ms=1520 meter_ms=1984 active_ms=0 peak=8 vol=50 mute=0 amp=1
```

- `window_ms` measures the player's announcement state, **not** how long
  Assist ran. Compare `sent_ms` (announcement frames reported after successful
  writes) with the synthesized clip duration. `no_url`, `no_start` and
  `no_output` distinguish missing dispatch, missing player start, and no
  reported announcement frames. A nonzero count need not be the whole clip.
- `meter_ms` counts 8 ms analog loopback frames. `no_meter` or `partial`
  (less than 80% coverage) is insufficient evidence to diagnose silence.
  `mixed` means other media also played, so the signal cannot be attributed.
- `active_ms` counts frames at or above 32 RMS counts (idle typically ~2);
  `peak` is the maximum absolute sample. `quiet` means no such frames,
  `brief` means under 32 ms of activity, and `signal` means at least 32 ms.
  This is a diagnostic floor, not a calibrated loudness threshold. The
  loopback is after the DAC, not proof that sound reached the room. Volume
  percent, mute and amplifier settings are snapshots at the end.
- Stop, barge-in, timer, disconnect, error, supersession and timeout reports
  may contain partial counts. A missing summary is not a silent reply.

After installation, check a short local reply and a longer agent reply. Confirm
one fresh summary for each, even when Assist finishes before playback starts.
Compare with what was heard. Check that a wake chime alone does not replace the
last report. For backups of this build include `reply_audio.yaml` and
`reply_audio.h` next to the wrapper, and preserve the `core/` directory.

### Other checks

| Symptom | Check | Fix |
|---|---|---|
| No `/dev/ttyACM*` | USB cable is data-capable; board powered; `lsusb` | Replace cable; try another port; hold BOOT + tap RESET for download mode. |
| Board broadcasts `Xiaozhi-E189` / speaks Chinese | Stock Xiaozhi demo is running; its USB may be power-only or its firmware does not expose USB serial | Use a known data cable, plug directly into the host, then hold BOOT + tap RESET and check `lsusb` for `303a:*`. Do not use the Xiaozhi OTA URL for ESPHome. |
| No `Sovereign Voice Setup` AP | Board booted and Wi-Fi failed; serial log | Confirm `ap:`/`captive_portal:` compiled; check `ap_password`; reboot. |
| HA cannot connect | API encryption key; mDNS; VLAN | Use the key from `firmware/secrets.yaml`; use IP instead of `.local`; check firewall. |
| Wake word never fires | mic gain, sensitivity, selected model, mute switch | Check `Last wake word`; set **Wake word sensitivity = Very sensitive** (cutoff ~0.6–0.7), **Mic gain = 30 dB**, unmute, try Hey Bernie. If VAD sees speech but no WAKE, the cutoff is too high. |
| Wake word fires but no transcript | STT pipeline / Wyoming service | Check HA pipeline STT engine; check Parakeet/Wyoming logs; speak closer. |
| Reply is silent | volume clamp, amp enable, speaker | Check `Amplifier` switch; volume ≥0.5; confirm TTS URL is fetchable. |
| AEC ineffective | slot 1 level | Slot 1 must rise during playback; if not, AEC has no reference. Check `aec_ref_gain` and wiring. |
| Random resets | internal RAM | Read `internal free/min/largest` log; lower AEC frame/filter; reduce components. |

---

## 12. What is deliberately not in this firmware

- No Parakeet/Whisper on the device; STT/TTS/conversation run in HA or the voice server.
- No OpenClaw consult hook yet; this is the HA Assist satellite baseline.
- No speaker-ID, phone, Discord, or live mode.
- No enclosure print; the CAD assembly is reference geometry, not a printable shell.
