import itertools
import json
import threading
import time
from collections import deque
from collections.abc import Callable
from types import TracebackType
from typing import Any, Literal, Self

from mcp.client._transport import ReadStream, Transport, TransportStreams, WriteStream
from mcp.shared.message import SessionMessage

Direction = Literal["client_to_server", "server_to_client"]
MAX_RECORDED_PAYLOAD_CHARS = 200_000


class WireLog:
    """A bounded, thread-safe record of the JSON-RPC messages that crossed the transport."""

    def __init__(self, max_entries: int = 1_000) -> None:
        self._entries: deque[dict[str, Any]] = deque(maxlen=max_entries)
        self._sequence = itertools.count(1)
        self._lock = threading.Lock()

    def record(self, direction: Direction, message: SessionMessage) -> None:
        raw = message.message.model_dump_json(by_alias=True, exclude_unset=True)
        payload: Any = json.loads(raw)
        truncated = len(raw) > MAX_RECORDED_PAYLOAD_CHARS
        if truncated:
            payload = {"preview": raw[:MAX_RECORDED_PAYLOAD_CHARS]}
        entry = {
            "direction": direction,
            "timestamp": time.time(),
            "size_bytes": len(raw.encode()),
            "truncated": truncated,
            "payload": payload,
        }
        with self._lock:
            entry["sequence"] = next(self._sequence)
            self._entries.append(entry)

    def since(self, sequence: int) -> list[dict[str, Any]]:
        with self._lock:
            return [entry for entry in self._entries if entry["sequence"] > sequence]

    def latest_sequence(self) -> int:
        with self._lock:
            return self._entries[-1]["sequence"] if self._entries else 0

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


class RecordingReadStream:
    def __init__(
        self,
        inner: ReadStream[SessionMessage | Exception],
        record: Callable[[SessionMessage], None],
    ) -> None:
        self._inner = inner
        self._record = record

    async def receive(self) -> SessionMessage | Exception:
        item = await self._inner.receive()
        if isinstance(item, SessionMessage):
            self._record(item)
        return item

    async def aclose(self) -> None:
        await self._inner.aclose()

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> SessionMessage | Exception:
        item = await self._inner.__anext__()
        if isinstance(item, SessionMessage):
            self._record(item)
        return item

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool | None:
        await self.aclose()
        return None


class RecordingWriteStream:
    def __init__(
        self, inner: WriteStream[SessionMessage], record: Callable[[SessionMessage], None]
    ) -> None:
        self._inner = inner
        self._record = record

    async def send(self, item: SessionMessage, /) -> None:
        self._record(item)
        await self._inner.send(item)

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool | None:
        await self.aclose()
        return None


class RecordingTransport:
    """Wrap a real transport so every message it carries is copied into a WireLog."""

    def __init__(self, inner: Transport, log: WireLog) -> None:
        self._inner = inner
        self._log = log

    async def __aenter__(self) -> TransportStreams:
        read_stream, write_stream = await self._inner.__aenter__()
        return (
            RecordingReadStream(read_stream, lambda m: self._log.record("server_to_client", m)),
            RecordingWriteStream(write_stream, lambda m: self._log.record("client_to_server", m)),
        )

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool | None:
        return await self._inner.__aexit__(exc_type, exc_val, exc_tb)
