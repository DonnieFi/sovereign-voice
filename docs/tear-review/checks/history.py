"""Real HA bridge transport with a recording Gateway host on loopback."""

import asyncio
import json
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from aiohttp import ClientSession

sys.path.insert(0, str(Path(os.environ["REVIEW_ROOT"]).resolve() / "openclaw-assist-bridge"))
from custom_components.openclaw_voice.client import VoiceClient
from custom_components.openclaw_voice.conversation_recovery import ConversationRequest
from custom_components.openclaw_voice.conversation_state import Conversations
from custom_components.openclaw_voice.timing import LocalTimings

logging.disable(logging.CRITICAL)
fixture = json.loads(sys.stdin.readline())
assert fixture["url"].startswith("http://127.0.0.1:")


async def main():
    async with ClientSession() as http:
        client = VoiceClient(http, fixture["url"], fixture["token"], "r1")
        clock = 0
        runtime = SimpleNamespace(
            client=client,
            epoch="synthetic:r1",
            default_mode="persistent",
            modes=Conversations(clock=lambda: clock),
            actions=SimpleNamespace(get_mode=lambda _: None),
        )

        async def refresh():
            runtime.capabilities = await client.capabilities()

        async def prepare(_):
            return {}

        runtime.refresh = refresh
        await refresh()
        assert runtime.capabilities["caller_bound_conversations"]
        assert {"persistent", "per_conversation"} <= set(runtime.capabilities["session_modes"])

        async def ask(key):
            caller = {"kind": "ha_user", "id": "synthetic"} if key == "a" else None
            request = ConversationRequest(
                runtime, key, LocalTimings().start("conversation"), caller=caller
            )
            events = [x async for x in request.events("fixture", prepare)]
            assert events[-1]["type"] == "done"

        runtime.modes.select("a", runtime.default_mode, runtime.epoch, "per_conversation")
        await ask("a")
        clock = fixture["seconds"]
        if fixture["intervening"]:
            await ask("b")
        await ask("a")


asyncio.run(main())
