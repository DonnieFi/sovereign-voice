#!/usr/bin/env python3
"""Read-only, stdlib-only Hey Bernie inventory. Never imports speech/ML packages.

Exit 0 means inventory and optional export structure passed, NOT train/flash
approval or model qualification. Exit 2 means missing/invalid prerequisites.
All subprocesses have short deadlines; no network, installs or service actions.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

DEADLINE = None

REPO = Path(__file__).resolve().parents[1]
TRAINER_SHA = "4665173cd35f1cff9a61e06fc427f124766c488e"
GENERATOR_SHA = "2971426a55072f7d22fec416ca7800df8bd23207"
# Pinned upstream setup.py / pyproject.toml, not a fully resolved environment lock.
REQUIREMENTS = {
    "microwakeword": "==0.1.0",
    "tensorflow": ">=2.18",
    "numpy": ">=2,<3",
    "piper-sample-generator": "==3.2.0",
    "piper-tts": "==1.3.0",
    "torch": ">=2,<3",
    "torchaudio": "present; same base version as torch",
    "audiomentations": "==0.33.0",
    "audio-metadata": "present; notebook fork revision must be verified separately",
    "datasets": "present",
    "mmap-ninja": "present",
    "pymicro-features": "present",
    "pyyaml": "present",
    "webrtcvad-wheels": "present",
    "webrtcvad": "present; generator declares this separately",
    "ai-edge-litert": "present",
}
TRAINER_PACKAGES = {
    "microwakeword", "tensorflow", "numpy", "audiomentations", "audio-metadata",
    "datasets", "mmap-ninja", "pymicro-features", "pyyaml",
    "webrtcvad-wheels", "ai-edge-litert",
}
GENERATOR_PACKAGES = {
    "piper-sample-generator", "piper-tts", "numpy", "torch", "torchaudio",
    "audiomentations", "webrtcvad",
}
MAX_MODEL_BYTES = 16 * 1024 * 1024  # Diagnostic I/O cap, NOT an ESP32 capacity claim.


def run(command, timeout=3):
    """No shell or environment modifications; do not echo unexpected tool output."""
    if DEADLINE is not None:
        timeout = min(timeout, DEADLINE - time.monotonic())
        if timeout <= 0:
            return {"ok": False, "error": "total_subprocess_deadline"}
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": type(exc).__name__}
    if result.returncode:
        return {"ok": False, "error": "exit_" + str(result.returncode)}
    return {"ok": True, "stdout": result.stdout}


def python_inventory(executable):
    # Metadata enumeration does not import tensorflow/torch/piper or load models.
    code = (
        "import importlib.metadata as m,json,sys\n"
        "versions={}\n"
        "for name in " + repr(list(REQUIREMENTS)) + ":\n"
        " try: versions[name]=m.version(name)\n"
        " except m.PackageNotFoundError: versions[name]=None\n"
        "print(json.dumps({'version':list(sys.version_info[:3]),'packages':versions}))\n"
    )
    result = run([str(executable), "-I", "-B", "-c", code], timeout=5)
    if not result["ok"]:
        return result
    try:
        return {"ok": True, **json.loads(result["stdout"])}
    except (ValueError, TypeError):
        return {"ok": False, "error": "invalid_metadata_response"}


def base_version(value):
    match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", value or "")
    return tuple(int(v or 0) for v in match.groups()) if match else None


def dependency_errors(packages, selected=None):
    """Check known direct constraints only; pip check/import smoke still required."""
    errors = []
    selected = set(REQUIREMENTS) if selected is None else selected
    for name, requirement in REQUIREMENTS.items():
        if name not in selected:
            continue
        value = packages.get(name)
        if not value:
            errors.append("missing package: " + name)
            continue
        version = base_version(value)
        valid = version is not None
        if name == "numpy":
            valid = valid and (2, 0, 0) <= version < (3, 0, 0)
        elif name == "tensorflow":
            valid = valid and version >= (2, 18, 0)
        elif name == "torch":
            valid = valid and (2, 0, 0) <= version < (3, 0, 0)
        elif name == "audiomentations" and "microwakeword" in selected and "piper-sample-generator" not in selected:
            # microWakeWord's Augmentation requires AddColorNoise (audiomentations >= 0.36).
            valid = valid and version >= (0, 36, 0)
        elif requirement.startswith("=="):
            # Require release identity, not merely an equal numeric prefix.
            valid = value == requirement[2:]
        if not valid:
            errors.append("incompatible package: " + name + " requires " + requirement)
    torch = base_version(packages.get("torch"))
    audio = base_version(packages.get("torchaudio"))
    if "torch" in selected and torch and audio and torch != audio:
        errors.append("torch/torchaudio base versions differ")
    tf = base_version(packages.get("tensorflow"))
    numpy = base_version(packages.get("numpy"))
    if ("tensorflow" in selected and tf and tf[:2] == (2, 18)
            and numpy and numpy >= (2, 1, 0)):
        errors.append("tensorflow 2.18 requires numpy <2.1")
    return errors


def source_inventory(path, expected, generator=False):
    if path is None:
        return {"ok": False, "error": "source_directory_not_supplied", "expected_sha": expected}
    path = Path(path).resolve()
    result = run(["git", "-C", str(path), "rev-parse", "HEAD"])
    if not result["ok"]:
        return {"ok": False, "error": "source_git_unreadable", "expected_sha": expected}
    head = result["stdout"].strip()
    # Refuse a parent repository masquerading as a pinned dependency directory.
    top = run(["git", "-C", str(path), "rev-parse", "--show-toplevel"])
    dirty = run(["git", "-C", str(path), "status", "--porcelain", "--untracked-files=all"])
    required = ["piper_sample_generator/__main__.py", "piper_train/vits/commons.py"] if generator else [
        "microwakeword/model_train_eval.py", "notebooks/basic_training_notebook.ipynb"]
    layout_ok = all((path / item).is_file() for item in required)
    clean = dirty["ok"] and not dirty["stdout"].strip()
    root_ok = top["ok"] and Path(top["stdout"].strip()).resolve() == path
    return {"ok": head == expected and clean and layout_ok and root_ok,
            "head": head, "expected_sha": expected, "clean": clean,
            "layout_ok": layout_ok, "root_ok": root_ok}


def memory_inventory(path=Path("/proc/meminfo")):
    try:
        fields = {}
        for line in path.read_text().splitlines():
            key, value = line.split(":", 1)
            fields[key] = int(value.split()[0]) * 1024
        return {"ok": True, "available_bytes": fields["MemAvailable"],
                "total_bytes": fields["MemTotal"],
                "swap_used_bytes": fields["SwapTotal"] - fields["SwapFree"]}
    except (OSError, KeyError, ValueError):
        return {"ok": False, "error": "memory_inventory_unavailable"}


def gpu_inventory():
    result = run(["nvidia-smi",
                  "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
                  "--format=csv,noheader,nounits"], timeout=3)
    if not result["ok"]:
        return result
    try:
        devices = []
        for line in result["stdout"].splitlines():
            name, total, used, free, utilization = [v.strip() for v in line.split(",")]
            devices.append({"name": name, "total_mib": int(total), "used_mib": int(used),
                            "free_mib": int(free), "utilization_percent": int(utilization)})
        if not devices:
            raise ValueError("no_devices")
        return {"ok": True, "devices": devices, "reserved": False}
    except ValueError:
        return {"ok": False, "error": "gpu_inventory_unparseable"}


def bounded_bytes(path, limit):
    # Refuse devices/FIFOs and oversized files before reading. No recursive reads.
    import os
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("not a regular file within diagnostic size limit")
        data = file.read(limit + 1)
        if len(data) > limit:
            raise ValueError("file grew beyond diagnostic size limit")
        return data


def artifact_contract(manifest):
    """Local pair structure/hashes only; NEVER claim quantization or arena proof."""
    report = {"ok": False, "errors": [], "quantization_verified": False,
              "streaming_verified": False, "tensor_arena_verified": False}
    errors = report["errors"]
    manifest = Path(manifest)
    try:
        raw = bounded_bytes(manifest, 64 * 1024)
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("manifest must be an object")
        report["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
        if obj.get("type") != "micro":
            errors.append("type must be micro")
        if type(obj.get("version")) is not int or obj["version"] != 2:
            errors.append("version must be integer 2")
        if obj.get("wake_word", "").strip().casefold() != "hey bernie":
            errors.append("wake_word must be Hey Bernie")
        if not isinstance(obj.get("author"), str) or not obj["author"].strip():
            errors.append("author is required")
        languages = obj.get("trained_languages")
        if not isinstance(languages, list) or not languages or not all(
                isinstance(v, str) and v.strip() for v in languages):
            errors.append("trained_languages must be a nonempty string list")
        micro = obj.get("micro")
        if not isinstance(micro, dict):
            errors.append("micro must be an object")
            micro = {}
        cutoff = micro.get("probability_cutoff")
        if (type(cutoff) not in (int, float) or not math.isfinite(cutoff)
                or not 0 < cutoff < 1):
            errors.append("micro.probability_cutoff must be finite and between 0 and 1")
        for key in ("sliding_window_size", "feature_step_size", "tensor_arena_size"):
            value = micro.get(key)
            if type(value) is not int or value <= 0:
                errors.append("micro." + key + " must be a positive integer from real export/evaluation")
        minimum = micro.get("minimum_esphome_version")
        if not isinstance(minimum, str) or not re.fullmatch(r"\d{4}\.\d{1,2}(?:\.\d+)?", minimum):
            errors.append("micro.minimum_esphome_version is required")
        relative = obj.get("model")
        if (not isinstance(relative, str) or not relative or "://" in relative
                or Path(relative).is_absolute() or ".." in Path(relative).parts
                or "\\" in relative):
            errors.append("model must be a confined relative local path (no network fetch)")
        else:
            model = (manifest.parent / relative).resolve()
            if not model.is_relative_to(manifest.parent.resolve()):
                errors.append("model symlink escapes artifact directory")
            elif model.suffix != ".tflite":
                errors.append("model must be a .tflite file")
            else:
                data = bounded_bytes(model, MAX_MODEL_BYTES)
                if len(data) < 8 or data[4:8] != b"TFL3":
                    errors.append("model lacks TFLite flatbuffer identifier")
                report["model_bytes"] = len(data)
                report["model_sha256"] = hashlib.sha256(data).hexdigest()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        # Error type only: malformed/untrusted artifact contents never echoed.
        errors.append("artifact unreadable or malformed: " + type(exc).__name__)
    report["ok"] = not errors
    return report


def build_report(args):
    blockers = []
    warnings = [
        "Snapshot is not a GPU reservation or permission to disrupt live STT.",
        "Dependency metadata is not a resolver, import, pronunciation or export smoke test.",
        "No dataset size is assumed; free disk is not proof the full recipe fits.",
    ]
    python = python_inventory(args.python)
    if not python["ok"]:
        blockers.append("selected Python could not be inspected")
    else:
        if python.get("version", [])[:2] != [3, 10]:
            blockers.append("isolated Python 3.10 required by the selected notebook")
        blockers.extend("trainer: " + item for item in
                        dependency_errors(python["packages"], TRAINER_PACKAGES))
    generator_python = python_inventory(args.generator_python)
    if not generator_python["ok"]:
        blockers.append("generator Python could not be inspected")
    else:
        if generator_python.get("version", [])[:2] != [3, 10]:
            blockers.append("isolated generator Python 3.10 required by this preparation")
        blockers.extend("generator: " + item for item in
                        dependency_errors(generator_python["packages"], GENERATOR_PACKAGES))
    if str(args.python) == str(args.generator_python):
        warnings.append("Same interpreter selected for trainer/generator; CUDA extras may conflict. "
                        "Use separate isolated environments before GPU setup.")
    sources = {
        "trainer": source_inventory(args.trainer_dir, TRAINER_SHA),
        "generator": source_inventory(args.generator_dir, GENERATOR_SHA, generator=True),
    }
    for name, result in sources.items():
        if not result["ok"]:
            blockers.append(name + " pinned clean source/layout not verified")
    try:
        usage = shutil.disk_usage(args.storage_root)
        disk = {"ok": True, "free_bytes": usage.free, "total_bytes": usage.total,
                "minimum_free_gib_policy": args.min_free_gib}
        if usage.free < args.min_free_gib * 1024**3:
            blockers.append("disk below configured local free-space guardrail")
    except OSError:
        disk = {"ok": False, "error": "storage_root_unavailable"}
        blockers.append("storage root unavailable")
    memory = memory_inventory()
    if not memory["ok"] or memory["available_bytes"] < args.min_available_ram_gib * 1024**3:
        blockers.append("available host RAM unknown/below configured guardrail; leave CPU STT untouched")
    if memory["ok"] and memory["swap_used_bytes"]:
        warnings.append("Swap is in use; defer concurrent model loading/training.")
    gpu = gpu_inventory()
    if not gpu["ok"] or not any(d["free_mib"] >= args.min_gpu_free_gib * 1024
                                for d in gpu.get("devices", [])):
        blockers.append("GPU free memory unknown/below configured guardrail")
    artifact = artifact_contract(args.manifest) if args.manifest else None
    if artifact is not None and not artifact["ok"]:
        blockers.append("export artifact pair missing or invalid")
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "inventory_ok": not blockers, "blockers": blockers, "warnings": warnings,
        "python": python, "generator_python": generator_python,
        "direct_dependency_contract": REQUIREMENTS,
        "sources": sources, "storage": disk, "memory": memory, "gpu": gpu,
        "artifact": artifact, "training_executed": False, "models_loaded": False,
        "firmware_ready": False,
        "qualification_pending": [
            "resolved dependency lock plus pip check and tiny sample/export smoke",
            "human pronunciation check; independently held-out voices/recordings",
            "licensed negatives/confusing phrases and on-satellite wake tests",
            "measured tensor arena, feature parameters and cutoff",
            "one-hour false-wake test then 24-hour soak on final firmware",
        ],
    }


def nonnegative(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be finite and nonnegative")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", default=sys.executable, help="Training interpreter; metadata only")
    parser.add_argument("--generator-python", default=sys.executable,
                        help="Separate generator interpreter; metadata only")
    parser.add_argument("--trainer-dir", type=Path)
    parser.add_argument("--generator-dir", type=Path)
    parser.add_argument("--storage-root", type=Path, default=REPO)
    parser.add_argument("--manifest", type=Path, help="Optional local v2 Hey Bernie export to hash/check")
    parser.add_argument("--min-free-gib", type=nonnegative, default=20)
    parser.add_argument("--min-available-ram-gib", type=nonnegative, default=6)
    parser.add_argument("--min-gpu-free-gib", type=nonnegative, default=4)
    args = parser.parse_args(argv)
    global DEADLINE
    DEADLINE = time.monotonic() + 25
    try:
        report = build_report(args)
    finally:
        DEADLINE = None
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["inventory_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
