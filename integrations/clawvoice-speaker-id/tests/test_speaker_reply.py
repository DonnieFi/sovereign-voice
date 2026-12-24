"""Real Wyoming framing through the tee, synthetic classifier and HA consumer."""
import asyncio
import importlib.util
from pathlib import Path
import sys

import pytest
from wyoming.event import Event, async_read_event, async_write_event

from wyoming_tee.config import TeeConfig
from wyoming_tee.dispatch import IdentityDispatcher
from wyoming_tee.proxy import ConnectionTee, TeeProxy
from .helpers import tee_config
from .test_speaker_handoff import Session, accepted
from .test_wyoming_tee import (MemoryWriter, exact_transcript_frame, memory_reader,
                               utterance_wire_bytes)

MODULE = Path(__file__).resolve().parents[3] / "ha/custom_components/sovereign_reply/reply.py"
spec = importlib.util.spec_from_file_location("sv_reply", MODULE)
reply = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = reply
spec.loader.exec_module(reply)

KEY = bytes(range(32))
PEOPLE = {
    "a": {"name": "Alex", "colour": "orange"},
    "b": {"name": "Bee", "colour": "blue"},
    "c": {"name": "Cleo", "colour": "purple"},
    "d": {"name": "Dee", "colour": "pink"},
}


def settings(**changes):
    cfg = dict(satellite="assist_satellite.puck", stt_engine="stt.test",
               device_id="test-satellite", reply_key=KEY.hex(), speakers=PEOPLE)
    return reply.Settings.parse({**cfg, **changes})


async def relay(turn, response, **changes):
    config = tee_config(1, **{"reply_key": KEY, "shadow": False,
                             "ha_webhook_url": "http://ha.test/hook", **changes})
    session = Session(response)
    proxy = TeeProxy(config, IdentityDispatcher(config, session=session))
    tee = ConnectionTee(proxy)
    frames = memory_reader(await utterance_wire_bytes(bytes(32000)))
    event = await async_read_event(frames)
    if turn:
        event.data["sv_reply_v1"] = turn.nonce
    source = MemoryWriter()
    await async_write_event(event, source)
    source.write(await frames.read())
    upstream, downstream = MemoryWriter(), MemoryWriter()
    await proxy._relay_client_to_stt(memory_reader(bytes(source.data)), upstream, tee)
    assert upstream.data == source.data
    transcript = exact_transcript_frame()
    await proxy._relay_stt_to_client(memory_reader(transcript), downstream, tee)
    assert downstream.data[:len(transcript)] == transcript
    await asyncio.gather(*proxy._background)
    return await async_read_event(memory_reader(bytes(downstream.data[len(transcript):])))


@pytest.mark.asyncio
async def test_delayed_match_after_transcript_is_still_on_the_same_turn():
    """A CPU match arrived ~760 ms after ASR, beyond the old 400 ms cutoff."""
    turn = reply.Turn(settings())
    config = tee_config(1, reply_key=KEY, shadow=False)
    tee = ConnectionTee(TeeProxy(config))
    tee.observe(Event(type="transcribe", data={"sv_reply_v1": turn.nonce}))
    tee.observe(Event(type="audio-start", data={"rate": 16000, "width": 2, "channels": 1}))
    tee.observe(Event(type="audio-stop"))
    output = MemoryWriter()
    transcript = exact_transcript_frame()
    task = asyncio.create_task(tee.proxy._relay_stt_to_client(
        memory_reader(transcript), output, tee))
    await asyncio.sleep(0)
    assert bytes(output.data) == transcript
    await asyncio.sleep(0.76)
    tee._match("c")
    await task
    turn.accept(await async_read_event(memory_reader(bytes(output.data[len(transcript):]))))
    assert turn.speaker.colour == "purple"


@pytest.mark.asyncio
async def test_alternating_household_members_and_guests():
    for uid in ("a", "b", "other", "c", "d", "unknown", "a"):
        turn = reply.Turn(settings())
        event = await relay(turn, accepted(user_id=uid))
        assert set(event.data) == {"proof"}
        turn.accept(event)
        if uid in PEOPLE:
            name, colour = PEOPLE[uid].values()
            assert turn.speaker.greet("It's noon.") == f"{name}, It's noon."
            assert turn.speaker.greet(f"Hey {name}, it's noon.") == f"Hey {name}, it's noon."
            assert turn.speaker.greet(f"{name}, okay.") == f"{name}, okay."
            assert turn.speaker.greet("") == ""
            assert reply.puck_text("It's noon.", turn.speaker) == f"[sv:{colour}] It's noon."
        else:
            assert turn.speaker is None
            assert reply.puck_text("Yes.", None) == "Yes."


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [
    accepted(status="uncertain", candidate_user_id="a"), accepted(status="unknown"),
    accepted(user_id="a", enforced=False), accepted(user_id="a", confidence=float("nan")),
    accepted(user_id="a", device_id="other"), {}, None,
])
async def test_untrusted_or_ambiguous_stays_neutral(result):
    turn = reply.Turn(settings())
    turn.accept(await relay(turn, result))
    assert turn.speaker is None


@pytest.mark.asyncio
async def test_old_clients_shadow_and_keyless_remain_byte_exact():
    assert await relay(None, accepted()) is None
    assert await relay(reply.Turn(settings()), accepted(), shadow=True) is None
    assert await relay(reply.Turn(settings()), accepted(), reply_key=b"") is None


@pytest.mark.asyncio
async def test_no_reuse_wrong_turn_device_key_or_second_attempt():
    turn = reply.Turn(settings())
    event = await relay(turn, accepted(user_id="a"))
    other = reply.Turn(settings())
    other.accept(event)
    assert other.speaker is None
    for cfg in (settings(device_id="wrong"), settings(reply_key="33" * 32)):
        other = reply.Turn(cfg)
        other.nonce = turn.nonce
        other.accept(event)
        assert other.speaker is None
    turn.accept(Event(type="invalid", data=event.data))
    turn.accept(event)
    assert turn.speaker is None
    assert not reply.puck_text("[sv:orange] hello", None).startswith("[sv:")


def test_config_secrets_and_names():
    assert KEY.hex() not in repr(settings())
    assert TeeConfig.from_env({"SPEAKER_REPLY_KEY": KEY.hex()}).reply_key == KEY
    with pytest.raises(ValueError):
        TeeConfig.from_env({"SPEAKER_REPLY_KEY": "11"})
    for change in ({"name": "<speak>"}, {"colour": "red"}):
        with pytest.raises(ValueError):
            settings(speakers={"a": {**PEOPLE["a"], **change}})
