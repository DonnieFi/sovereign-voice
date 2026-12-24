"""HA 2026.12 adapter for one ESPHome satellite; no global patches."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import logging

from homeassistant.components.assist_pipeline import PipelineEventType as EventType
from homeassistant.components.assist_pipeline.runtime import KEY_ASSIST_PIPELINE
from homeassistant.components.assist_satellite.const import DATA_COMPONENT
from homeassistant.components.wyoming import stt as wyoming_stt
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.start import async_at_started
from wyoming.asr import Transcribe
from wyoming.audio import AudioStart
from wyoming.client import AsyncTcpClient

from .reply import Settings, Turn, puck_text

DOMAIN = "sovereign_reply"
_LOGGER = logging.getLogger(__name__)
# The tee allows 1.6 s *after* the transcript. Include transport slack.
REPLY_READ_TIMEOUT = 1.8


class _RunStt:
    """One transaction on the existing Wyoming service; keep HA's VAD and codecs."""

    def __init__(self, provider, turn):
        self.entity_id = provider.entity_id
        self.async_get_audio_processing = provider.async_get_audio_processing
        self.service = provider.service
        self.turn = turn

    async def internal_async_process_audio_stream(self, metadata, stream):
        async with AsyncTcpClient(self.service.host, self.service.port) as client:
            request = Transcribe(language=metadata.language).event()
            request.data["sv_reply_v1"] = self.turn.nonce
            await client.write_event(request)
            await client.write_event(AudioStart(rate=16000, width=2, channels=1).event())

            # Preserve bidirectional processing: an early ASR failure must
            # interrupt the upload, not wait for the microphone to close.
            upload = asyncio.create_task(wyoming_stt._async_upload_audio(client, stream))
            receive = asyncio.create_task(wyoming_stt._async_receive_result(client))
            try:
                done, _ = await asyncio.wait((upload, receive), return_when=asyncio.FIRST_COMPLETED)
                if upload not in done:
                    return receive.result()
                upload.result()
                result = await receive
                if result.text:
                    # The optional frame can fail independently of the transcript.
                    try:
                        async with asyncio.timeout(REPLY_READ_TIMEOUT):
                            self.turn.accept(await client.read_event())
                    except Exception:
                        _LOGGER.debug("No speaker extension for this reply")
                return result
            finally:
                for task in (upload, receive):
                    task.cancel()
                await asyncio.gather(upload, receive, return_exceptions=True)


class _ReplyStream:
    """Keep the original audio stream, cache and token; change only its input."""

    def __init__(self, stream, turn):
        self._stream = stream
        self._turn = turn

    def __getattr__(self, key):
        return getattr(self._stream, key)

    @property
    def supports_streaming_input(self):
        # Do not let the first text delta outrun the greeting or ring cue.
        return self._turn.speaker is None and self._stream.supports_streaming_input

    def async_set_message(self, text):
        speaker = self._turn.speaker
        self._stream.async_set_message(speaker.greet(text) if speaker else text)


def _bind_run(hass, satellite, settings, data):
    """Bind only the active run with this exact device, callback and TTS token.

    HA 2026.12 exposes no public per-run STT-to-TTS filter. Look up the already
    validated processor when RUN_START fires instead of replacing HA classes or
    using conversation IDs, which survive follow-ups. Incompatible runs skip it.
    """
    token = (data.get("tts_output") or {}).get("token")
    if not token or data.get("satellite_id") != settings.satellite:
        return
    registry = hass.data[KEY_ASSIST_PIPELINE].pipeline_runs._pipeline_runs
    for run in registry.get(data["pipeline"], {}).values():
        if (run.satellite_id != settings.satellite or not run.device_id
                or getattr(run.event_callback, "__self__", None) is not satellite
                or run.pipeline.stt_engine != settings.stt_engine
                or getattr(run._processor.response_audio, "token", None) != token):
            continue
        processor = run._processor
        provider = getattr(processor, "stt_provider", None)
        if not isinstance(provider, wyoming_stt.WyomingSttProvider):
            return
        if not all(callable(getattr(wyoming_stt, name, None))
                   for name in ("_async_upload_audio", "_async_receive_result")):
            return
        turn = Turn(settings)
        original_callback = run.event_callback

        @callback
        def forward(event):
            if event.type == EventType.STT_END and event.data:
                # HA's bounded pipeline debug trace: no name, audio, or token.
                event.data["sv_reply"] = (
                    "matched" if turn.speaker else "missing" if turn.nonce else "neutral"
                )
            if event.type == EventType.TTS_START and event.data:
                info = event.data
                speaker = None if info.get("acknowledge_override") else turn.speaker
                text = puck_text(info.get("tts_input", ""), speaker)
                # Copy: the marker never goes to the TTS provider or chat history.
                event = replace(event, data={**info, "tts_input": text})
            original_callback(event)

        processor.stt_provider = _RunStt(provider, turn)
        processor.tts_stream = _ReplyStream(processor.tts_stream, turn)
        run.event_callback = forward
        return


async def async_setup(hass, config):
    """Install on the configured satellite, and reattach if ESPHome reloads."""
    try:
        settings = Settings.parse(config[DOMAIN])
    except (ValueError, KeyError, TypeError, AttributeError):
        _LOGGER.error("Invalid Sovereign reply settings; names and colours disabled")
        return False

    @callback
    def attach(_):
        satellite = hass.data[DATA_COMPONENT].get_entity(settings.satellite)
        if satellite is None or getattr(satellite, "_sv_reply_attached", False):
            return
        original = satellite.on_pipeline_event

        @callback
        def on_event(event):
            if event.type == EventType.RUN_START and event.data:
                try:
                    _bind_run(hass, satellite, settings, event.data)
                except Exception:
                    _LOGGER.exception("Speaker feedback unavailable; continuing normally")
            original(event)

        satellite.on_pipeline_event = on_event
        satellite._sv_reply_attached = True

    async_track_state_change_event(hass, settings.satellite, attach)
    async_at_started(hass, attach)
    return True
