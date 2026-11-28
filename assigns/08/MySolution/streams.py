"""Process-local, inactivity-expiring lazy queen streams."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from .solver import QueenSolver, QueenStream

STREAM_TTL_SECONDS = 900
MIN_BOARD_SIZE = 4
MAX_BOARD_SIZE = 10
MIN_EVENT_LIMIT = 1
MAX_EVENT_LIMIT = 32


class StreamNotFound(Exception):
    """The stream ID is unknown, closed, or has expired."""


class StreamManager:
    """Own and advance process-local streams under one request-level lock."""

    def __init__(
        self,
        solver: QueenSolver | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._solver = solver if solver is not None else QueenSolver()
        self._clock = clock
        self._lock = threading.RLock()
        self._active: dict[str, tuple[QueenStream, float]] = {}
        self._completed: dict[str, float] = {}

    @property
    def active_count(self) -> int:
        with self._lock:
            self._expire()
            return len(self._active)

    def open(self, size: int) -> dict[str, Any]:
        if isinstance(size, bool) or not isinstance(size, int):
            raise ValueError("Board size must be an integer")
        if not MIN_BOARD_SIZE <= size <= MAX_BOARD_SIZE:
            raise ValueError("Board size must be between 4 and 10")
        with self._lock:
            self._expire()
            stream = self._solver.open(size)
            stream_id = str(uuid.uuid4())
            now = self._clock()
            self._active[stream_id] = (stream, now)
            return {"stream_id": stream_id, "size": size}

    def next(self, stream_id: str, limit: int) -> dict[str, Any]:
        if not isinstance(stream_id, str) or not stream_id:
            raise ValueError("Stream ID must be a nonempty string")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("Event limit must be an integer")
        if not MIN_EVENT_LIMIT <= limit <= MAX_EVENT_LIMIT:
            raise ValueError("Event limit must be between 1 and 32")

        with self._lock:
            now = self._clock()
            self._expire(now)
            if stream_id in self._completed:
                self._completed[stream_id] = now
                return {"events": [], "done": True}
            current = self._active.get(stream_id)
            if current is None:
                raise StreamNotFound(stream_id)

            stream, _last_access = current
            events: list[dict[str, Any]] = []
            done = False
            for _ in range(limit):
                event = stream.next_event()
                if event is None:
                    raise RuntimeError("Queen stream ended without a done event")
                events.append(event)
                if event["event"] == "done":
                    done = True
                    self._active.pop(stream_id)
                    self._completed[stream_id] = now
                    break

            if not done:
                self._active[stream_id] = (stream, now)
            return {"events": events, "done": done}

    def close(self, stream_id: str) -> dict[str, bool]:
        if not isinstance(stream_id, str) or not stream_id:
            raise ValueError("Stream ID must be a nonempty string")
        with self._lock:
            self._expire()
            if stream_id not in self._active and stream_id not in self._completed:
                raise StreamNotFound(stream_id)
            self._active.pop(stream_id, None)
            self._completed.pop(stream_id, None)
            return {"closed": True}

    def _expire(self, now: float | None = None) -> None:
        current_time = self._clock() if now is None else now
        stale_active = [
            stream_id
            for stream_id, (_stream, last_access) in self._active.items()
            if current_time - last_access >= STREAM_TTL_SECONDS
        ]
        stale_completed = [
            stream_id
            for stream_id, last_access in self._completed.items()
            if current_time - last_access >= STREAM_TTL_SECONDS
        ]
        for stream_id in stale_active:
            self._active.pop(stream_id, None)
        for stream_id in stale_completed:
            self._completed.pop(stream_id, None)
