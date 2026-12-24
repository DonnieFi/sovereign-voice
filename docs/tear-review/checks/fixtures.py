"""Tear's local subprocess helper. Inputs and outputs stay on stdio."""

import asyncio
import importlib.util
import json
import logging
import os
from pathlib import Path
import sys

logging.disable(logging.CRITICAL)
root = Path(os.environ["REVIEW_ROOT"]).resolve()
role = sys.argv[1]
if role == "ha":
    source = root / "openclaw-assist-bridge"
    sys.path[:0] = [str(source), str(source / "tests")]
    import test_conversation_recovery as recovery
    from custom_components.openclaw_voice.conversation_recovery import ConversationRequest
    from custom_components.openclaw_voice.conversation_state import Conversations
    from custom_components.openclaw_voice.timing import LocalTimings
    from custom_components.openclaw_voice.transport import VoiceTransportError

    async def trial(v):
        runtime = recovery.Runtime()
        runtime.capabilities = {
            "caller_bound_conversations": True,
            "session_modes": ["persistent", "per_conversation"],
        }
        runtime.modes = Conversations(clock=lambda: runtime.now)
        runtime.modes.select("sticky-id", runtime.default_mode, runtime.epoch, "per_conversation")
        caller = {"kind": "ha_user", "id": "synthetic"}

        async def ask(key, who):
            span = LocalTimings().start("conversation")
            request = ConversationRequest(runtime, key, span, caller=who)
            async for _ in request.events("synthetic", recovery.prepare):
                pass

        await ask("sticky-id", caller)
        runtime.now = v["seconds"]
        if v.get("pairChanged"):
            runtime.caller = "fixture-replacement"
        for j in range(v["intervening"]):
            await ask("other-" + str(j), None)
        submitted = len(runtime.posts)
        try:
            await ask("sticky-id", caller)
            error = None
        except VoiceTransportError as exc:
            error = exc.code
        opened = [
            {"id": identity, "mode": mode, "caller": who}
            for (identity, mode, _), who in zip(runtime.opens, runtime.open_callers)
        ]
        return dict(opened=opened, error=error, dispatched=len(runtime.posts) - submitted)
elif role == "node":
    import esphome.config_validation as cv

    def adapter(name, parent):
        path = parent / "components" / "openclaw_node" / "__init__.py"
        spec = importlib.util.spec_from_file_location(name, path)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m

    standalone = adapter("standalone", root / "esphome-claw-node")
    hybrid = adapter("hybrid", root / "sovereign-voice" / "integrations" / "esphome-openclaw-node")

    async def trial(v):
        def accepts(m):
            try:
                return m.gateway_url(v["url"]) == v["url"]
            except cv.Invalid:
                return False

        return {"standalone": accepts(standalone), "hybrid": accepts(hybrid)}
else:
    raise ValueError(role)


async def main():
    for line in sys.stdin:
        print(json.dumps(await trial(json.loads(line))), flush=True)


asyncio.run(main())
