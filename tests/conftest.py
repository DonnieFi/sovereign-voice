"""Exercise the reviewed wrapper even when vendor/ is absent or already patched."""
import hashlib
from pathlib import Path
import subprocess

import pytest

ASR = Path(__file__).resolve().parents[1] / "integrations/wyoming-onnx-asr"


@pytest.fixture(scope="session")
def original_asr():
    source = (ASR / "wyoming_onnx_asr.py.orig").read_bytes()
    assert hashlib.sha256(source).hexdigest() == "fe725e9e7197ada066c557081a013a1d6dfb8dd41a881a3b5f415df5809c8628"
    return source.decode()


@pytest.fixture(scope="session")
def patched_asr(tmp_path_factory, original_asr):
    folder = tmp_path_factory.mktemp("asr")
    path = folder / "wyoming_onnx_asr.py"
    path.write_text(original_asr)
    subprocess.run(["git", "apply", str(ASR / "sovereign.patch")], cwd=folder, check=True, timeout=5)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == (ASR / "patched.sha256").read_text().split()[0]
    return path.read_text()
