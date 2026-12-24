"""Shared environment conversion for the two processes."""
import math
import re
from typing import Mapping, Optional

SAFE_USER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _bool(value: str, name: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be 0/1, true/false, yes/no, or on/off")


def _int(env: Mapping[str, str], name: str, default: int, minimum: int = 0) -> int:
    value = int(env.get(name, str(default)))
    if name.endswith("_PORT") and value > 65535:
        raise ValueError(f"{name} must be <= 65535")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _float(
    env: Mapping[str, str], name: str, default: float, minimum: Optional[float] = None
) -> float:
    value = float(env.get(name, str(default)))
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if (minimum is not None) and (value < minimum):
        raise ValueError(f"{name} must be >= {minimum}")
    return value
