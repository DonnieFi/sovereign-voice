"""Bidirectional Wyoming wire proxy with a passive utterance tee."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol, Set

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event, async_write_event

from .config import TeeConfig
from .dispatch import IdentityDispatcher, SourceMark, Utterance
from .protocol import WyomingFrameError, read_raw_event

_LOGGER = logging.getLogger(__name__)

# Measured on the CPU satellite stack: classifier results can trail the
# transcript by 0.8 s. This is a ceiling for the optional frame, not a sleep.
REPLY_WAIT_SECONDS = 1.6


class Dispatcher(Protocol):
    def mark_source(self, device_id: str, utterance_ts: float) -> SourceMark | None: ...

    async def process(
        self,
        utterance: Utterance,
        *,
        device_id: str,
        utterance_ts: float,
        capture_user: str = "",
        mark: SourceMark | None = None,
        on_match: Callable[[str], None] | None = None,
    ) -> None: ...

    async def close(self) -> None: ...


@dataclass
class UtteranceBuffer:
    max_bytes: int
    sample_rate: Optional[int] = None
    width: Optional[int] = None
    channels: Optional[int] = None
    chunks: list[bytes] = field(default_factory=list)
    size: int = 0
    overflowed: bool = False
    invalid_format: bool = False

    def start(self, sample_rate: int, width: int, channels: int) -> None:
        self.sample_rate = sample_rate
        self.width = width
        self.channels = channels
        self.chunks = []
        self.size = 0
        self.overflowed = False
        self.invalid_format = False

    def append(self, chunk: AudioChunk) -> None:
        if self.sample_rate is None:
            self.start(chunk.rate, chunk.width, chunk.channels)
        if (
            chunk.rate != self.sample_rate
            or chunk.width != self.width
            or chunk.channels != self.channels
        ):
            self.invalid_format = True
            return
        if self.overflowed:
            return
        if self.size + len(chunk.audio) > self.max_bytes:
            self.overflowed = True
            self.chunks = []
            self.size = 0
            return
        self.chunks.append(chunk.audio)
        self.size += len(chunk.audio)

    def finish(self) -> Optional[Utterance]:
        if (
            self.sample_rate is None
            or self.width is None
            or self.channels is None
            or not self.chunks
            or self.overflowed
            or self.invalid_format
        ):
            utterance = None
        else:
            utterance = Utterance(
                chunks=tuple(self.chunks),
                sample_rate=self.sample_rate,
                width=self.width,
                channels=self.channels,
            )
        self.sample_rate = None
        self.width = None
        self.channels = None
        self.chunks = []
        self.size = 0
        self.overflowed = False
        self.invalid_format = False
        return utterance


class ConnectionTee:
    def __init__(self, proxy: "TeeProxy"):
        self.proxy = proxy
        self.buffer = UtteranceBuffer(proxy.config.max_utterance_bytes)
        self.device_id = proxy.config.device_id
        self.capture_user = proxy.config.capture_user
        self.reply: asyncio.Future[str] | None = None
        self._nonce = ""
        self._started = False
        self._stopped = False

    def _match(self, user_id: str) -> None:
        if self.reply is not None and not self.reply.done():
            if not user_id:
                self.reply.set_result("")
                return
            # A new challenge each time: no names or stable voice IDs on the wire.
            message = f"sv1:{self._nonce}:{self.device_id}:{user_id}".encode()
            self.reply.set_result(hmac.digest(self.proxy.config.reply_key, message, "sha256").hex())

    async def send_reply(self, writer: asyncio.StreamWriter) -> None:
        """Append one private extension *after* the unchanged ASR transcript."""
        reply = self.reply
        if reply is None:
            return
        proof = ""
        if self._stopped:
            with contextlib.suppress(TimeoutError):
                proof = await asyncio.wait_for(reply, REPLY_WAIT_SECONDS)
        if reply is self.reply:
            self.reply = None
            await async_write_event(Event(type="sv-reply-v1", data={"proof": proof}), writer)

    def observe(self, event: Event) -> None:
        # One operator-configured satellite per listener. Client metadata may
        # neither redirect diagnostics nor enable enrollment recordings.
        if event.type == "transcribe":
            self.buffer = UtteranceBuffer(self.proxy.config.max_utterance_bytes)
            # Only one complete utterance per opted-in connection. Never infer
            # correlation across pipelined requests or a second audio stream.
            nonce = event.data.get("sv_reply_v1")
            if (not self._started and self.proxy.config.reply_key
                    and not self.proxy.config.shadow and not self.capture_user
                    and isinstance(nonce, str) and re.fullmatch(r"[a-f0-9]{32}", nonce)):
                self._nonce = nonce
            else:
                self._nonce = ""
                self.reply = None
            self._started = True
        if AudioStart.is_type(event.type):
            if self.reply is not None or self._stopped:
                self._nonce = ""
                self.reply = None
            if self._nonce:
                self.reply = asyncio.get_running_loop().create_future()
            audio_start = AudioStart.from_event(event)
            self.buffer.start(audio_start.rate, audio_start.width, audio_start.channels)
            return
        if AudioChunk.is_type(event.type):
            self.buffer.append(AudioChunk.from_event(event))
            return
        if AudioStop.is_type(event.type):
            if self._stopped:
                self.reply = None
            self._stopped = True
            utterance = self.buffer.finish()
            if utterance is not None:
                extra = {"on_match": self._match} if self.reply is not None else {}
                self.proxy.dispatch(
                    utterance,
                    device_id=self.device_id,
                    capture_user=self.capture_user,
                    utterance_ts=time.time(),
                    **extra,
                )


class TeeProxy:
    def __init__(self, config: TeeConfig, dispatcher: Optional[Dispatcher] = None):
        self.config = config
        self.dispatcher: Dispatcher = dispatcher or IdentityDispatcher(config)
        self._server: Optional[asyncio.AbstractServer] = None
        self._background: Set[asyncio.Task[None]] = set()
        self._connections: Set[asyncio.Task[Any]] = set()

    @property
    def port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self.config.port
        return int(self._server.sockets[0].getsockname()[1])

    def dispatch(
        self,
        utterance: Utterance,
        *,
        device_id: str,
        capture_user: str,
        utterance_ts: float,
        on_match: Callable[[str], None] | None = None,
    ) -> None:
        mark = self.dispatcher.mark_source(device_id, utterance_ts)
        if mark is None:
            return
        if len(self._background) >= self.config.max_identity_tasks:
            _LOGGER.warning("Dropping speaker diagnostic at capacity")
            return
        extra = {"on_match": on_match} if on_match is not None else {}
        task = asyncio.create_task(
            self.dispatcher.process(
                utterance,
                device_id=device_id,
                capture_user=capture_user,
                utterance_ts=utterance_ts,
                mark=mark,
                **extra,
            ),
            name="speaker identity dispatch",
        )
        self._background.add(task)
        task.add_done_callback(self._background_done)

    def _background_done(self, task: asyncio.Task[None]) -> None:
        self._background.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            _LOGGER.error(
                "Speaker identity dispatch failed",
                exc_info=(type(error), error, error.__traceback__),
            )

    @staticmethod
    async def _half_close(writer: asyncio.StreamWriter) -> None:
        if writer.can_write_eof():
            with contextlib.suppress(ConnectionError, RuntimeError):
                writer.write_eof()
                await writer.drain()

    async def _relay_client_to_stt(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        tee: ConnectionTee,
    ) -> None:
        while True:
            frame = await read_raw_event(
                reader,
                max_header_bytes=self.config.max_header_bytes,
                max_frame_bytes=self.config.max_frame_bytes,
            )
            if frame is None:
                await self._half_close(writer)
                return
            writer.write(frame.wire_bytes)
            await writer.drain()
            try:
                tee.observe(frame.event)
            except (KeyError, ValueError, TypeError):
                tee.buffer.invalid_format = True
                _LOGGER.warning("Skipping malformed diagnostic audio")

    async def _relay_stt_to_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        tee: ConnectionTee | None = None,
    ) -> None:
        while True:
            frame = await read_raw_event(
                reader,
                max_header_bytes=self.config.max_header_bytes,
                max_frame_bytes=self.config.max_frame_bytes,
            )
            if frame is None:
                await self._half_close(writer)
                return
            writer.write(frame.wire_bytes)
            await writer.drain()
            if tee is not None and frame.event.type == "transcript":
                await tee.send_reply(writer)

    async def _handle_client(
        self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter
    ) -> None:
        current = asyncio.current_task()
        if current is not None:
            self._connections.add(current)
        backend_writer: Optional[asyncio.StreamWriter] = None
        relay_tasks: Set[asyncio.Task[None]] = set()
        try:
            backend_reader, backend_writer = await asyncio.open_connection(
                self.config.real_stt_host,
                self.config.real_stt_port,
                limit=self.config.max_header_bytes + 1,
            )
            tee = ConnectionTee(self)
            upstream = asyncio.create_task(
                self._relay_client_to_stt(client_reader, backend_writer, tee),
                name="Wyoming client to STT",
            )
            downstream = asyncio.create_task(
                self._relay_stt_to_client(backend_reader, client_writer, tee),
                name="Wyoming STT to client",
            )
            relay_tasks.update((upstream, downstream))
            done, pending = await asyncio.wait(
                relay_tasks, return_when=asyncio.FIRST_COMPLETED
            )
            error = next(
                (
                    task.exception()
                    for task in done
                    if not task.cancelled() and task.exception() is not None
                ),
                None,
            )
            if error is not None:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                raise error
            if downstream in done:
                # The backend closed (normally after its final response). It can
                # no longer consume client frames, so end the other relay too.
                upstream.cancel()
                await asyncio.gather(upstream, return_exceptions=True)
            else:
                # A client half-close can still be followed by the backend's
                # final transcript, so allow the downstream direction to drain.
                await downstream
        except (ConnectionError, OSError, asyncio.IncompleteReadError) as exc:
            _LOGGER.warning("Wyoming connection ended: %s", type(exc).__name__)
        except WyomingFrameError:
            _LOGGER.warning("Rejected malformed Wyoming frame")
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("Unexpected Wyoming proxy error")
        finally:
            for relay_task in relay_tasks:
                if not relay_task.done():
                    relay_task.cancel()
            if relay_tasks:
                await asyncio.gather(*relay_tasks, return_exceptions=True)
            if backend_writer is not None:
                backend_writer.close()
                with contextlib.suppress(ConnectionError):
                    await backend_writer.wait_closed()
            client_writer.close()
            with contextlib.suppress(ConnectionError):
                await client_writer.wait_closed()
            if current is not None:
                self._connections.discard(current)

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await asyncio.start_server(
            self._handle_client,
            host=self.config.host,
            port=self.config.port,
            limit=self.config.max_header_bytes + 1,
        )
        _LOGGER.info(
            "Wyoming tee listening on %s:%d and forwarding to %s:%d",
            self.config.host,
            self.port,
            self.config.real_stt_host,
            self.config.real_stt_port,
        )

    async def run(self) -> None:
        await self.start()
        assert self._server is not None
        async with self._server:
            await self._server.serve_forever()

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

        for tasks in (self._connections, self._background):
            if tasks:
                _, pending = await asyncio.wait(tuple(tasks), timeout=self.config.shutdown_grace_seconds)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
        await self.dispatcher.close()
