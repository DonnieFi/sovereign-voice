"""Static tests for the vendored speaker-ID service and HA diagnostics.

No model weights, GPU, or live HA are required. These check that the pieces are
present, licensed, and wired to matching diagnostic endpoints.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEAKER = ROOT / "integrations" / "clawvoice-speaker-id"
HA = ROOT / "ha"


def test_speaker_service_is_vendored() -> None:
    assert (SPEAKER / "speaker_embed" / "app.py").is_file()
    assert (SPEAKER / "wyoming_tee" / "proxy.py").is_file()
    assert (SPEAKER / "README.md").is_file()


def test_speaker_service_license_is_present() -> None:
    license_text = (SPEAKER / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text


def test_ha_package_stamps_last_speaker() -> None:
    package = (HA / "packages" / "sovereign_speaker_id.yaml").read_text(encoding="utf-8")
    assert "sovereign_speaker_id_stamp" in package
    assert "sovereign_speaker_webhook_id" in package
    assert "input_text.sovereign_last_speaker" in package
    assert "sovereign_speaker_name" in package
    assert 'state: "unknown"' in package
    assert 'state: "Unknown"' in package
    assert 'local_only: true' in package


def test_example_configuration_matches_launchers_and_receiver():
    env = dict(line.split("=", 1) for line in (HA / "speaker-id.env.example").read_text().splitlines()
               if line and not line.startswith("#"))
    assert env["SPEAKER_HOST"] == "127.0.0.1"
    assert env["SHADOW"] == "1"
    assert env["REAL_STT_PORT"] == "10300"
    assert f'tcp://127.0.0.1:{env["REAL_STT_PORT"]}' in (ROOT / "scripts/run-wyoming-onnx-asr.sh").read_text()
    assert f'expected_device_id: "{env["DEVICE_ID"]}"' in (HA / "packages/sovereign_speaker_id.yaml").read_text()


def test_installation_examples_agree_with_stack():
    def env(path):
        return dict(line.split("=", 1) for line in path.read_text().splitlines()
                    if line and not line.startswith("#"))

    stack = env(HA / "speaker-id.env.example")
    for service in ["speaker-embed", "wyoming-tee"]:
        settings = env(SPEAKER / f"{service}.env.example")
        for name in stack.keys() & settings.keys():
            assert stack[name] == settings[name], name
