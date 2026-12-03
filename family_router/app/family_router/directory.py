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
    "MissedCallFinder",
    "normalize_name",
    "parse_call_entries",
]

_LOGGER = logging.getLogger(__name__)

CALL_EVENT = "access.remotecall.request"

#: pauses between system log reads: reads at about +0, 1, 2, 3, 4.5, 6, 8,
#: 10, 12.5 and 15.5 s after the ring
DEFAULT_WAITS: tuple[float, ...] = (1.0, 1.0, 1.0, 1.5, 1.5, 2.0, 2.0, 2.5, 3.0)

#: The notification's ``create_time`` is the whole second (console clock) in
#: which the call started; the log entry's ``published`` time is the press, on
#: the same clock, a fraction of a second earlier. A call's own entry is then
#: published in about [create_time - 1, create_time + 1).
PRESS_BEFORE = 1.0
PRESS_AFTER = 1.2


def normalize_name(name: str) -> str:
    """Compare names ignoring case and repeated spaces."""

    return " ".join(str(name).split()).casefold()


def _same_shape(a: str, b: str) -> bool:
    """Two normalised ids of the same kind (e.g. both 12-hex-digit MACs)."""

    hexdigits = set("0123456789abcdef")
    return len(a) == len(b) and set(a) <= hexdigits and set(b) <= hexdigits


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
    #: the intercom that placed the call and its door, when the log names them
    intercom_id: str = ""
    door_name: str = ""
    #: the intercom's display name and model (e.g. "UA-G3-Intercom")
    intercom_name: str = ""
    intercom_type: str = ""


def _obj(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def parse_call_entries(
    hits: Iterable[Mapping[str, Any]], unnamed: list[tuple[str, int]] | None = None
) -> list[CallEntry]:
    """Extract the call entries that name a directory entry.

    Calls recorded without a directory entry are skipped; when ``unnamed`` is
    given, their ``(log id, published ms)`` are appended to it.
    """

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
        intercom = ""
        intercom_name = ""
        intercom_type = ""
        door = ""
        devices: set[str] = set()
        targets = source.get("target")
        for target in targets if isinstance(targets, list) else []:
            target = _obj(target)
            kind_of = str(target.get("type") or "").lower()
            if kind_of == "directory":
                name = str(target.get("display_name") or "").strip()
                entry_id = str(target.get("id") or "")
            else:
                if kind_of == "door" and not door:
                    door = str(target.get("display_name") or "").strip()
                elif "intercom" in kind_of and not intercom:
                    intercom = str(target.get("id") or "").strip()
                    intercom_name = str(target.get("display_name") or "").strip()
                    intercom_type = str(target.get("type") or "").strip()
                for key in ("id", "alternate_id"):
                    norm = _norm_id(target.get(key))
                    if norm:
                        devices.add(norm)
        if not name:
            if unnamed is not None:
                unnamed.append((str(hit.get("_id") or f"{int(published)}|unnamed"), int(published)))
            continue
        log_id = str(hit.get("_id") or f"{int(published)}|{entry_id}|{name}")
        entries.append(
            CallEntry(
                log_id,
                int(published),
                name,
                entry_id,
                frozenset(devices),
                intercom,
                door,
                intercom_name,
                intercom_type,
            )
        )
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
        self._waiting: dict[str, tuple[float, str]] = {}
        self._intercoms_seen: set[str] = set()
        self._same_ids = False
        self.permission_error = False

    def mark_used(self, log_id: str) -> None:
        """Remember that this log entry belongs to a call already handled."""

        if log_id in self._used_set:
            return
        if len(self._used) == self._used.maxlen:
            self._used_set.discard(self._used[0])
        self._used.append(log_id)
        self._used_set.add(log_id)

    def is_used(self, log_id: str) -> bool:
        return log_id in self._used_set

    def _pick(
        self, entries: list[CallEntry], ring: RingEvent, lower: float, upper: float, target: float
    ) -> CallEntry | None:
        lo, hi = lower * 1000, upper * 1000
        for e in entries:
            self._intercoms_seen.update(e.device_ids)
        fresh = [
            e
            for e in entries
            if e.log_id not in self._used_set and lo <= e.published_ms <= hi
        ]
        device = _norm_id(ring.device_id)
        if device and (
            device in self._intercoms_seen
            or any(_same_shape(device, x) for e in entries for x in e.device_ids)
        ):
            self._same_ids = True  # notifications and log name intercoms alike
        strict = bool(device) and self._same_ids
        if strict:
            # An entry from another intercom is another call (two entrances
            # pressed at the same moment): never take it.
            fresh = [e for e in fresh if device in e.device_ids or not e.device_ids]
        # An entry that fits another ring (of the same intercom, once the ids
        # are known to match), still looking for its own entry, belongs to
        # that ring: leave it.
        others = [
            t
            for rid, (t, dev) in self._waiting.items()
            if rid != ring.request_id and (not strict or not dev or dev == device)
        ]
        if others:
            fresh = [
                e
                for e in fresh
                if all(
                    abs(e.published_ms - target * 1000) <= abs(e.published_ms - t * 1000)
                    for t in others
                )
            ]
        if not fresh:
            return None
        if device:
            same_device = [e for e in fresh if device in e.device_ids]
            if same_device:
                fresh = same_device
        return min(fresh, key=lambda e: abs(e.published_ms - target * 1000))

    async def resolve(self, ring: RingEvent) -> CallEntry | None:
        """Return the call entry of ``ring``, or ``None`` if it is not found."""

        if self.permission_error:
            return None
        self._waiting[ring.request_id] = (0.0, _norm_id(ring.device_id))
        try:
            return await self._resolve(ring)
        finally:
            self._waiting.pop(ring.request_id, None)

    async def _resolve(self, ring: RingEvent) -> CallEntry | None:
        started = self._clock()
        anchor = _epoch_seconds(ring.create_time)
        if anchor is not None and anchor < 1_500_000_000:
            anchor = None  # not a real date
        if anchor is None:
            # no usable create_time: wide window around now
            tight = wide = (started - 20.0, started + 20.0, started)
        else:
            # create_time and the log share the console's clock: this works
            # even when this computer's clock is wrong
            tight = (anchor - PRESS_BEFORE, anchor + PRESS_AFTER, anchor + 0.5)
            wide = (anchor - 5.0, anchor + 5.0, anchor)
        # Clocks far apart: either this computer's clock or create_time is
        # wrong. Look on the console clock first, then around local time.
        local = (started - 20.0, started + 20.0, started)
        far = anchor is not None and abs(anchor - started) > 300
        call_time = started if wide == tight else anchor
        assert call_time is not None
        self._waiting[ring.request_id] = (tight[2], _norm_id(ring.device_id))
        attempts = len(self._waits) + 1
        for attempt in range(attempts):
            now = self._clock()
            try:
                # A narrow read: on a busy log (badges, doors, other intercoms)
                # a wide one could fill the page before the call's entry.
                lo, hi = (wide[0] - 2, wide[1] + 2) if wide != tight else (
                    min(tight[0], now) - 30, max(tight[1], now) + 30)
                hits = await self._source.search_system_logs(int(lo), int(hi) + 1)
                if far:
                    hits = list(hits) + list(await self._source.search_system_logs(
                        int(min(local[0], now) - 30), int(max(local[1], now) + 30)))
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
                entries = parse_call_entries(hits)
                entry = self._pick(entries, ring, *tight)
                if entry is None and far:
                    entry = self._pick(entries, ring, *local)
                if entry is not None:
                    self.mark_used(entry.log_id)
                    # Every family's router looks up every call: the entry name
                    # (maybe a neighbour's) only goes to the debug log.
                    _LOGGER.info(
                        "Ring %s: its directory entry was found in the system log after "
                        "%.1f s (%d read(s); pressed at %+.1f s from the call time)",
                        ring.request_id,
                        max(0.0, self._clock() - started),
                        attempt + 1,
                        entry.published_ms / 1000.0 - call_time,
                    )
                    _LOGGER.debug("Ring %s: entry '%s'", ring.request_id, entry.name)
                    return entry
            if attempt < len(self._waits):
                await self._sleep(self._waits[attempt])
        _LOGGER.warning(
            "Ring %s: the pressed directory entry was not found in the system log",
            ring.request_id,
        )
        return None


class MissedCallFinder:
    """Find calls that came without a notification, in the system log.

    A call to an entry that rings only Intercom Viewers is recorded in the
    system log but sends no ``access.remote_view``. :meth:`scan` reads the
    recent log and returns the calls that no notification has claimed: the
    log entries of notified calls are marked by the :class:`DirectoryResolver`
    sharing the same memory, so a call is never routed twice.

    The first successful read only takes note of the calls already in the
    log, so nothing old rings at start-up; the same happens after the log
    could not be read for ``max_gap`` seconds.
    """

    def __init__(
        self,
        source: LogSource,
        resolver: DirectoryResolver,
        *,
        clock: Callable[[], float] = time.time,
        window: float = 120.0,
        max_gap: float = 60.0,
    ) -> None:
        self._source = source
        self._resolver = resolver
        self._clock = clock
        self._window = window
        self._max_gap = max_gap
        self._last_read: float | None = None
        self._first_try: float | None = None
        self._unnamed_seen: deque[str] = deque(maxlen=500)
        self._unnamed_set: set[str] = set()
        self._unnamed_new = 0

    def take_unnamed(self) -> int:
        """New calls recorded without a directory entry since the last call."""

        count, self._unnamed_new = self._unnamed_new, 0
        return count

    def _note_unnamed(self, unnamed: list[tuple[str, int]], cutoff_ms: float | None) -> None:
        for log_id, published_ms in unnamed:
            if log_id in self._unnamed_set:
                continue
            if len(self._unnamed_seen) == self._unnamed_seen.maxlen:
                self._unnamed_set.discard(self._unnamed_seen[0])
            self._unnamed_seen.append(log_id)
            self._unnamed_set.add(log_id)
            if cutoff_ms is None or published_ms >= cutoff_ms:
                self._unnamed_new += 1

    def offer(self, hits: Iterable[Mapping[str, Any]]) -> list[CallEntry]:
        """Unclaimed calls among log entries pushed on the WebSocket."""

        if self._last_read is None:
            return []
        unnamed: list[tuple[str, int]] = []
        entries = parse_call_entries(hits, unnamed)
        self._note_unnamed(unnamed, None)
        return [e for e in entries if not self._resolver.is_used(e.log_id)]

    async def scan(self) -> list[CallEntry]:
        """Read the recent log; return unclaimed calls, oldest first."""

        if self._resolver.permission_error:
            return []
        now = self._clock()
        if self._first_try is None:
            self._first_try = now
        try:
            hits = await self._source.search_system_logs(
                int(now - self._window), int(now + 60), page_size=100
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the next read tries again
            if getattr(exc, "status", 0) in (401, 403):
                self._resolver.permission_error = True
                _LOGGER.error(
                    "The token cannot read the Access system log (%s): add the "
                    "'view:system_log' permission.",
                    exc,
                )
            else:
                _LOGGER.debug("Cannot read the Access system log: %s", exc)
            return []
        if len(hits) >= 100:
            # busy log: the page is full, make sure the newest calls are in
            try:
                hits = list(hits) + list(await self._source.search_system_logs(
                    int(now - 40), int(now + 60), page_size=100))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep what the first read gave
                pass
        unnamed: list[tuple[str, int]] = []
        entries = parse_call_entries(hits, unnamed)
        baseline = self._last_read is None or now - self._last_read > self._max_gap
        cutoff: float | None = None
        if baseline:
            # Calls from before the router was reading (start-up, or a long
            # outage) are old: note them. A call made since the first attempt
            # (start-up) or in the last 30 s still rings, so a failed first
            # read does not swallow it.
            since = self._first_try if self._last_read is None else self._last_read
            cutoff = max(since, now - 30.0) * 1000
            for entry in entries:
                if entry.published_ms < cutoff:
                    self._resolver.mark_used(entry.log_id)
        self._note_unnamed(unnamed, cutoff)
        self._last_read = now
        fresh = [e for e in entries if not self._resolver.is_used(e.log_id)]
        return sorted(fresh, key=lambda e: e.published_ms)
