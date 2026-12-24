"""Detached embedding request, capture, and HA webhook retry pipeline."""

from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

import aiohttp

from speaker_embed.audio import pcm16_wav_bytes

from speaker_embed.settings import SAFE_USER

from .config import TeeConfig

_LOGGER = logging.getLogger(__name__)

# Version the webhook envelope independently of the package/Wyoming protocol.
STAMP_SCHEMA_VERSION = 1
STAMP_MAX_AGE_SECONDS = 5.0
_MAX_TRACKED_DEVICES = 256
SourceMark = tuple[float, str, float]


def _finite_number(value: Any) -> bool:
    # bool is an int in Python, but not a timestamp or a cosine score.
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Utterance:
    chunks: tuple[bytes, ...]
    sample_rate: int
    width: int
    channels: int

    @property
    def pcm(self) -> bytes:
        return b"".join(self.chunks)

    def to_wav(self) -> bytes:
        if self.width != 2:
            raise ValueError("speaker identification requires PCM16 audio")
        return pcm16_wav_bytes(
            self.pcm, sample_rate=self.sample_rate, channels=self.channels
        )


class WebhookPoster:
    def __init__(self, session: aiohttp.ClientSession, config: TeeConfig):
        self.session = session
        self.url = config.ha_webhook_url
        self.timeout = aiohttp.ClientTimeout(total=config.webhook_timeout_seconds)
        self.retries = config.webhook_retries
        self.retry_base = config.webhook_retry_base_seconds
        self.retry_max = config.webhook_retry_max_seconds

    async def post(
        self,
        stamp: Mapping[str, Any],
        *,
        is_current: Optional[Callable[[], bool]] = None,
        deadline: Optional[float] = None,
    ) -> bool:
        if not self.url:
            _LOGGER.warning("HA_WEBHOOK_URL is empty; identity stamp was not posted")
            return False
        for attempt in range(self.retries + 1):
            # A retry must not give an old result a fresh lifetime. The receiver
            # must also check source_ts: an already in-flight request can be late.
            if is_current is not None and not is_current():
                return False
            timeout = self.timeout
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                timeout = aiohttp.ClientTimeout(total=min(remaining, self.timeout.total))
            retryable = False
            retry_after: Optional[float] = None
            try:
                async with self.session.post(
                    self.url, json=dict(stamp), timeout=timeout, allow_redirects=False
                ) as response:
                    await response.read()
                    if 200 <= response.status < 300:
                        return True
                    retryable = (
                        response.status in {408, 425, 429} or response.status >= 500
                    )
                    retry_header = response.headers.get("Retry-After")
                    if retry_header is not None:
                        try:
                            retry_after = max(0.0, float(retry_header))
                        except ValueError:
                            retry_after = None
                    _LOGGER.warning(
                        "HA webhook returned status %d (attempt %d/%d)",
                        response.status,
                        attempt + 1,
                        self.retries + 1,
                    )
            except (aiohttp.ClientError, asyncio.TimeoutError):
                retryable = True
                _LOGGER.warning(
                    "HA webhook unavailable (attempt %d/%d)",
                    attempt + 1,
                    self.retries + 1,
                )

            if (not retryable) or (attempt >= self.retries):
                return False
            delay = min(self.retry_max, self.retry_base * (2**attempt))
            if retry_after is not None:
                delay = min(self.retry_max, retry_after)
            if deadline is not None and time.monotonic() + delay >= deadline:
                return False
            await asyncio.sleep(delay)
        return False


class IdentityDispatcher:
    """Run diagnostics independently of the STT relay."""

    def __init__(
        self,
        config: TeeConfig,
        session: Optional[aiohttp.ClientSession] = None,
    ):
        self.config = config
        self._session = session
        self._owns_session = session is None
        # Process-local high-water marks, not HA Assist turn correlation. Keep
        # them until expiry even when embedding fails, so older work stays dead.
        self._latest: dict[str, SourceMark] = {}

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                headers={"User-Agent": "wyoming-tee/1.0"}
            )
        return self._session

    @staticmethod
    def _write_capture(root: Path, user: str, wav_bytes: bytes) -> Path:
        if not SAFE_USER.fullmatch(user):
            raise ValueError("capture user contains unsupported characters")
        user_dir = root / user
        user_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        path = user_dir / f"{timestamp}-{uuid.uuid4().hex}.wav"
        with path.open("xb") as output_file:
            output_file.write(wav_bytes)
            output_file.flush()
        return path

    def mark_source(self, device_id: str, utterance_ts: float) -> SourceMark | None:
        """Invalidate older work even if no worker slot is available."""
        if (
            not isinstance(device_id, str)
            or not device_id.strip()
            or len(device_id) > 128
            or not _finite_number(utterance_ts)
            or utterance_ts <= 0
        ):
            _LOGGER.warning("Skipping identity with invalid source metadata")
            return
        age = time.time() - utterance_ts
        if not 0 <= age <= STAMP_MAX_AGE_SECONDS:
            _LOGGER.warning("Skipping identity outside source freshness window")
            return
        started = time.monotonic()
        self._latest = {
            device: mark
            for device, mark in self._latest.items()
            if mark[2] >= started
        }
        previous = self._latest.get(device_id)
        if previous is not None and utterance_ts <= previous[0]:
            _LOGGER.warning("Skipping replayed or out-of-order identity request")
            return
        if previous is None and len(self._latest) >= _MAX_TRACKED_DEVICES:
            _LOGGER.warning("Skipping identity: source tracking capacity reached")
            return
        # Generated here because the current proxy supplies no Assist turn ID.
        # This ID is ONLY useful for stamp deduplication, not for personalization.
        turn_id = uuid.uuid4().hex
        mark = (utterance_ts, turn_id, started + STAMP_MAX_AGE_SECONDS - age)
        self._latest[device_id] = mark
        return mark

    async def process(
        self,
        utterance: Utterance,
        *,
        device_id: str,
        utterance_ts: float,
        capture_user: str = "",
        mark: SourceMark | None = None,
        on_match: Callable[[str], None] | None = None,
    ) -> None:
        if mark is None:
            mark = self.mark_source(device_id, utterance_ts)
        if mark is None or mark[0] != utterance_ts or self._latest.get(device_id) != mark:
            return
        turn_id = mark[1]

        def is_current() -> bool:
            return (
                self._latest.get(device_id) == mark
                and time.monotonic() <= mark[2]
                and 0 <= time.time() - utterance_ts <= STAMP_MAX_AGE_SECONDS
            )

        try:
            # Joining chunks and constructing a WAV can copy megabytes. Keep it
            # off the event loop that is relaying the STT transcript.
            wav_bytes = await asyncio.to_thread(utterance.to_wav)
        except Exception:
            _LOGGER.exception("Skipping identity for unsupported audio format")
            return

        if capture_user:
            try:
                path = await asyncio.to_thread(
                    self._write_capture,
                    self.config.capture_dir,
                    capture_user,
                    wav_bytes,
                )
                _LOGGER.info("Captured enrollment utterance at %s", path)
            except Exception:
                _LOGGER.exception("Could not save enrollment capture")

        if not is_current():
            return
        session = await self._get_session()
        identify_timeout = aiohttp.ClientTimeout(
            total=min(self.config.identify_timeout_seconds, max(0.001, mark[2] - time.monotonic()))
        )
        try:
            async with session.post(
                self.config.embed_url,
                params={"device_id": device_id},
                data=wav_bytes,
                headers={"Content-Type": "audio/wav"},
                timeout=identify_timeout, allow_redirects=False,
            ) as response:
                if response.status < 200 or response.status >= 300:
                    await response.read()
                    _LOGGER.warning(
                        "Embedding service returned status %d", response.status
                    )
                    return
                result = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            _LOGGER.warning("Embedding service unavailable; identity stamp omitted")
            return
        if not isinstance(result, dict):
            _LOGGER.warning("Embedding service returned a non-object response")
            return

        user_id = result.get("user_id")
        confidence = result.get("confidence")
        if (
            not isinstance(user_id, str)
            or not SAFE_USER.fullmatch(user_id)
            or not _finite_number(confidence)
            or not -1 <= confidence <= 1
            or ("device_id" in result and result["device_id"] != device_id)
            or ("enforced" in result and type(result["enforced"]) is not bool)
        ):
            _LOGGER.warning("Embedding response has invalid identity fields")
            return
        status = result.get("status")
        if not isinstance(status, str) or status not in {"accepted", "unknown", "uncertain"}:
            # Older embedding services may omit status. Never infer acceptance
            # from a name or confidence alone; their result remains neutral.
            status = "unknown"
        if status != "accepted" or user_id == "unknown":
            user_id = "unknown"
            if status == "accepted":
                status = "unknown"
        stamp = {
            "schema_version": STAMP_SCHEMA_VERSION,
            "status": status,
            "device_id": device_id,
            "turn_id": turn_id,
            "turn_id_scope": "tee-local",
            "user_id": user_id,
            "confidence": float(confidence),
            "source_ts": utterance_ts,
            # Compatibility alias; never replace either timestamp on retry.
            "ts": utterance_ts,
            "enforced": (
                status == "accepted"
                and result.get("enforced") is True
                and not self.config.shadow
            ),
        }
        # The optional reply belongs to this exact socket, not to the diagnostic
        # webhook. Never wait for retries or publish a candidate/shadow match.
        if on_match:
            on_match(user_id if stamp["enforced"] and is_current() else "")
        await WebhookPoster(session, self.config).post(stamp, is_current=is_current, deadline=mark[2])

    async def close(self) -> None:
        if self._owns_session and (self._session is not None):
            await self._session.close()
            self._session = None
