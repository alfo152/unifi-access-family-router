"""Directory entry lookup in the Access system log."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from typing import Any

from family_router.directory import DirectoryResolver, normalize_name, parse_call_entries
from family_router.events import RingEvent

NOW = 1_764_410_000.0
INTERCOM = "e4388386be1d"


def hit(name: str, published_s: float, device: str = INTERCOM, log_id: str = "",
        kind: str = "access.remotecall.request") -> dict[str, Any]:
    """A system log entry shaped like the official API's (``hits[]``)."""

    return {
        "@timestamp": "2026-11-29T10:34:29Z",
        "_id": log_id or f"{name}-{published_s}",
        "tag": "access",
        "_source": {
            "actor": {"id": "", "type": "visitor", "display_name": "Visitor"},
            "authentication": None,
            "event": {"type": kind, "log_key": kind, "published": int(published_s * 1000)},
            "target": [
                {"type": "UA-G3-Intercom", "id": device, "display_name": "G3 Intercom"},
                {"type": "directory", "id": f"id-{name}", "display_name": name},
            ],
        },
    }


class FakeLog:
    def __init__(self) -> None:
        self.hits: list[dict[str, Any]] = []
        self.calls = 0
        self.error: Exception | None = None
        self.appear_after: int = 0  # entries become visible after N reads
        self.windows: list[tuple[int, int]] = []

    async def search_system_logs(self, since: int, until: int, *, topic: str = "all",
                                 page_size: int = 50) -> list[dict[str, Any]]:
        self.calls += 1
        self.windows.append((since, until))
        if self.error is not None:
            raise self.error
        if self.calls <= self.appear_after:
            return []
        return list(self.hits)


class ApiError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


def ring(request_id: str = "r1", device: str = INTERCOM, create_time: float | None = NOW) -> RingEvent:
    return RingEvent(
        request_id=request_id,
        room_id=f"WR-{device}-random{request_id}",
        device_id=device,
        create_time=None if create_time is None else int(create_time),
    )


async def no_sleep(_: float) -> None:
    await asyncio.sleep(0)


class ParseTests(unittest.TestCase):
    def test_parse_call_entries(self) -> None:
        entries = parse_call_entries([
            hit("Famiglia Rossi", NOW),
            hit("ignored", NOW, kind="access.door.unlock"),
            {"_id": "x", "_source": {"event": {"type": "access.remotecall.request"}}},
        ])
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual((entry.name, entry.entry_id), ("Famiglia Rossi", "id-Famiglia Rossi"))
        self.assertEqual(entry.published_ms, int(NOW * 1000))
        self.assertIn(INTERCOM, entry.device_ids)

    def test_normalize_name(self) -> None:
        self.assertEqual(normalize_name("  Famiglia   ROSSI "), normalize_name("famiglia rossi"))


class ResolverTests(unittest.IsolatedAsyncioTestCase):
    def resolver(self, log: FakeLog) -> DirectoryResolver:
        return DirectoryResolver(log, waits=(0.1,) * 4, clock=lambda: NOW, sleep=no_sleep)

    async def test_finds_the_pressed_entry(self) -> None:
        log = FakeLog()
        log.hits = [hit("Famiglia Bianchi", NOW - 60), hit("Famiglia Rossi", NOW + 0.3)]
        entry = await self.resolver(log).resolve(ring())
        assert entry is not None
        self.assertEqual(entry.name, "Famiglia Rossi")
        since, until = log.windows[0]
        self.assertLessEqual(since, NOW - 15)
        self.assertGreaterEqual(until, NOW)

    async def test_retries_until_the_entry_is_written(self) -> None:
        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW + 1)]
        log.appear_after = 3
        entry = await self.resolver(log).resolve(ring())
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")
        self.assertEqual(log.calls, 4)

    async def test_default_schedule_covers_late_entries(self) -> None:
        """On a real G3 an entry was searchable only ~10 s after the press."""

        from family_router.directory import DEFAULT_WAITS

        self.assertGreaterEqual(sum(DEFAULT_WAITS), 15.0)
        waited: list[float] = []

        async def record(seconds: float) -> None:
            waited.append(seconds)

        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW)]
        log.appear_after = 7  # visible from the 8th read, ~10 s after the ring
        resolver = DirectoryResolver(log, clock=lambda: NOW, sleep=record)
        entry = await resolver.resolve(ring())
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")
        self.assertAlmostEqual(sum(waited), 10.0)

    async def test_gives_up_after_the_attempts(self) -> None:
        log = FakeLog()
        with self.assertLogs("family_router.directory", level="WARNING") as logs:
            self.assertIsNone(await self.resolver(log).resolve(ring()))
        self.assertEqual(log.calls, 5)
        self.assertIn("not found", logs.output[-1])

    async def test_same_entry_is_not_used_twice(self) -> None:
        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW, log_id="one")]
        resolver = self.resolver(log)
        self.assertIsNotNone(await resolver.resolve(ring("r1")))
        with self.assertLogs("family_router.directory", level="WARNING"):
            self.assertIsNone(await resolver.resolve(ring("r2")))

    async def test_prefers_the_ringing_intercom(self) -> None:
        log = FakeLog()
        log.hits = [hit("Cancello", NOW, device="aabbccddeeff"), hit("Portone", NOW + 0.5)]
        entry = await self.resolver(log).resolve(ring())
        self.assertEqual(entry.name if entry else None, "Portone")
        # device ids may come with colons from other endpoints
        log.hits = [hit("Studio", NOW, device="E4:38:83:86:BE:1D", log_id="s")]
        entry = await self.resolver(log).resolve(ring("r9"))
        self.assertEqual(entry.name if entry else None, "Studio")

    async def test_old_entries_are_ignored(self) -> None:
        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW - 120)]
        with self.assertLogs("family_router.directory", level="WARNING"):
            self.assertIsNone(await self.resolver(log).resolve(ring()))

    async def test_missing_permission_stops_at_once(self) -> None:
        log = FakeLog()
        log.error = ApiError(403)
        resolver = self.resolver(log)
        with self.assertLogs("family_router.directory", level="ERROR") as logs:
            self.assertIsNone(await resolver.resolve(ring()))
        self.assertIn("view:system_log", logs.output[0])
        self.assertEqual(log.calls, 1)
        self.assertTrue(resolver.permission_error)
        self.assertIsNone(await resolver.resolve(ring("r2")))
        self.assertEqual(log.calls, 1)

    async def test_network_errors_are_retried(self) -> None:
        log = FakeLog()
        log.error = OSError("unreachable")
        with self.assertLogs("family_router.directory", level="WARNING"):
            self.assertIsNone(await self.resolver(log).resolve(ring()))
        self.assertEqual(log.calls, 5)

    async def test_far_clock_falls_back_to_local_time(self) -> None:
        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW)]
        entry = await self.resolver(log).resolve(replace(ring(), create_time=1_694_771_479))
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")
        entry = await self.resolver(log).resolve(ring(create_time=None))
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")


if __name__ == "__main__":
    unittest.main()
