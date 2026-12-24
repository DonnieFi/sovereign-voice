# Changelog

## Unreleased

- Add [reply-audio diagnostics](docs/device-runbook.md#did-the-reply-reach-the-speaker-circuit) to the standard firmware. Per-turn frame counts and loopback levels help distinguish a missing reply from a quiet output. No audio is retained.

## 0.0.9 — speaker-specific replies

- Optionally start a spoken answer with the recognized speaker’s name and show their colour on the ring while answering. Choose orange, purple, pink or blue per enrolled speaker.
- Wait briefly for the same question’s voice match before starting speech. This fixes early answers without changing speech speed. Uncertain, late and missing matches leave the answer and ring at their defaults.
- Keep enrollment, names and secrets local. Voice matches do not select an account, session or permissions. The v0.0.7 bridge pair is unchanged.
- See [setup and troubleshooting](docs/speaker-replies.md) and [device verification](docs/device-runbook.md#december-23-deployment). This release contains source only.

## 0.0.8 — voice review fixes

- Pair the private 0.0.7 HA and Gateway releases. Preserve conversation scope across idle gaps and release job slots on failed or revoked admission.
- Restore the newest owner settings after a mode conflict. Support verified HTTPS or an authenticated SSH session to the HA host.
- Keep transcripts out of routine recognition logs. Validate whole PCM recordings, bound inference to one worker and expire older speaker results even when the next result is dropped.
- Respect diagnostic and sound settings during speaker startup. Match HA speech and reply evidence by capture, device and turn.
- Correct first-use announcements and Unicode lengths in the optional puck adapter. Validate hybrid setup data and reconnect after interruptions.
- Reproduce the [cross-repository checks](docs/tear-review/checks/README.md) with synthetic inputs.

## 0.0.7 — source cleanup

- Decouple transcripts from bounded speaker diagnostics and cache enrollment averages. Enrollment now defaults to loopback and capture requires operator configuration.
- Restore Frontier preferences, periodically verify mode selection and overlap independent puck reads.
- Verify the ASR wrapper and firmware assets, repair offline build inputs and consolidate setup guidance.
- Use the matched bridge source revisions in the configuration guide. Hardware deployment and registry release remain separate.

## 0.0.6 — private source baseline

- Establish the first repository-wide stack version, aligned with the DonnieFi v0.0.6 bridge pair.
- Document the Hey Bernie-only wake-word firmware source, separate hybrid-node candidate, and optional Family Pack routing.
- Refresh setup and upstream acknowledgments. Verify local model and pipeline selection over HTTPS, qualify the INT8 wrapper patch on its pinned source, clarify firmware rollback, and omit private build and capture artifacts. No new firmware or wake-word binaries were built.
