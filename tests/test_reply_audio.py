"""Exercise the actual firmware callbacks without a microphone or speaker."""
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def test_reply_audio(tmp_path):
    exe = tmp_path / "reply-audio"
    subprocess.run(
        ["g++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
         "-I", str(ROOT / "firmware"), str(ROOT / "tests/reply_audio.cpp"), "-o", str(exe)],
        check=True, timeout=30,
    )
    subprocess.run([str(exe)], check=True, timeout=5)
