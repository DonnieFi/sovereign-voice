# Speaker-specific spoken replies and ring colours

This optional path is separate from the [v1 diagnostics](speaker-handoff-contract.md).
It targets Home Assistant Core 2026.12.3, its Wyoming STT integration, and the
standard ESPHome puck. It does not use the MQTT last-speaker sensor or the
bridge's caller identity. Voice matches never set user IDs, sessions or permissions.

## Setup

1. Keep the speaker service on loopback and the tee on the trusted HA network.
   Use one tee per satellite. With consent, [enroll and calibrate](../integrations/clawvoice-speaker-id/README.md#enrollment-and-tuning)
   using the actual puck in its usual room. Verify the IDs with `/enrolled`.
   Clear `CAPTURE_USER` after enrollment. Once calibrated, opt in with
   `SHADOW=0` on both services and restart them. The primary model must return
   an accepted, non-shadow result. This does not grant access to anything.
2. Install the updated `wyoming_tee` package. Generate a unique 32-byte secret
   locally (64 hex characters) per device. Put it in `SPEAKER_REPLY_KEY` in
   the private tee environment and in the private HA file below. Restart the
   tee. Unset the key for the ordinary byte-preserving mode.
3. Copy `ha/custom_components/sovereign_reply` into HA's `custom_components`.
   Merge `sovereign_reply: !include sovereign_reply.yaml` into configuration.yaml.
   Create `/config/sovereign_reply.yaml` as owner-only JSON (also valid YAML);
   use your actual satellite and Wyoming STT entity, exact tee DEVICE_ID, and
   local enrollment IDs as keys. Keep names and secrets outside version control.

   ```json
   {
     "satellite": "assist_satellite.kitchen",
     "stt_engine": "stt.kitchen",
     "device_id": "kitchen",
     "reply_key": "<private 64 hex characters>",
     "speakers": {
       "alex": {"name": "Alex", "colour": "orange"},
       "sam": {"name": "Sam", "colour": "blue"}
     }
   }
   ```

   Colours: orange, purple, pink, blue. A mapping does not enroll a voice.
4. In a separate HA Python process, run `python -B check_speaker_reply.py /config`
   using [the adapter check](../ha/check_speaker_reply.py). It uses simulated
   Wyoming input and the installed HA processor; no audio playback. Run HA's
   configuration check, restart Core and verify the component loads. Check
   again on upgrades: this adapter uses private HA run and Wyoming helpers.
5. Follow the [device runbook](device-runbook.md) for backup, build, encrypted
   OTA and recovery. Test alternating enrolled speakers, a guest and a cancelled
   reply. Verify both a local question and an agent answer. The usual ring
   stays in effect during listening/thinking and for unrecognized voices.

## Binding and fallback

On the configured satellite's RUN_START, bind only the validated processor
matching its callback, satellite, pipeline, STT provider and unique TTS token.
The original HA conversation, intents, agent and transcript stay unchanged.
The per-run STT adapter sends a fresh 128-bit challenge in the Wyoming
`transcribe` event (`sv_reply_v1`). The tee forwards the original transcript
first. On opted-in connections only, one `sv-reply-v1` frame follows, with
an empty proof or a hex HMAC-SHA256 over UTF-8 `sv1:nonce:device_id:user_id`.
No reusable speaker ID, utterance hash or name is added to the Wyoming response.
The tee retains the existing freshness, supersession and capacity checks.
The extra wait ends as soon as the result arrives. It is capped at 1.6 s on
the tee, 1.8 s on HA (including transport slack). The STT_END trace records
only matched/neutral/missing for this extension. Without the
extension, after a timeout, or on an unmapped/uncertain result, use the
plain reply. Never infer a person from the words in the transcript.

For a matched run the adapter waits for the full answer rather than streaming
partial text. The name is added once before TTS caching. A separate copy of
the ESPHome TTS_START event carries the non-spoken `[sv:colour] ` prefix. The
ring displays that colour only while replying. Acknowledgement beeps are
unchanged. This is presentation data, not proof of who is present. Spoken names
can be overheard and may appear in the normal HA speech cache.

To disable, remove only the HA include, check the config and restart HA.
Remove the optional tee key and restart the tee. The updated puck accepts
untagged replies; it does not need to be downgraded to stop personalization.

## If the answer is correct but the greeting is missing

Check `sv_reply` in the Assist run’s `stt-end` event, not a previous
last-speaker value. Do not share the full trace; it can contain speech.

- **No field:** verify the configured satellite, Wyoming STT entity and HA
  version, then run the adapter check again.
- **Missing:** the optional frame did not arrive. Check the tee version,
  opt-in settings, capture mode and timing. Changing TTS speed will not help.
- **Neutral:** the frame did not give a usable match. Check ID mapping,
  per-device keys and recognition scores. If the same person repeatedly
  misses the cutoff, verify fresh samples from the puck before replacing
  their profile. Do not lower the cutoff to force a match.
- **Matched:** on a spoken answer, check for a name at the start and the
  chosen colour during playback. A fixed-palette effect such as Wipe switches
  to Breathe for that reply. A beep does not carry a greeting.
