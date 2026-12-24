"""Check one recent Assist turn and exercise HA capture without real speech."""
import asyncio
import importlib.util
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOG = Path(os.environ.get("EVENTS_LOG", ROOT / "logs" / "ha-events.jsonl"))
spec = importlib.util.spec_from_file_location("capture", ROOT / "scripts/ha_event_capture.py")
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)


def latest_turn():
    if not LOG.exists():
        pytest.skip("run scripts/ha_event_capture.py during an Assist request")
    turn = capture.recent_pair(LOG)
    if turn is None:
        pytest.fail("No recent matching HA turn in the latest capture", pytrace=False)
    return turn


def test_stt_event_has_text():
    assert latest_turn()[0]["present"]


def test_tts_event_has_uri():
    assert latest_turn()[1]["present"]


def event(kind, when, **extra):
    data = {"device_id": "speaker-a", "turn_id": "6a4d47304a317afa",
            "text" if kind.endswith("stt_text") else "uri": "private marker", **extra}
    return {"type": "event", "event": {"event_type": kind, "data": data,
            "time_fired": datetime.fromtimestamp(when, timezone.utc).isoformat()}}


def test_active_subscription_only_records_evidence_for_this_capture(tmp_path, monkeypatch):
    now = time.time()
    log = tmp_path / "capture.jsonl"
    log.write_text("old-format\n")
    sent = []
    replies = iter([{"type": "auth_required"}, {"type": "auth_ok"},
                    {"id": 1, "success": True},
                    event("esphome.stt_text", now),
                    {"id": 2, "success": True},
                    event("esphome.tts_uri", now + 1)])

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        def ws_connect(self, url, **kwargs):
            assert url == "wss://ha.invalid/api/websocket"
            return self

        async def send_json(self, command):
            sent.append(command)

        async def receive_json(self):
            return next(replies, {"type": "close"})

    monkeypatch.setattr(capture.aiohttp, "ClientSession", Session)
    asyncio.run(capture.run("https://ha.invalid", "test-token", log, 10))
    assert [cmd["event_type"] for cmd in sent[1:]] == ["esphome.stt_text", "esphome.tts_uri"]
    assert not log.stat().st_mode & 0o077
    assert "private marker" not in log.read_text() and "test-token" not in log.read_text()
    assert capture.recent_pair(log, now=now + 2)
    assert not capture.recent_pair(log, now=now + 3600)
    with log.open("a") as file:
        file.write(json.dumps({"capture": "new", "started": now}) + "\n")
    assert not capture.recent_pair(log, now=now + 2)


@pytest.mark.parametrize("change", [
    {"device_id": "another"}, {"turn_id": "0123456789abcdef"}, {"turn_id": ""},
    {"uri": ""}, {"uri": "   "}, {"uri": None}, {"uri": False},
    {"capture": "prior"}, {"seconds": -10}, {"seconds": 100},
    {"name": "esphome/tts_uri"}, {"seconds": -86400},
])
def test_stale_or_unrelated_events_cannot_pass(tmp_path, change):
    now = time.time()
    log = tmp_path / "evidence.jsonl"
    options = change.copy()
    second = options.pop("seconds", 1)
    name = options.pop("name", "esphome.tts_uri")
    run = options.pop("capture", "new")
    start = capture.evidence(event("esphome.stt_text", now), "new")
    end = capture.evidence(event(name, now + second, **options), run)
    lines = [{"capture": "new", "started": now}, start, end]
    log.write_text("".join(json.dumps(row) + "\n" for row in lines if row))
    assert not capture.recent_pair(log, now=now + max(second, 0) + 1)


def test_remote_capture_requires_verified_https(tmp_path):
    with pytest.raises(ValueError):
        asyncio.run(capture.run("http://ha.invalid", "private", tmp_path / "capture", 1))
