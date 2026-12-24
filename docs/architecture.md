# Sovereign Voice architecture

ESPHome owns the microphone, wake detection, AEC and playback. Home Assistant owns the Assist pipeline and device exposure. Wyoming relays speech to Parakeet. Optional ReDimNet classification runs independently. The paired bridge forwards conversations to a selected OpenClaw agent. Spoken answers return through the selected HA TTS stage.

- [Installation and settings](configuration.md)
- [Hardware and recovery](device-runbook.md)
- [Identity and data retention](privacy-and-permissions.md)
- [Latency and acceptance](performance.md)
- [Speaker diagnostics](speaker-handoff-contract.md)
- [Wake model evidence](hey-bernie-qualification-report.html)

The optional HA-backed controller exposes four fixed commands. The separate hybrid ESPHome candidate exposes only device.status and retains ESPHome as the sole audio owner. Neither controller is required for conversation.
