"""Metadata-only preflight must fail closed, without claiming a trained model."""
import importlib.util
import json
from pathlib import Path
import sys

import pytest

spec = importlib.util.spec_from_file_location(
    "wake_preflight", Path(__file__).resolve().parents[1] / "scripts/wake_training_preflight.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def packages():
    # Test fixtures, not an empirically resolved environment.
    return {name: {
        "microwakeword": "0.1.0", "tensorflow": "2.18.0", "numpy": "2.0.2",
        "piper-sample-generator": "3.2.0", "piper-tts": "1.3.0",
        "torch": "2.5.1", "torchaudio": "2.5.1",
        "audiomentations": "0.33.0"}.get(name, "1.0.0") for name in probe.REQUIREMENTS}


def manifest(tmp_path):
    # Deliberately NOT a real model. Structural pass must not imply usable TFLite.
    model = tmp_path / "test.tflite"
    model.write_bytes(b"\0\0\0\0TFL3fixture-not-a-real-model")
    doc = {
        "type": "micro", "version": 2, "wake_word": "Hey Bernie",
        "author": "unit-test", "model": "test.tflite", "trained_languages": ["en"],
        "micro": {"probability_cutoff": 0.8, "sliding_window_size": 3,
                  "feature_step_size": 10, "tensor_arena_size": 1024,
                  "minimum_esphome_version": "2024.7"},
    }
    path = tmp_path / "hey-bernie.json"
    path.write_text(json.dumps(doc))
    return path, doc


def test_python_inventory_does_not_import_model_packages():
    result = probe.python_inventory(sys.executable)
    assert result["ok"]
    assert len(result["version"]) == 3
    assert "tensorflow" not in sys.modules
    assert "piper_sample_generator" not in sys.modules


def test_direct_dependency_constraints_and_torch_pairing():
    assert not probe.dependency_errors(packages())
    installed = packages()
    installed.update({"tensorflow": "2.17.0", "numpy": "1.26.4",
                      "torchaudio": "2.6.0", "piper-tts": None})
    errors = probe.dependency_errors(installed)
    for part in ("tensorflow", "numpy", "base versions differ", "missing package: piper-tts"):
        assert any(part in item for item in errors)


def test_release_pin_not_numeric_prefix_only():
    installed = packages()
    installed["piper-sample-generator"] = "3.2.0rc1"
    assert any("piper-sample-generator" in s for s in probe.dependency_errors(installed))


def test_metadata_subprocess_is_isolated_and_does_not_import_torch(monkeypatch):
    calls = []
    def run(command, timeout):
        calls.append(command)
        return {"ok": True, "stdout": '{"version":[3,10,19],"packages":{}}'}
    monkeypatch.setattr(probe, "run", run)
    assert probe.python_inventory("/chosen/python")["ok"]
    assert calls[0][:3] == ["/chosen/python", "-I", "-B"]
    assert "import torch" not in calls[0][-1]
    assert "import tensorflow" not in calls[0][-1]


def test_artifact_structure_hashes_are_not_quantization_proof(tmp_path):
    path, _ = manifest(tmp_path)
    result = probe.artifact_contract(path)
    assert result["ok"]
    assert len(result["model_sha256"]) == len(result["manifest_sha256"]) == 64
    for flag in ("quantization_verified", "streaming_verified", "tensor_arena_verified"):
        assert result[flag] is False


@pytest.mark.parametrize("value", ["../other.tflite", "/tmp/no.tflite",
                                  "https://example.invalid/model.tflite", "x\\escape.tflite"])
def test_model_path_is_confined_and_never_downloaded(tmp_path, value):
    path, doc = manifest(tmp_path)
    doc["model"] = value
    path.write_text(json.dumps(doc))
    result = probe.artifact_contract(path)
    assert not result["ok"]
    assert any("confined" in item for item in result["errors"])


def test_symlink_escape_is_rejected(tmp_path):
    path, doc = manifest(tmp_path)
    other = tmp_path / "subdir"
    other.mkdir()
    (other / "link.tflite").symlink_to(tmp_path / "test.tflite")
    doc["model"] = "link.tflite"
    path = other / "hey-bernie.json"
    path.write_text(json.dumps(doc))
    assert "symlink escapes" in " ".join(probe.artifact_contract(path)["errors"])


@pytest.mark.parametrize("key,value", [
    ("probability_cutoff", float("nan")), ("probability_cutoff", True),
    ("sliding_window_size", 0), ("sliding_window_size", True),
    ("feature_step_size", -1), ("tensor_arena_size", None),
    ("minimum_esphome_version", "")])
def test_missing_or_invalid_micro_contract(tmp_path, key, value):
    path, doc = manifest(tmp_path)
    doc["micro"][key] = value
    path.write_text(json.dumps(doc))
    assert not probe.artifact_contract(path)["ok"]


@pytest.mark.parametrize("doc", [[], None, {"wake_word": 42}, {"version": True}])
def test_malformed_manifest_is_reported_not_crashed(tmp_path, doc):
    path = tmp_path / "hey-bernie.json"
    path.write_text(json.dumps(doc))
    assert not probe.artifact_contract(path)["ok"]


def test_missing_pair_bad_header_and_limit(tmp_path, monkeypatch):
    assert not probe.artifact_contract(tmp_path / "absent.json")["ok"]
    path, _ = manifest(tmp_path)
    (tmp_path / "test.tflite").write_bytes(b"not tflite")
    assert not probe.artifact_contract(path)["ok"]
    monkeypatch.setattr(probe, "MAX_MODEL_BYTES", 2)
    assert not probe.artifact_contract(path)["ok"]


def test_fifo_cannot_block_diagnostic(tmp_path):
    import os
    path = tmp_path / "named-pipe"
    os.mkfifo(path)
    with pytest.raises(ValueError, match="regular"):
        probe.bounded_bytes(path, 64)


def test_meminfo_parsing(tmp_path):
    path = tmp_path / "meminfo"
    path.write_text("MemTotal: 10000 kB\nMemAvailable: 3000 kB\nSwapTotal: 900 kB\nSwapFree: 400 kB\n")
    assert probe.memory_inventory(path)["swap_used_bytes"] == 500 * 1024
    assert probe.memory_inventory(path)["available_bytes"] == 3000 * 1024


def test_subprocess_timeout_and_missing_executable_fail_closed(monkeypatch):
    import subprocess
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("diagnostic", 3)
    monkeypatch.setattr(probe.subprocess, "run", timeout)
    assert probe.run(["test"]) == {"ok": False, "error": "TimeoutExpired"}


def test_source_missing_and_dirty_fail_closed(tmp_path, monkeypatch):
    assert not probe.source_inventory(None, probe.TRAINER_SHA)["ok"]
    for rel in ["microwakeword/model_train_eval.py", "notebooks/basic_training_notebook.ipynb"]:
        path = tmp_path / rel
        path.parent.mkdir(exist_ok=True)
        path.touch()
    def run(command, timeout=3):
        if command[-1] == "HEAD":
            return {"ok": True, "stdout": probe.TRAINER_SHA}
        if command[-1] == "--show-toplevel":
            return {"ok": True, "stdout": str(tmp_path)}
        return {"ok": True, "stdout": " M modified.py"}
    monkeypatch.setattr(probe, "run", run)
    assert not probe.source_inventory(tmp_path, probe.TRAINER_SHA)["ok"]


def test_cli_returns_blocked_without_execution_or_firmware_claim(monkeypatch, capsys):
    monkeypatch.setattr(probe, "python_inventory", lambda p: {
        "ok": True, "version": [3, 13, 5], "packages": {}})
    monkeypatch.setattr(probe, "gpu_inventory", lambda: {"ok": False, "error": "not_found"})
    monkeypatch.setattr(probe, "memory_inventory", lambda: {"ok": True,
        "available_bytes": 1024, "total_bytes": 10 * 1024, "swap_used_bytes": 0})
    assert probe.main([]) == 2
    report = json.loads(capsys.readouterr().out)
    assert not report["inventory_ok"]
    assert not report["training_executed"]
    assert not report["models_loaded"]
    assert not report["firmware_ready"]
    assert report["qualification_pending"]
    assert report["artifact"] is None


@pytest.mark.parametrize("value", ["-1", "nan", "inf"])
def test_resource_guardrails_reject_invalid_values(value):
    with pytest.raises(SystemExit) as exc:
        probe.main(["--min-free-gib", value])
    assert exc.value.code == 2


def test_separate_environment_constraints_and_tf_numpy_limit():
    installed = packages()
    installed["torch"] = None
    assert any("audiomentations" in s for s in
               probe.dependency_errors(installed, probe.TRAINER_PACKAGES))
    installed["audiomentations"] = "0.43.1"
    assert not probe.dependency_errors(installed, probe.TRAINER_PACKAGES)
    assert any("torch" in s for s in
               probe.dependency_errors(installed, probe.GENERATOR_PACKAGES))
    assert any("audiomentations" in s for s in
               probe.dependency_errors(installed, probe.GENERATOR_PACKAGES))
    installed["numpy"] = "2.2.6"
    assert any("numpy <2.1" in s for s in
               probe.dependency_errors(installed, probe.TRAINER_PACKAGES))


def test_total_subprocess_deadline_prevents_new_command(monkeypatch):
    import time
    monkeypatch.setattr(probe, "DEADLINE", time.monotonic() - 1)
    def unexpected(*args, **kwargs):
        pytest.fail("expired deadline must not launch a process")
    monkeypatch.setattr(probe.subprocess, "run", unexpected)
    assert probe.run(["test"])["error"] == "total_subprocess_deadline"
