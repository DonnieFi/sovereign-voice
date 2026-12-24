"""Exercise both mode destinations without touching the live HA or Gateway."""
import asyncio
import importlib.util
import io
import json
import runpy
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("mode_sync", Path(__file__).resolve().parents[1] / "scripts/mode-sync.py")
mode = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mode)


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    monkeypatch.setattr(mode, "STATE", tmp_path / "frontier.json")
    monkeypatch.setattr(mode, "_warm_task", None)


class HA:
    def __init__(self, status=200, stick=True):
        self.pipeline = mode.FRONTIER_PIPELINE
        self.status = status
        self.stick = stick
        self.updates = 0

    def post(self, _url, *, json, allow_redirects):
        assert not allow_redirects
        self.updates += 1
        return self._update(json["option"])

    def _update(self, pipeline):
        ha = self

        class Response:
            async def __aenter__(self):
                if ha.status == 200 and ha.stick:
                    ha.pipeline = pipeline
                return ha

            async def __aexit__(self, *_):
                pass

        return Response()


@pytest.mark.parametrize(("status", "stick"), [(200, True), (503, False), (200, False)])
def test_offline_requires_both_the_active_model_and_pipeline(monkeypatch, caplog, status, stick):
    ha = HA(status, stick)
    defaults = {"model": "frontier", "thinking": "low", "fast": True}
    overrides = {"model": mode.LOCAL_MODEL}  # Same model alone isn't a complete change.
    warmed = []

    async def inline(function, *args):
        return function(*args)

    def rpc(method, params):
        if method.endswith(".update"):
            assert params["expected_revision"] == "current"
            overrides.clear()
            overrides.update((k, v) for k, v in params["patch"].items() if v is not None)
        return {"defaults": defaults, "overrides": overrides.copy(), "effective": {**defaults, **overrides}, "revision": "current"}

    async def entity(session, _, name):
        assert name == mode.PUCK_SELECT
        return session.pipeline

    async def verify():
        if status != 200 or not stick:
            with pytest.raises(RuntimeError):
                await mode.apply_mode(ha, "https://ha.example.invalid", True)
            assert not warmed
        else:
            await mode.apply_mode(ha, "https://ha.example.invalid", True)
            await asyncio.sleep(0)
            assert ha.pipeline == mode.OFFLINE_PIPELINE and warmed == [True]
            await mode.apply_mode(ha, "https://ha.example.invalid", False)
            assert ha.pipeline == mode.FRONTIER_PIPELINE and overrides == {}
            return
        assert "Verified voice mode" not in caplog.text

    monkeypatch.setattr(mode.asyncio, "to_thread", inline)
    monkeypatch.setattr(mode, "oc_rpc", rpc)
    monkeypatch.setattr(mode, "entity_state", entity)
    monkeypatch.setattr(mode, "warm_ollama", lambda: warmed.append(True))
    asyncio.run(verify())
    assert ha.updates > 0


def test_connection_refuses_to_send_a_token_over_plain_http(monkeypatch):
    monkeypatch.setenv("SOVEREIGN_HA_URL", "http://ha.example.invalid")
    with pytest.raises(ValueError, match="verified HTTPS"):
        mode.ha_connection()


def test_owner_settings_survive_partial_update_and_restart():
    owner = {"model": "provider/custom", "thinking": "medium", "fast": True}
    assert mode.target_overrides({"overrides": owner}, False) == owner
    local = mode.target_overrides({"overrides": owner}, True)
    assert local == {"model": mode.LOCAL_MODEL, "thinking": "off", "fast": False}
    assert mode.STATE.stat().st_mode & 0o077 == 0
    assert mode.target_overrides({"overrides": local}, True) == local
    assert mode.target_overrides({"overrides": local}, False) == owner
    replacement = {"model": "provider/new"}
    assert mode.target_overrides({"overrides": replacement}, False) == replacement


def test_revision_conflict_refreshes_preferences_before_reconciling(monkeypatch):
    old = {"model": "provider/original"}
    new = {"model": "provider/changed", "thinking": "high", "fast": True}
    value = {"revision": "r1", "overrides": old}
    ha = HA()

    def rpc(method, params):
        if method.endswith(".update"):
            if params["expected_revision"] == "r1":
                value.update(revision="r2", overrides=new)
                raise RuntimeError("revision conflict")
            assert params["expected_revision"] == value["revision"]
            value.update(revision="r3", overrides={k: v for k, v in params["patch"].items() if v is not None})
        return {**value, "defaults": {}, "effective": value["overrides"]}

    async def entity(session, _, name):
        return session.pipeline

    async def exercise():
        with pytest.raises(RuntimeError, match="revision conflict"):
            await mode.apply_mode(ha, "https://ha.example.invalid", True, warm=False)
        ha.stick = False
        with pytest.raises(RuntimeError, match="not active"):
            await mode.apply_mode(ha, "https://ha.example.invalid", True, warm=False)
        ha.stick = True
        await mode.apply_mode(ha, "https://ha.example.invalid", True, warm=False)
        await mode.apply_mode(ha, "https://ha.example.invalid", False)
        assert value["overrides"] == new
        assert not mode.STATE.exists()
    monkeypatch.setattr(mode, "oc_rpc", rpc)
    monkeypatch.setattr(mode, "entity_state", entity)
    asyncio.run(exercise())


@pytest.mark.parametrize("bad_host", ["-Fbad", "bad host", "alias;id", "https://address", "bad\\nhost"])
def test_ssh_accepts_only_an_inventory_alias(bad_host):
    with pytest.raises(ValueError):
        mode.ssh_command(bad_host)


def test_ssh_transport_is_fixed_and_closes_on_disconnect(monkeypatch, tmp_path):
    token_file = tmp_path / "dedicated"
    token_file.write_text("test-voice-key")
    token_file.chmod(0o600)
    monkeypatch.setenv("SOVEREIGN_HA_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("SOVEREIGN_HA_SSH_HOST", "ha")
    monkeypatch.delenv("SOVEREIGN_HA_URL", raising=False)
    sent = []
    replies = iter([b'"on"\n', b'"offline"\n', b'"ok"\n', b''])

    class Channel:
        def __init__(self):
            self.stdin = self.stdout = self
            self.closed = False

        def write(self, body):
            sent.append(body)

        async def drain(self):
            pass

        async def readline(self):
            return next(replies)

        def close(self):
            self.closed = True

        async def wait(self):
            return 0

    channel = Channel()

    async def start(*argv, **kwargs):
        assert "StrictHostKeyChecking=yes" in argv and "ClearAllForwardings=yes" in argv
        assert argv[-2] == "ha" and "test-voice-key" not in " ".join(argv)
        return channel

    async def exercise():
        async with mode.ha_session() as (session, base):
            assert await mode.entity_state(session, base, mode.TOGGLE_ENTITY) == "on"
            assert await mode.entity_state(session, base, mode.PUCK_SELECT) == mode.OFFLINE_PIPELINE
            await mode.set_pipeline(session, base, mode.FRONTIER_PIPELINE)
            with pytest.raises(RuntimeError):
                await mode.entity_state(session, base, mode.TOGGLE_ENTITY)
    monkeypatch.setattr(mode.asyncio, "create_subprocess_exec", start)
    asyncio.run(exercise())
    assert channel.closed and json.loads(sent[0])["token"] == "test-voice-key"
    assert sent[1:] == [b"toggle\n", b"pipeline\n", b"frontier\n", b"toggle\n"]


def test_loopback_helper_only_accepts_voice_commands(monkeypatch, capsys):
    requests = []
    settings = dict(token="test-secret", toggle=mode.TOGGLE_ENTITY, select=mode.PUCK_SELECT,
                    frontier=mode.FRONTIER_PIPELINE, offline=mode.OFFLINE_PIPELINE)

    class Server:
        status = 200

        def __init__(self, host, port, **kwargs):
            assert host == "127.0.0.1" and port == 8123

        def request(self, method, path, body=None, headers=None):
            assert headers["Authorization"] == "Bearer test-secret"
            requests.append((method, path, body))

        def getresponse(self):
            return self

        def read(self):
            return b'{"state":"on"}'

        def close(self):
            pass

    monkeypatch.setattr("http.client.HTTPConnection", Server)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(settings) + "\ntoggle\noffline\n/other\n"))
    helper = Path(mode.__file__).with_name("ha-mode-control.py")
    runpy.run_path(str(helper), run_name="__main__")
    out = capsys.readouterr().out
    assert [json.loads(line) for line in out.splitlines()] == ["on", "ok", "error"]
    assert "test-secret" not in out
    assert len(requests) == 2
    assert requests[0][1] == "/api/states/" + mode.TOGGLE_ENTITY
    assert requests[1][:2] == ("POST", "/api/services/select/select_option")
    assert json.loads(requests[1][2]) == {"entity_id": mode.PUCK_SELECT, "option": mode.OFFLINE_PIPELINE}
