"""Find which directory entry a visitor pressed, from the Access system log.

``room_id`` in the doorbell notification is a per-call session id, so it
cannot tell directory entries apart (confirmed on a real G3 Intercom). The
Access system log, available through the official developer API with the
``view:system_log`` permission, records every call as an
``access.remotecall.request`` event whose ``target`` list contains an entry
of type ``directory`` with the exact ``display_name`` of the pressed entry.

When a ring arrives on the notification WebSocket, :class:`DirectoryResolver`
reads the recent log entries and returns the matching call. The entry's
``published`` time is the press time, but on a real G3 Intercom it is not
always searchable at once: usually within 3 s, sometimes only after about
10 s. The log is therefore read again with growing pauses for about 15 s.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable, Mapping, Protocol, Sequence

from .events import RingEvent

__all__ = [
    "CallEntry",
    "DirectoryResolver",
    "normalize_name",
    "parse_call_entries",
]

_LOGGER = logging.getLogger(__name__)

CALL_EVENT = "access.remotecall.request"

#: pauses between system log reads: reads at about +0, 1, 2, 3, 4.5, 6, 8,
#: 10, 12.5 and 15.5 s after the ring
DEFAULT_WAITS: tuple[float, ...] = (1.0, 1.0, 1.0, 1.5, 1.5, 2.0, 2.0, 2.5, 3.0)


def normalize_name(name: str) -> str:
    """Compare names ignoring case and repeated spaces."""

    return " ".join(str(name).split()).casefold()


def _norm_id(value: Any) -> str:
    return str(value or "").replace(":", "").replace("-", "").strip().lower()


@dataclass(frozen=True)
class CallEntry:
    """One ``access.remotecall.request`` entry of the system log."""

    log_id: str
    published_ms: int
    name: str
    entry_id: str
    device_ids: frozenset[str]


def _obj(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def parse_call_entries(hits: Iterable[Mapping[str, Any]]) -> list[CallEntry]:
    """Extract the call entries that name a directory entry."""

    entries: list[CallEntry] = []
    for hit in hits:
        source = _obj(hit.get("_source")) or hit
        event = _obj(source.get("event"))
        kind = str(event.get("type") or "")
        log_key = str(event.get("log_key") or "")
        if kind != CALL_EVENT and not log_key.startswith(CALL_EVENT):
            continue
        published = event.get("published")
        if isinstance(published, bool) or not isinstance(published, (int, float)):
            continue
        name = ""
        entry_id = ""
        devices: set[str] = set()
        targets = source.get("target")
        for target in targets if isinstance(targets, list) else []:
            target = _obj(target)
            if str(target.get("type") or "").lower() == "directory":
                name = str(target.get("display_name") or "").strip()
                entry_id = str(target.get("id") or "")
            else:
                for key in ("id", "alternate_id"):
                    norm = _norm_id(target.get(key))
                    if norm:
                        devices.add(norm)
        if not name:
            continue
        log_id = str(hit.get("_id") or f"{int(published)}|{entry_id}|{name}")
        entries.append(CallEntry(log_id, int(published), name, entry_id, frozenset(devices)))
    return entries


class LogSource(Protocol):
    async def search_system_logs(
        self, since: int, until: int, *, topic: str = "all", page_size: int = 50
    ) -> list[dict[str, Any]]: ...


def _epoch_seconds(value: int | None) -> float | None:
    if value is None or value <= 0:
        return None
    return value / 1000.0 if value > 10_000_000_000 else float(value)


class DirectoryResolver:
    """Look up the directory entry of a ring in the system log."""

    def __init__(
        self,
        source: LogSource,
        *,
        waits: Sequence[float] = DEFAULT_WAITS,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._source = source
        self._waits = tuple(waits)
        self._clock = clock
        self._sleep = sleep
        self._used: deque[str] = deque(maxlen=500)
        self._used_set: set[str] = set()
        self.permission_error = False

    def _mark_used(self, log_id: str) -> None:
        if len(self._used) == self._used.maxlen:
            self._used_set.discard(self._used[0])
        self._used.append(log_id)
        self._used_set.add(log_id)

    def _pick(self, entries: list[CallEntry], ring: RingEvent, anchor: float) -> CallEntry | None:
        lower = (anchor - 15.0) * 1000
        fresh = [
            e for e in entries if e.log_id not in self._used_set and e.published_ms >= lower
        ]
        if not fresh:
            return None
        device = _norm_id(ring.device_id)
        if device:
            same_device = [e for e in fresh if device in e.device_ids]
            if same_device:
                fresh = same_device
        return min(fresh, key=lambda e: abs(e.published_ms - anchor * 1000))

    async def resolve(self, ring: RingEvent) -> CallEntry | None:
        """Return the call entry of ``ring``, or ``None`` if it is not found."""

        if self.permission_error:
            return None
        started = self._clock()
        anchor = _epoch_seconds(ring.create_time) or started
        if abs(anchor - started) > 300:
            anchor = started  # clocks too far apart: trust our own
        attempts = len(self._waits) + 1
        for attempt in range(attempts):
            now = self._clock()
            try:
                hits = await self._source.search_system_logs(
                    int(min(anchor, now) - 30), int(max(anchor, now) + 30)
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - logged, the ring falls back
                if getattr(exc, "status", 0) in (401, 403):
                    self.permission_error = True
                    _LOGGER.error(
                        "The token cannot read the Access system log (%s). Add the "
                        "'view:system_log' permission to the API token: it is needed to "
                        "know which directory entry was pressed.",
                        exc,
                    )
                    return None
                _LOGGER.warning("Cannot read the Access system log: %s", exc)
            else:
                entry = self._pick(parse_call_entries(hits), ring, anchor)
                if entry is not None:
                    self._mark_used(entry.log_id)
                    _LOGGER.info(
                        "Ring %s: entry '%s' found in the system log after %.1f s "
                        "(%d read(s))",
                        ring.request_id,
                        entry.name,
                        max(0.0, self._clock() - started),
                        attempt + 1,
                    )
                    return entry
            if attempt < len(self._waits):
                await self._sleep(self._waits[attempt])
        _LOGGER.warning(
            "Ring %s: the pressed directory entry was not found in the system log",
            ring.request_id,
        )
        return None
