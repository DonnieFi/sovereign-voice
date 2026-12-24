#!/usr/bin/env python3
"""Sync HA input_boolean.bernie_offline_mode with puck pipeline + OpenClaw bridge model."""
import asyncio
import json
import logging
import os
import re
import shlex
from contextlib import asynccontextmanager
import subprocess
import urllib.request
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("mode-sync")

TOGGLE_ENTITY = os.getenv("SOVEREIGN_TOGGLE_ENTITY", "input_boolean.bernie_offline_mode")
PUCK_SELECT = os.getenv("SOVEREIGN_PUCK_SELECT", "select.sovereign_voice_assistant")
FRONTIER_PIPELINE = os.getenv("SOVEREIGN_FRONTIER_PIPELINE", "Sovereign Bernie")
OFFLINE_PIPELINE = os.getenv("SOVEREIGN_OFFLINE_PIPELINE", "Sovereign Bernie (Offline)")
LOCAL_MODEL = os.getenv("SOVEREIGN_LOCAL_MODEL", "ollama/gemma4-12b:latest")
if not LOCAL_MODEL.startswith("ollama/") or not LOCAL_MODEL.removeprefix("ollama/").strip():
    raise ValueError("SOVEREIGN_LOCAL_MODEL must select an Ollama model")
STATE = Path(os.getenv("SOVEREIGN_MODE_STATE", Path.home() / ".local/state/sovereign-voice/frontier.json"))
_warm_task = None
INFERENCE = "openclaw_home_assistant.inference."


def ha_connection():
    base = os.environ["SOVEREIGN_HA_URL"].rstrip("/")
    url = urlsplit(base)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("SOVEREIGN_HA_URL must be a verified HTTPS URL without credentials")
    return base, read_token()


def read_token():
    path = Path(os.environ["SOVEREIGN_HA_TOKEN_FILE"])
    if path.stat().st_mode & 0o077:
        raise ValueError("HA token file must be private to its owner")
    token = path.read_text().strip()
    if not token or any(char.isspace() for char in token):
        raise ValueError("Sovereign HA token file must contain one token")
    return token


def ssh_command(host):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", host):
        raise ValueError("Expected a configured SSH host alias")
    helper = Path(__file__).with_name("ha-mode-control.py").read_text()
    return ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=10", "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes",
            host, "python3 -I -u -c " + shlex.quote(helper)]


@asynccontextmanager
async def ha_session():
    host = os.environ.get("SOVEREIGN_HA_SSH_HOST")
    if not host:
        base, token = ha_connection()
        async with aiohttp.ClientSession(headers={"Authorization": "Bearer " + token},
                                         raise_for_status=True, trust_env=False,
                                         timeout=aiohttp.ClientTimeout(total=15)) as session:
            yield session, base
        return
    if os.environ.get("SOVEREIGN_HA_URL"):
        raise ValueError("Choose one HA transport")
    settings = dict(token=read_token(), toggle=TOGGLE_ENTITY, select=PUCK_SELECT,
                    frontier=FRONTIER_PIPELINE, offline=OFFLINE_PIPELINE)
    proc = await asyncio.create_subprocess_exec(
        *ssh_command(host), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=1024)
    try:
        proc.stdin.write(json.dumps(settings).encode() + b"\n")
        await asyncio.wait_for(proc.stdin.drain(), timeout=15)
        yield proc, None
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


async def remote_control(proc, command):
    proc.stdin.write((command + "\n").encode())
    await asyncio.wait_for(proc.stdin.drain(), timeout=15)
    line = await asyncio.wait_for(proc.stdout.readline(), timeout=15)
    if not line:
        raise RuntimeError("HA management session disconnected")
    reply = json.loads(line)
    if reply == "error":
        raise RuntimeError("HA rejected the voice operation")
    return reply


def oc_rpc(method: str, params: dict) -> dict:
    proc = subprocess.run(
        [os.environ.get("SOVEREIGN_OPENCLAW_BIN", "openclaw"), "gateway", "call", method, "--params", json.dumps(params), "--json"],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return json.loads(proc.stdout[proc.stdout.find("{") :])


def warm_ollama() -> None:
    body = json.dumps({
        "model": LOCAL_MODEL.split("/", 1)[1],
        "stream": False,
        "keep_alive": "5m",
        "think": False,
        "options": {"num_ctx": 16384, "num_predict": 1},
        "messages": [{"role": "user", "content": "hi"}],
    }).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60):
            log.info("Warmed local Ollama model %s", LOCAL_MODEL)
    except Exception as exc:
        log.warning("Ollama warm-up failed: %s", exc)


async def entity_state(session, base, entity):
    if base is None:
        if entity == TOGGLE_ENTITY:
            return await remote_control(session, "toggle")
        if entity != PUCK_SELECT:
            raise ValueError("Unknown voice control")
        name = await remote_control(session, "pipeline")
        return {"frontier": FRONTIER_PIPELINE, "offline": OFFLINE_PIPELINE, "other": None}[name]
    async with session.get(f"{base}/api/states/{entity}", allow_redirects=False) as response:
        if response.status != 200:
            raise RuntimeError("HA state unavailable")
        return (await response.json())["state"]


def target_overrides(current, offline):
    # Save owner preferences before changing either host, including across restarts.
    previous = current["overrides"]
    if offline:
        # A failed optimistic update may have saved a stale snapshot. Refresh
        # from the latest observed owner revision until the local model sticks.
        if previous.get("model") != LOCAL_MODEL or not STATE.exists():
            owner = {} if previous.get("model") == LOCAL_MODEL else previous
            snapshot = {"revision": current.get("revision"), "overrides": owner}
            STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=STATE.parent, delete=False) as file:
                json.dump(snapshot, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(file.name, STATE)
        return {"model": LOCAL_MODEL, "thinking": "off", "fast": False}
    if previous.get("model") != LOCAL_MODEL:
        return previous
    snapshot = json.loads(STATE.read_text()) if STATE.exists() else {}
    return snapshot.get("overrides", snapshot)  # Older snapshots contain the overrides directly.


async def set_pipeline(session, base, pipeline):
    if base is None:
        command = {OFFLINE_PIPELINE: "offline", FRONTIER_PIPELINE: "frontier"}[pipeline]
        if await remote_control(session, command) != "ok":
            raise RuntimeError("HA rejected the pipeline change")
    else:
        async with session.post(f"{base}/api/services/select/select_option",
                                json={"entity_id": PUCK_SELECT, "option": pipeline},
                                allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError("HA rejected the pipeline change")


async def apply_mode(session, base, offline, *, warm=True):
    global _warm_task
    pipeline = OFFLINE_PIPELINE if offline else FRONTIER_PIPELINE
    current = await asyncio.to_thread(oc_rpc, INFERENCE + "get", {})
    overrides = target_overrides(current, offline)
    if current["overrides"] != overrides:
        await asyncio.to_thread(oc_rpc, INFERENCE + "update", {
            "expected_revision": current["revision"],
            "patch": {key: overrides.get(key) for key in ("model", "thinking", "fast")},
        })
    if await entity_state(session, base, PUCK_SELECT) != pipeline:
        await set_pipeline(session, base, pipeline)
    actual = await asyncio.to_thread(oc_rpc, INFERENCE + "get", {})
    if (actual["overrides"] != overrides or actual["effective"] != {**actual["defaults"], **overrides}
            or await entity_state(session, base, PUCK_SELECT) != pipeline):
        raise RuntimeError("Requested mode not active in both Gateway and HA")
    if not offline:
        STATE.unlink(missing_ok=True)
    elif warm and (_warm_task is None or _warm_task.done()):
        _warm_task = asyncio.create_task(asyncio.to_thread(warm_ollama))
    log.info("Verified voice mode: %s", pipeline)


async def watch():
    while True:
        try:
            async with ha_session() as (session, base):
                applied = None
                verify_at = 0
                while True:
                    requested = await entity_state(session, base, TOGGLE_ENTITY)
                    if requested not in ("on", "off"):
                        raise RuntimeError("HA voice mode toggle unavailable")
                    if requested != applied or time.monotonic() >= verify_at:
                        await apply_mode(session, base, requested == "on", warm=requested != applied)
                        verify_at = time.monotonic() + 60
                        applied = requested
                    await asyncio.sleep(2)
        except Exception as error:
            log.warning("Voice mode not verified (%s), retrying in 2s", type(error).__name__)
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(watch())
