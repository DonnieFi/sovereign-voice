"""Stage verified audio assets for ESPHome, including offline builds."""
import hashlib
import json
import os
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / "firmware"


def stage(cache, offline=False):
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    for name, spec in json.loads((ROOT / "assets.lock.json").read_text()).items():
        target = assets / name
        source = cache / spec["cache"]
        if target.is_file():
            data = target.read_bytes()
        elif source.is_file():
            data = source.read_bytes()
        elif offline:
            raise SystemExit(f"Missing cached firmware asset: {name}")
        else:
            with urllib.request.urlopen(spec["url"], timeout=30) as response:
                data = response.read(2**20)
        if hashlib.sha256(data).hexdigest() != spec["sha256"]:
            raise SystemExit(f"Unreviewed firmware asset: {name}")
        if not target.exists():
            target.write_bytes(data)


if __name__ == "__main__":
    stage(Path(os.getenv("SOVEREIGN_BASELINE_CACHE", ROOT / ".esphome")))
