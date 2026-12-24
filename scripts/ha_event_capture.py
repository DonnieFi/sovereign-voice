#!/usr/bin/env python3
"""Record whether a single HA Assist turn had both text and a reply URI.

Use a verified HTTPS HA_URL and SOVEREIGN_HA_TOKEN_FILE. The private evidence
file excludes transcripts, speech URLs, authentication data and audio.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import stat
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import aiohttp

STT, TTS = EVENT_TYPES = ("esphome.stt_text", "esphome.tts_uri")
MAX_AGE = 900
MAX_TURN = 90


def evidence(message, capture):
    """Project a WebSocket event to the minimum fields required for acceptance."""
    event = message.get("event", {})
    kind = event.get("event_type")
    if kind not in EVENT_TYPES:
        return None
    data = event.get("data", {})
    value = data.get("text" if kind == STT else "uri")
    try:
        fired = datetime.fromisoformat(event["time_fired"])
        if fired.tzinfo is None:
            return None
    except (TypeError, ValueError, KeyError):
        return None
    return {"capture": capture, "kind": kind, "at": fired.timestamp(),
            "device": data.get("device_id"), "turn": data.get("turn_id"),
            "present": isinstance(value, str) and bool(value.strip())}


def recent_pair(log, *, now=None):
    """Only events in the latest run with matching device and turn IDs qualify."""
    now = time.time() if now is None else now
    current = pair = None
    pending = {}
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            if "started" in row:
                started = row["started"]
                current = pair = None
                pending.clear()
                if (isinstance(started, (float, int)) and now - MAX_AGE <= started <= now + 5
                        and isinstance(row.get("capture"), str) and row["capture"]):
                    current = row["capture"]
                continue
            if current is None or row.get("capture") != current:
                continue
            at, device, turn = row.get("at"), row.get("device"), row.get("turn")
            if not (isinstance(at, (float, int)) and math.isfinite(at)
                    and started - 5 <= at <= now + 5 and now - at <= MAX_AGE
                    and isinstance(device, str) and device.strip()
                    and isinstance(turn, str) and re.fullmatch(r"[a-fA-F0-9]{16}", turn)
                    and row.get("present") is True):
                continue
            key = device, turn
            if row.get("kind") == STT:
                pending[key] = row
            elif row.get("kind") == TTS and key in pending:
                start = pending.pop(key)
                if 0 <= at - start["at"] <= MAX_TURN:
                    pair = start, row
    return pair


async def run(url: str, token: str, out: Path, seconds: int) -> None:
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment):
        raise ValueError("HA_URL requires verified HTTPS without credentials")
    ws_url = parsed._replace(scheme="wss", path=parsed.path.rstrip("/") + "/api/websocket").geturl()
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    run_id = uuid4().hex
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(out, flags, 0o600), "a", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("Capture requires a private output file")
        os.fchmod(stream.fileno(), 0o600)
        print("\n" + json.dumps({"capture": run_id, "started": time.time()}), file=stream, flush=True)
        async with aiohttp.ClientSession() as session, session.ws_connect(ws_url) as ws:
            if (await ws.receive_json()).get("type") != "auth_required":
                raise SystemExit("Unexpected HA WebSocket greeting")
            await ws.send_json({"type": "auth", "access_token": token})
            if (await ws.receive_json()).get("type") != "auth_ok":
                raise SystemExit("HA authentication failed")
            waiting = set()
            for index, name in enumerate(EVENT_TYPES, 1):
                waiting.add(index)
                await ws.send_json({"id": index, "type": "subscribe_events", "event_type": name})
            deadline = time.monotonic() + seconds if seconds > 0 else None
            while True:
                try:
                    timeout = deadline - time.monotonic() if deadline is not None else None
                    msg = await asyncio.wait_for(ws.receive_json(), timeout=timeout)
                except asyncio.TimeoutError:
                    break
                if msg.get("type") == "close":
                    break
                if msg.get("type") == "event":
                    row = evidence(msg, run_id)
                    if row:
                        print(json.dumps(row), file=stream, flush=True)
                        print(row["kind"], flush=True)
                elif msg.get("id") in waiting:
                    if not msg.get("success"):
                        raise SystemExit("HA event subscription failed")
                    waiting.remove(msg["id"])
                    if not waiting:
                        print("Ready for an Assist turn", flush=True)
            if waiting:
                raise SystemExit("HA event subscriptions incomplete")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("HA_URL", os.environ.get("SOVEREIGN_HA_URL")))
    ap.add_argument("--token-file", default=os.environ.get("SOVEREIGN_HA_TOKEN_FILE"))
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "logs/ha-events.jsonl")
    ap.add_argument("--seconds", type=int, default=180)
    args = ap.parse_args()
    token = Path(args.token_file).read_text().strip() if args.token_file else os.environ.get("HA_TOKEN", "")
    if not args.url or not token:
        ap.error("provide a verified HA_URL and a private token file")
    asyncio.run(run(args.url, token, args.out, args.seconds))


if __name__ == "__main__":
    main()
