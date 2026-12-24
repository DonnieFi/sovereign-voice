"""Presentation only. Nothing here sets caller identity or changes the transcript."""
from __future__ import annotations

from dataclasses import dataclass, field
import hmac
import re
import secrets

COLOURS = {"orange", "purple", "pink", "blue"}


@dataclass(frozen=True)
class Speaker:
    name: str
    colour: str

    def greet(self, text: str) -> str:
        text = text.strip()
        if not text or re.match(
            rf"^(?:(?:hey|hi|hello)[ ,]+)?{re.escape(self.name)}(?:\s*[,!:;.…?]|\s*$)",
            text, re.IGNORECASE,
        ):
            return text
        return f"{self.name}, {text}"


@dataclass(frozen=True)
class Settings:
    satellite: str
    stt_engine: str
    device: str
    key: bytes = field(repr=False)
    speakers: dict[str, Speaker]

    @classmethod
    def parse(cls, cfg: dict) -> Settings:
        key = bytes.fromhex(cfg["reply_key"])
        if len(key) != 32:
            raise ValueError("Expected a 32-byte reply key")
        if not re.fullmatch(r"assist_satellite\.[a-z0-9_]+", cfg["satellite"]):
            raise ValueError("Expected a satellite entity")
        if not re.fullmatch(r"stt\.[a-z0-9_]+", cfg["stt_engine"]):
            raise ValueError("Expected a speech recognition entity")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", cfg["device_id"]):
            raise ValueError("Invalid tee device")
        speakers = {}
        for uid, item in cfg["speakers"].items():
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", uid)
                    or uid.lower() in {"unknown", "unavailable", "none", "guest"}):
                raise ValueError("Invalid speaker ID")
            name, colour = item["name"], item["colour"]
            if not re.fullmatch(r"[^\W\d_][^\W\d_ '\-’]{0,39}", name) or colour not in COLOURS:
                raise ValueError("Invalid spoken name or ring colour")
            speakers[uid] = Speaker(name.strip(), colour)
        if not speakers:
            raise ValueError("No speakers configured")
        return cls(cfg["satellite"], cfg["stt_engine"], cfg["device_id"], key, speakers)


class Turn:
    """One challenge, one reply, no shared 'last speaker' state."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.nonce = secrets.token_hex(16)
        self.speaker: Speaker | None = None

    def accept(self, event) -> None:
        if not self.nonce:
            return
        nonce, self.nonce = self.nonce, ""
        if getattr(event, "type", None) != "sv-reply-v1" or not isinstance(event.data, dict):
            return
        proof = event.data.get("proof")
        if not isinstance(proof, str) or not re.fullmatch("[0-9a-f]{64}", proof):
            return
        for uid, speaker in self.settings.speakers.items():
            message = f"sv1:{nonce}:{self.settings.device}:{uid}".encode()
            expected = hmac.digest(self.settings.key, message, "sha256").hex()
            if hmac.compare_digest(proof, expected):
                self.speaker = speaker
                return


def puck_text(text: str, speaker: Speaker | None) -> str:
    """Colour metadata is sent only to ESPHome, never to the speech engine."""
    if speaker and text.strip():
        return f"[sv:{speaker.colour}] {text}"
    # Do not let a quoted or model-generated control prefix select a colour.
    return " " + text if text.startswith("[sv:") else text
