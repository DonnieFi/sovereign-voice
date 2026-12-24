# HA-backed puck node — experimental source preview

An OpenClaw native plugin for four bounded Home Assistant puck commands.
The official **Linux/macOS node host** owns pairing, identity and reconnect.
This does **not** run OpenClaw on an ESP32, capture microphone audio, or add
calendar/camera/agent capabilities. Hardware and live pairing are not qualified.

## Two separate integrations

- Conversation: the existing [OpenClaw Home Assistant plugin](https://github.com/lordratner/homeassistant-assist)
  and its [HA companion](https://github.com/lordratner/openclaw-assist-bridge)
  carry HA conversations to a configured OpenClaw agent. They are independent
  MIT projects, not copied or bundled here. No claim of authorship or endorsement.
- This plugin: original HA-backed node control, independent of conversation
  transport. ESPHome/HA retains the microphone, AEC, wake detection and playback.
  It is optional and does not turn an HA satellite into a native ESP node.

Use the existing STT/tee/TTS chain if retaining speaker identification. Sharing
an agent does not imply shared private chat history or appropriate voice authority.

## Compatibility and local verification

SDK registration checked against OpenClaw **2026.12.6-beta.1** and Node 26.13.0.
Only that OpenClaw peer is declared; later/earlier releases require a fresh test.
Unit/loopback tests are not evidence of production enrollment or audible output.

From the package source:

```sh
npm test
npm run check:package
```

No dependency/model download or Gateway start is needed. SDK smoke testing uses
the existing operator-selected OpenClaw installation via `OPENCLAW_SDK_ROOT`.
Package publication and an installable registry listing are **pending**. This
package is deliberately `private: true` until release gates pass. There is no
published install command to copy yet.

## Operator setup contract (not an automatic installer)

1. Review this package through the supported OpenClaw plugin installation and
   capability-consent flow on a dedicated test node host. Do not alter the
   household's existing node identity or broad policy.
2. Provide the following environment only to that host, using its secret store.
   Entity IDs below are synthetic examples; verify your own real entities.

   | Variable | Required value |
   |---|---|
   | `PUCK_HA_URL` | HA REST origin, e.g. `https://ha.example.invalid`; no path/userinfo |
   | `PUCK_HA_TOKEN` | HA bearer credential; never an OpenClaw owner token |
   | `PUCK_MEDIA_PLAYER` | Fixed `media_player.example_puck` |
   | `PUCK_MIC_MUTE` | Fixed `switch.example_puck_microphone_mute` |
   | `PUCK_TTS` | Fixed `tts.example_engine`, supporting `tts.speak` |

   TLS verification stays enabled. HTTP is accepted **only on loopback**.
   Never send secrets to `.invalid` example hosts. Install your real internal
   CA through the host's supported trust mechanism; never disable verification.
3. Run the official node host with **exactly** this command restriction:

   ```text
   --commands sovereign.puck.status,sovereign.puck.announce,sovereign.puck.volume,sovereign.puck.mute
   ```

   Do not launch an unrestricted default host: it can expose unrelated host
   powers. Gateway reachability, signed device enrollment, command-surface
   approval and the exact command-policy allowlist are separate operator gates.
   Never auto-approve them or weaken general Gateway authentication.
4. Verify the advertised surface contains only the four commands. No automatic
   agent tools are supplied in restricted mode. Test through approved node
   invocation; `system.run` must be rejected. Verify status first; obtain consent
   before audible announcement, muting or volume changes.

## Command contract

| Command | Parameters | Result |
|---|---|---|
| `sovereign.puck.status` | `{}` | Two HA state observations; hardware freshness unverified |
| `sovereign.puck.announce` | `{"text":"Hello"}` | One `tts.speak` submission; **not** proof it was heard |
| `sovereign.puck.volume` | `{"level":0.6}` | Fixed target; HA readback confirms or explicitly remains unconfirmed |
| `sovereign.puck.mute` | `{"muted":true}` | **Microphone** mute switch, followed by HA readback |

Extra keys/targets are rejected. Volume is deliberately limited to **0.5–0.8**
for the original amplifier configuration; it is not a universal hardware limit.
Announcements accept 1–280 Unicode code points, up to 1,120 UTF-8 bytes. ASCII
control characters and unpaired surrogates are rejected. An available TTS
entity can be used before its first last-use timestamp exists. Operations
are serialized with a five-second I/O budget. There is no automatic retry.

## Safety and honest results

The HA credential may possess broader rights than this plugin's fixed command
surface. Use the narrowest actual HA service principal available and protect
node backups. Plugin scoping does not reduce the underlying token's rights.

`ha_state_confirmed` means HA returned the expected state, not a hardware receipt.
`observed_at` is REST receipt time; `source_updated_at` is HA's state timestamp,
not a device heartbeat. A timeout/disconnect after a POST has an **indeterminate
physical outcome**; cancellation cannot undo sound or a mute/volume change.

Stop the official node host to release work. Disable/uninstall only this plugin
through its supported lifecycle to roll back; preserve node identity and restore
reviewed command policy separately. No firmware, audio pipeline, unrelated
services or household agent settings are changed by registration.

## Release gates

- Public source/issue tracker and verified publication scope/maintainer.
- Sanitized allowlisted archive, matching manifest/version, license, checksums.
- Actual install/discovery, pairing, policy denial and lifecycle tests on each
  claimed release; no shell surface; HA capability/readback and audible tests.
- Conversation companion tested separately, including scoped auth, real agent
  tools, household permissions and distinct conversation histories.
- Physical wake to first meaningful answer remains **eight seconds**; measure
  idle/cold and warm independently. No beep, TTS URL or source test is a pass.

No private household recordings, models, hostnames or credentials belong in a
public report. See [SECURITY.md](SECURITY.md).
