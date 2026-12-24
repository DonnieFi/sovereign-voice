# Acknowledgments and upstream provenance

Sovereign Voice brings existing work together. Thanks to the people who built it, the people who shared a working example, and the maintainers whose alternatives helped us choose a path. A review or acknowledgment does not imply that the code is bundled.

## Reused source and dependent projects

| People or project | What we use |
| --- | --- |
| [Vito / VACInc — clawvoice](https://github.com/VACInc/clawvoice) | Vendored Wyoming audio tee and speaker-ID service from [the pinned speaker-ID subtree](integrations/clawvoice-speaker-id/SOURCE.md). Upstream MIT notice retained. Reviewed the wider clawvoice architecture without adopting its full STT or realtime stack. |
| [Michał Zaniewicz — Waveshare ESPHome voice assistant](https://github.com/MichalZaniewicz/esphome-waveshare-esp32-s3-audio-va) | Exact-board firmware and audio baseline. Upstream MIT notice retained in [the firmware core](firmware/core/LICENSE). |
| [Matt / matt123p — esphome-aec](https://github.com/matt123p/esphome-aec) | SpeexDSP echo cancellation lineage used by the Waveshare firmware configuration. |
| Seth Ratner / lordratner | [Original HA integration](https://github.com/lordratner/openclaw-assist-bridge) and [original Gateway plugin](https://github.com/lordratner/homeassistant-assist). The separate DonnieFi forks credit the pinned upstream sources and preserve their MIT notices and provide the Assist transport. |
| [chiabre — wyoming-onnx-asr](https://github.com/chiabre/wyoming-onnx-asr), [NVIDIA — Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2), [ID R&D — ReDimNet](https://github.com/IDRnD/ReDimNet) | Local speech recognition and speaker-embedding dependencies. Their separate distribution terms still apply. |
| [kahrendt — microWakeWord](https://github.com/kahrendt/microWakeWord), [RHASSPY — Piper sample generator](https://github.com/rhasspy/piper-sample-generator), [Wyoming Piper](https://github.com/rhasspy/wyoming-piper) | Wake-word trainer, Stop model, training-data tooling, and offline TTS service. See [wake model notes](firmware/wake-words/hey-bernie/README.md). |
| [ESPHome](https://github.com/esphome/esphome), [Home Assistant](https://github.com/home-assistant/core), [Wyoming](https://github.com/rhasspy/wyoming), [OpenClaw](https://github.com/openclaw/openclaw), [Waveshare](https://docs.waveshare.com/ESP32-S3-AUDIO-Board) | Frameworks, speech transport, agent runtime, and hardware references. |
| [OpenClaw ESP node](https://github.com/openclaw/esp-openclaw-node) | Native transport dependency for the optional hybrid path. The official room example was also evaluated, not adopted as the AUDIO-board firmware. |

## Design references and alternatives

- [Marvin — voice-stack](https://github.com/Marvinthebored/voice-stack) shared an exact-board Puck reference for audio, interruption, turn recovery and switching. We did not identify any imported component. Permission to publish Marvin’s original exported material has not been established.
- [tboby — onnx-asr-addon](https://github.com/tboby/onnx-asr-addon) was reviewed as an alternative Wyoming/ONNX speech backend.
- [jekalmin — Extended OpenAI Conversation](https://github.com/jekalmin/extended_openai_conversation) and [Djelibeybi — OpenClaw Conversation](https://github.com/Djelibeybi/openclaw_conversation) were reviewed as alternative Home Assistant-to-OpenClaw paths.

The original bridge projects also evaluated the community implementations below. These are references, not dependencies of Sovereign Voice. Their specific tradeoffs are in [the bridge’s research review](https://github.com/DonnieFi/openclaw-assist-bridge/blob/main/planning/06-RESEARCH-REUSE-AND-LICENSE-REVIEW.md).

- [Tyler Warburton / sprite-core](https://github.com/tylerwarburton/sprite-core)
- [Levi Voelz / openclaw-plugin-voice-chat](https://github.com/levivoelz/openclaw-plugin-voice-chat)
- [JadCham / ha-openclaw-assistant](https://github.com/JadCham/ha-openclaw-assistant)
- [Tech Art Ltd / OpenClawHomeAssistantIntegration](https://github.com/techartdev/OpenClawHomeAssistantIntegration)
- [ddrayne / openclaw-homeassistant](https://github.com/ddrayne/openclaw-homeassistant)
- [Tristan Brotherton / voicepe-realtime](https://github.com/TristanBrotherton/voicepe-realtime)
- [inxaos-repo / openclaw-voice-satellite](https://github.com/inxaos-repo/openclaw-voice-satellite)
- [wortmanb / friday-voice](https://github.com/wortmanb/friday-voice)
- [PrayerfulDrop / HA-OpenClaw-Conversation-Agent-and-Bridge](https://github.com/PrayerfulDrop/HA-OpenClaw-Conversation-Agent-and-Bridge)
- [Epiphytic / openclaw-voice](https://github.com/Epiphytic/openclaw-voice)
- [croccio / openclaw-conversation](https://github.com/croccio/openclaw-conversation)
- [AurelioB / ha-codex-voice](https://github.com/AurelioB/ha-codex-voice)

## Measured source likeness

On the runtime source carried forward from `b80685e8`, **1,585 of 1,706 (92.91%)** non-comment code lines in the vendored speaker-ID/tee component match Vito’s pinned source. Those matching lines are **40.75%** of the 3,890 lines in the selected Sovereign Voice runtime and deployable configuration set. **1,507 of 1,518 (99.28%)** lines in the hardware core YAML match Michał’s baseline. No imported Marvin component was identified, so there is no comparable component-level percentage for his design influence.

These figures match lines in known corresponding source files in order. Blank lines, comments, docs, tests, assets and patch files are excluded. They are not feature counts or estimates of authorship.
