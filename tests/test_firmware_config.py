"""Static contract tests for the device firmware config.

These run without hardware and catch the exact deviations found in the audit:
unpinned package source, missing API/OTA encryption, and changed audio parameters.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / "firmware" / "sovereign-voice.yaml"
SECRETS = ROOT / "firmware" / "secrets.yaml"
CORE = ROOT / "firmware" / "core" / "core.yaml"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_local_audited_core_is_used() -> None:
    text = read(FIRMWARE)
    assert "core/core.yaml" in text
    assert "ref: main" not in text
    assert "refresh: 0s" not in text


def test_core_copy_matches_documented_diagnostic_baseline() -> None:
    # Includes shared startup guards and locked local assets. See core/README.md.
    import hashlib
    assert hashlib.sha256(CORE.read_bytes()).hexdigest() == (
        "d8b48b5c7ee1f9a9ee60a68a45f08be2cca43c9f12307a4c9244215980803591"
    )


def test_bernie_only_wake_word_models() -> None:
    text = read(CORE)
    assert "wake-words/hey-bernie/hey_bernie.json" in text
    assert "id: hey_bernie" in text
    assert "id: stop" in text
    for removed in ("alexa.json", "okay_nabu.json", "hey_jarvis.json", "hey_mycroft.json"):
        assert removed not in text


def test_api_encryption_is_enabled() -> None:
    text = read(FIRMWARE)
    assert re.search(r"^api:\s*$", text, re.M)
    assert "encryption:" in text
    assert "key: !secret api_encryption_key" in text


def test_ota_uses_encryption_not_password() -> None:
    text = read(FIRMWARE)
    assert "!extend ota_esphome" in text
    assert re.search(r"^ota:\s*$", text, re.M)
    assert "encryption:" in text
    assert "ota_password" not in text


def test_first_run_provisioning_exists() -> None:
    text = read(FIRMWARE)
    assert "captive_portal:" in text
    assert 'ssid: "Sovereign Voice Setup"' in text
    assert "ap_password" in text


def test_halifax_timezone_and_volume_clamps() -> None:
    text = read(FIRMWARE)
    assert 'posix_timezone: "AST4ADT,M3.2.0,M11.1.0"' in text
    assert "volume_min: '0.5'" in text
    assert "volume_max: '0.8'" in text


def test_aec_parameters_are_the_audited_ones() -> None:
    text = read(CORE)
    for expected in (
        "aec_frame_size: '128'",
        "aec_filter_length: '512'",
        "aec_ref_gain: 30db",
        "aec_playback_gain_db: '-12'",
        "tdm_slots: 4",
        "microphone_slots:",
        "reference_slot: ${aec_ref_slot}",
    ):
        assert expected in text
    assert "frame_size: ${aec_frame_size}" in text
    assert "filter_length: ${aec_filter_length}" in text


def test_voice_and_led_contract() -> None:
    text = read(CORE)
    assert "use_wake_word: false" in text
    assert "led_num: '7'" in text
    assert "micro_wake_word:" in text
    assert "media_player: external_media_player" in text


def test_esphome_min_version() -> None:
    assert "min_version: 2026.11.0" in read(CORE)


def test_secrets_are_private() -> None:
    if not SECRETS.exists():
        import pytest
        pytest.skip("local provisioning check requires private secrets.yaml")
    mode = stat.S_IMODE(SECRETS.stat().st_mode)
    assert mode & 0o077 == 0, f"secrets.yaml mode is {oct(mode)}; expected 0600"
    ignored = subprocess.run(
        ["git", "-C", str(ROOT), "check-ignore", "-q", "firmware/secrets.yaml"]
    )
    assert ignored.returncode == 0, "firmware/secrets.yaml is not gitignored"


def test_locked_assets_reject_modified_bytes(tmp_path, monkeypatch):
    import hashlib
    import importlib.util
    import json
    import pytest

    spec = importlib.util.spec_from_file_location("assets", ROOT / "scripts/firmware_assets.py")
    assets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(assets)
    monkeypatch.setattr(assets, "ROOT", tmp_path)
    (tmp_path / "assets.lock.json").write_text(json.dumps({
        "tone.mp3": {"cache": "tone", "sha256": hashlib.sha256(b"tone").hexdigest()}
    }))
    with pytest.raises(SystemExit, match="Missing cached"):
        assets.stage(tmp_path, offline=True)
    (tmp_path / "tone").write_bytes(b"tone")
    assets.stage(tmp_path, offline=True)
    (tmp_path / "assets/tone.mp3").write_bytes(b"changed")
    with pytest.raises(SystemExit, match="Unreviewed"):
        assets.stage(tmp_path, offline=True)


def test_ha_events_share_a_fresh_assist_turn_id():
    text = read(CORE)
    start = text.split("  on_start:", 1)[1].split("  on_listening:", 1)[0]
    assert "id(diagnostic_turn_id)" in start and "random_uint32()" in start
    for event_name in ("esphome.stt_text", "esphome.tts_uri"):
        block = text.split("event: " + event_name, 1)[1].split("\n\n", 1)[0]
        assert "turn_id: !lambda return id(diagnostic_turn_id);" in block
