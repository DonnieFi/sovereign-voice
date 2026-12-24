"""Characterize H1 through H3 at the pinned commits, or check the fixes with --fixed."""

import os, sys, asyncio, uuid, json, logging
from pathlib import Path

logging.disable(logging.CRITICAL)
root = Path(os.environ["REVIEW_ROOT"]).resolve() / "openclaw-assist-bridge"
sys.path[:0] = [str(root), str(root / "tests")]
from types import SimpleNamespace as NS
from unittest.mock import patch
from contextlib import nullcontext
from aiohttp import web
from custom_components.openclaw_voice.tts import (
    OpenClawTextToSpeech,
    TTSAudioRequest,
    HomeAssistantError,
)
from custom_components.openclaw_voice.runtime import Runtime, SpeechFeed, GLOBAL, LocalTimings
from custom_components.openclaw_voice.transport import VoiceTransportError
from custom_components.openclaw_voice import services
import test_conversation_recovery as recovery
from test_control_client import backend, JOB, HANDLE, event


async def speech():
    class Client:
        profile_revision = "r1"

        async def speech(self, gen, language, *, on_job):
            on_job(str(uuid.uuid4()))
            assert await anext(gen) == "x"
            raise VoiceTransportError("failure")
            yield

    r = Runtime.__new__(Runtime)
    r.speech_jobs = {"a": None}
    r.speech_feeds = {}
    r.pending_speech = {}
    r.hass = NS(loop=asyncio.get_running_loop())
    r.diagnostics = GLOBAL
    r.timings = LocalTimings()
    r.client = Client()
    r.device_info = lambda: {}
    entity = OpenClawTextToSpeech(r.client, "test", ["en"], "en", runtime=r)
    feed = SpeechFeed()
    await feed.put("x")
    r.reserve_speech("a", NS(delete=lambda: None), feed)
    response = await entity.async_stream_tts_audio(
        TTSAudioRequest("en", {"action_id": "a"}, feed.stream())
    )
    try:
        await anext(response.data_gen)
        raise AssertionError("expected a failure")
    except HomeAssistantError as e:
        assert isinstance(e.__cause__, VoiceTransportError)
    assert not r.speech_jobs and not r.pending_speech
    if "--fixed" in sys.argv:
        try:
            await asyncio.wait_for(feed.put("bar"), 0.5)
        except VoiceTransportError as error:
            assert error.code == "speech_cancelled"
            print("H1 passed. A failed consumer wakes the producer.")
            return
        raise AssertionError("failed speech consumer left the producer open")
    assert not feed._closed
    for _ in range(32):
        await feed.put("foo")
    try:
        await asyncio.wait_for(feed.put("bar"), 0.04)
        raise AssertionError("expected blocked producer")
    except TimeoutError:
        print(
            "H1 REPRODUCED. After simulated TTS failure 32 queued, write 33 blocked with no pending or active job"
        )
    feed.finish(VoiceTransportError("test_end"))


async def recover():
    calls = []
    different = str(uuid.uuid4())

    async def peer(request):
        calls.append((request.method, request.path))
        if request.path == "/turns":
            body = await request.json()
            assert body["request_id"] != different
            return web.Response(
                body=b"",
                content_type="application/x-ndjson",
                headers={"X-OpenClaw-Job-ID": JOB, "X-OpenClaw-Request-ID": different},
            )
        if request.path.endswith("/events"):
            return web.Response(
                text=json.dumps(event(different, 1, type="text_delta", message_id=0, text="wrong"))
                + "\n",
                content_type="application/x-ndjson",
                headers={"X-OpenClaw-Job-ID": JOB},
            )
        return web.json_response(
            {
                "job_id": JOB,
                "kind": "stt",
                "request_id": different,
                "profile_revision": "r2",
                "status": "completed",
                "result_recoverable": True,
                "result": {"text": "other", "continue_conversation": "invalid"},
            }
        )

    async with backend(peer) as client:
        wire = client.wire_events
        errors = []

        async def log(*args, **kwargs):
            try:
                async for val in wire(*args, **kwargs):
                    yield val
            except VoiceTransportError as e:
                errors.append(e.code)
                raise

        client.wire_events = log
        try:
            events = [e async for e in client.turn(HANDLE, "fixture")]
        except VoiceTransportError as exc:
            if "--fixed" not in sys.argv:
                raise
            assert exc.code == "event_ownership_mismatch"
            assert calls == [("POST", "/turns")]
            print("H2 passed. A conflicting request ID rejected before recovery.")
            return
    print(
        "H2 REPRODUCED. Request methods",
        [m for m, p in calls],
        "errors",
        errors,
        "recovered",
        events[0]["text"],
        events[-1]["continue_conversation"],
    )
    assert (
        len(calls) == 3
        and events[0]["text"] == "other"
        and events[-1]["continue_conversation"] == "invalid"
    )
    assert "event_ownership_mismatch" in errors


async def mode():
    runtime = recovery.Runtime()
    runtime.capabilities = {
        "session_modes": ["per_conversation"],
        "caller_bound_conversations": True,
        "default_language": "en",
    }
    runtime.coordinator = NS(last_update_success=True)
    runtime.stage_available = lambda s: True
    runtime.entities = {
        "conversation": NS(entity_id="conversation.test"),
        "tts": NS(entity_id="tts.test"),
    }
    runtime.action_conversations = set()
    runtime.tasks = set()
    runtime.speech_feeds = {}
    runtime.diagnostics = GLOBAL

    async def reject(identity, mode, *, caller=None):
        runtime.opens.append((identity, mode, "r1"))
        runtime.open_callers.append(caller)
        raise VoiceTransportError("run_policy_requires_per_conversation")

    runtime.client.open_conversation = reject
    registered = {}

    def record(domain, service, function, **kwargs):
        registered[service] = (function, kwargs["schema"])

    hass = NS(
        data={services.DOMAIN: {"runtimes": {"test": runtime}}},
        services=NS(has_service=lambda *a: False, async_register=record),
    )
    services.register(hass)
    query, schema = registered["query"]
    caller = {"kind": "ha_user", "id": "fixture"}

    async def speak(*args, **kwargs):
        await recovery.run(runtime, caller=caller)
        return NS(conversation_id="sticky-id", as_dict=lambda: {"response": {}})

    with (
        patch.object(
            services.chat_session,
            "async_get_chat_session",
            lambda *a: nullcontext(NS(conversation_id="sticky-id")),
        ),
        patch.object(services.conversation, "async_converse", speak),
    ):
        val = await query(
            NS(
                context=NS(user_id="fixture"),
                data=schema(
                    {"config_entry_id": "test", "session_mode": "persistent", "prompt": "fixture"}
                ),
            )
        )
    print(
        "H3 REPRODUCED. Requested persistent, opened",
        runtime.opens,
        "caller set",
        [bool(v) for v in runtime.open_callers],
        "reported",
        val["session_mode"],
    )
    assert (
        [v[1] for v in runtime.opens] == ["persistent", "per_conversation"]
        and runtime.open_callers == [None, caller]
        and val["session_mode"] == "persistent"
    )
    assert len(runtime.posts) == 1


async def main():
    await speech()
    await recover()
    try:
        await mode()
    except services.ServiceValidationError as error:
        if "--fixed" not in sys.argv:
            raise
        assert error.translation_key == "session_mode_unavailable"
        print("H3 passed. Unsupported history mode rejected at service entry.")
    else:
        assert "--fixed" not in sys.argv, "unsupported mode was silently migrated"


asyncio.run(main())
