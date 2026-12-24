# Speaker diagnostics in Home Assistant

For spoken names and matching ring colours use the separate
[per-request reply adapter](../docs/speaker-replies.md), not the package below.

The package records diagnostic results. The public name stays `Unknown` and status stays `unknown`, including after accepted classifications. Use a signed-in HA account with isolated conversation history for private reads.

1. Install [speaker-embed and wyoming-tee](../integrations/clawvoice-speaker-id/README.md) on the same trusted host. Start with the two service examples. [speaker-id.env.example](speaker-id.env.example) summarizes the shared setup. Keep shadow mode on and enrollment on loopback.
2. Enable HA packages under `homeassistant.packages`, copy [the package](packages/sovereign_speaker_id.yaml) into the packages directory, and choose a random webhook ID in the private HA secrets file. Match the webhook URL on the tee. Use one listener and one device ID per satellite. If renaming a device update the package’s expected ID too.
3. Connect HA Wyoming STT to the tee host on port 10301. The tee forwards to Parakeet on loopback 10300 and sends diagnostics to loopback 8099.
4. Ask “Hey Bernie, what time is it?” Check the source timestamp, tee-local turn ID and diagnostic status. Confirm the public speaker name stays neutral. Repeat with an unenrolled speaker and with the classifier unavailable. Transcription should still complete.

The tee has no HA request context ID. Leave the companion speaker sensor empty. Never use the last speaker for access decisions. See [the handoff contract](../docs/speaker-handoff-contract.md) and [privacy guide](../docs/privacy-and-permissions.md).
