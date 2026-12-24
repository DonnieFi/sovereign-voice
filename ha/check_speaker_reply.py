"""In an isolated HA Python process, check installed adapter with fake Wyoming I/O.

Run: python -B check_speaker_reply.py /config
No loaded HA instance, physical puck, stored voices, or network needed.
"""
import asyncio
import hmac
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from homeassistant.components.assist_pipeline import PipelineEvent, PipelineEventType as E
from homeassistant.components.assist_pipeline.default_pipeline import _DefaultPipelineProcessor
from homeassistant.components.assist_pipeline.runtime import KEY_ASSIST_PIPELINE
from homeassistant.components.wyoming.stt import WyomingSttProvider
from wyoming.asr import Transcript
from wyoming.event import Event

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from custom_components import sovereign_reply as adapter

settings = adapter.Settings.parse(json.loads((root / "sovereign_reply.yaml").read_text()))


async def simulate(uid, *, beep=False, mismatch=False):
    speaker = settings.speakers.get(uid)
    spoken, events = [], []
    done = asyncio.Event()

    class Client:
        def __init__(self, *args):
            self.transcribed = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def write_event(self, event):
            if event.type == "transcribe":
                self.nonce = event.data["sv_reply_v1"]
            if event.type == "audio-stop":
                done.set()

        async def read_event(self):
            await done.wait()
            if not self.transcribed:
                self.transcribed = True
                return Transcript(text="What time is it?").event()
            data = f"sv1:{self.nonce}:{settings.device}:{uid}".encode()
            proof = hmac.digest(settings.key, data, "sha256").hex() if uid else ""
            return Event(type="sv-reply-v1", data={"proof": proof})

    class Satellite:
        def receive(self, event):
            events.append(event)

    satellite = Satellite()
    pipeline = NS(stt_engine=settings.stt_engine, tts_language="en", tts_voice="bernie")
    run = NS(satellite_id=settings.satellite, device_id="puck", pipeline=pipeline,
             event_callback=satellite.receive, audio_settings=NS(needs_processor=False))
    run.process_event = lambda event: run.event_callback(event)
    processor = run._processor = _DefaultPipelineProcessor(run)
    provider = processor.stt_provider = Mock(spec=WyomingSttProvider)
    provider.entity_id = settings.stt_engine
    provider.service = NS(host="unused", port=1)
    processor.tts_stream = NS(token="token", supports_streaming_input=True,
        async_set_message=spoken.append, async_override_result=lambda _: None,
        media_source_id="fake", url="fake", engine="fake", content_type="audio/wav")
    runs = NS(_pipeline_runs={"pipeline": {"run": run}})
    hass = NS(data={KEY_ASSIST_PIPELINE: NS(pipeline_runs=runs)})
    adapter._bind_run(hass, satellite, settings, {"satellite_id": settings.satellite,
        "pipeline": "pipeline", "tts_output": {"token": "wrong" if mismatch else "token"}})
    if mismatch:
        assert processor.stt_provider is provider
        return

    async def chunks():
        yield bytes(3200)

    with patch.object(adapter, "AsyncTcpClient", Client):
        stt = processor.stt_provider
        result = await stt.internal_async_process_audio_stream(NS(language="en"), chunks())
    assert result.text == "What time is it?"
    assert processor.tts_stream.supports_streaming_input is (speaker is None)
    text = "It is noon."
    await processor.text_to_speech(text, Path("beep") if beep else None)
    assert events[0].type == E.TTS_START
    sent = events[0].data["tts_input"]
    if beep:
        assert not spoken and sent == text
    elif speaker:
        assert spoken == [f"{speaker.name}, {text}"]
        assert sent == f"[sv:{speaker.colour}] {text}"
    else:
        assert spoken == [text] and sent == text


async def main():
    for uid in settings.speakers:
        await simulate(uid)
        await simulate("")
    first = next(iter(settings.speakers))
    await simulate(first, beep=True)
    await simulate(first, mismatch=True)
    print(f"Passed: {len(settings.speakers)} speaker/guest pairs, beep, wrong token")


asyncio.run(main())
