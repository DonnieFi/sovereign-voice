"""Hardware acceptance test: parse an ESPHome serial log.

Skip unless a serial log is provided. The firmware logs `wake=Hey Bernie` from
micro_wake_word; the voice_assistant component logs its state transitions.
HA event evidence checks a single turn separately (test_ha_events.py).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOG = Path(os.environ.get("SERIAL_LOG", ROOT / "logs" / "serial-latest.log"))


def test_serial_log_exists_or_skip() -> None:
    if not LOG.exists():
        pytest.skip(f"no serial log at {LOG}; run scripts/logs.sh during a wake-word test")


def test_wake_word_marker_present() -> None:
    if not LOG.exists():
        pytest.skip("no serial log")
    text = LOG.read_text(errors="replace")
    assert "wake=Hey Bernie" in text, "no Hey Bernie handoff in serial log"
    assert "start-assist" in text or "voice_assistant" in text or "Voice Assistant" in text
