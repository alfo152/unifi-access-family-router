"""Directory entry lookup in the Access system log."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from typing import Any

from family_router.directory import (
    DirectoryResolver,
    MissedCallFinder,
    normalize_name,
    parse_call_entries,
)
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
                {"type": "door", "id": "door-1", "display_name": "Portone"},
                {"type": "UA-Int-Viewer", "id": "viewer-1", "display_name": "Viewer"},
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
        self.assertEqual((entry.intercom_id, entry.door_name), (INTERCOM, "Portone"))
        self.assertEqual((entry.intercom_name, entry.intercom_type),
                         ("G3 Intercom", "UA-G3-Intercom"))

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
        # a narrow read around the call: a busy log cannot push the entry off the page
        self.assertLessEqual(since, NOW - 5)
        self.assertGreaterEqual(until, NOW + 5)
        self.assertLessEqual(until - since, 16)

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

    async def test_close_calls_keep_their_own_entries(self) -> None:
        """Two calls 1.5 s apart: the second must not take the first one's entry
        while the first is still waiting for the log (seen in the stress test)."""

        log = FakeLog()
        log.hits = [hit("Famiglia A", NOW + 0.2, log_id="a")]
        resolver = DirectoryResolver(log, waits=(0.1,) * 4, clock=lambda: NOW + 1.7,
                                     sleep=no_sleep)
        resolver._waiting["r1"] = (NOW + 0.5, "")  # ring r1 (create_time NOW) still looking
        with self.assertLogs("family_router.directory", level="WARNING"):
            self.assertIsNone(await resolver.resolve(ring("r2", create_time=NOW + 1.7)))
        log.hits.append(hit("Famiglia B", NOW + 1.6, log_id="b"))
        entry = await resolver.resolve(ring("r2", create_time=NOW + 1.7))
        self.assertEqual(entry.name if entry else None, "Famiglia B")

    async def test_two_intercoms_pressed_at_the_same_moment(self) -> None:
        """Found by the 50-family campaign: two entrances pressed together must
        not swap families while one entry is not in the log yet."""

        other = "aa11bb22cc33"
        log = FakeLog()
        log.hits = [hit("Famiglia Gialli", NOW + 0.3, device=INTERCOM, log_id="old-g")]
        resolver = DirectoryResolver(log, waits=(0.1,) * 3, clock=lambda: NOW + 30, sleep=no_sleep)
        resolver.mark_used("old-g")  # this intercom was seen in the log before
        await resolver.resolve(ring("r0", create_time=NOW - 30))  # learns the intercom ids
        log.hits = [hit("Famiglia Verdi", NOW + 0.2, device=other, log_id="v")]
        with self.assertLogs("family_router.directory", level="WARNING"):
            self.assertIsNone(await resolver.resolve(ring("r1", device=INTERCOM)))
        log.hits.append(hit("Famiglia Rossi", NOW + 0.4, device=INTERCOM, log_id="r"))
        entry = await resolver.resolve(ring("r1", device=INTERCOM))
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")

    async def test_entry_seconds_away_is_left_to_the_finder(self) -> None:
        """Found by the campaign: an entry 3 s from the call may be another
        call (a Viewer-only one): never take it; the finder routes it by name."""

        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW - 3)]
        with self.assertLogs("family_router.directory", level="WARNING"):
            self.assertIsNone(await self.resolver(log).resolve(ring()))
        self.assertTrue(all(until - since <= 16 for since, until in log.windows))  # narrow reads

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

    async def test_close_calls_keep_their_own_entry(self) -> None:
        """Two calls 8 s apart: each ring takes the entry pressed at its time."""

        log = FakeLog()
        log.hits = [hit("Viewer only", NOW, log_id="v"), hit("Famiglia Rossi", NOW + 8, log_id="r")]
        entry = await self.resolver(log).resolve(ring(create_time=NOW + 8))
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")
        log.hits = [hit("Viewer only", NOW, log_id="v")]  # own entry not written yet
        with self.assertLogs("family_router.directory", level="WARNING"):
            self.assertIsNone(await self.resolver(log).resolve(ring(create_time=NOW + 8)))

    async def test_wrong_local_clock_still_matches_on_console_time(self) -> None:
        """This computer's clock is 400 s off: create_time and the log agree."""

        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW + 0.3)]
        resolver = DirectoryResolver(log, waits=(0.1,), clock=lambda: NOW + 400, sleep=no_sleep)
        entry = await resolver.resolve(ring())
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")

    async def test_far_clock_falls_back_to_local_time(self) -> None:
        log = FakeLog()
        log.hits = [hit("Famiglia Rossi", NOW)]
        entry = await self.resolver(log).resolve(replace(ring(), create_time=1_694_771_479))
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")
        entry = await self.resolver(log).resolve(ring(create_time=None))
        self.assertEqual(entry.name if entry else None, "Famiglia Rossi")


class MissedCallFinderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.now = NOW
        self.log = FakeLog()
        self.resolver = DirectoryResolver(self.log, waits=(), clock=lambda: self.now, sleep=no_sleep)
        self.finder = MissedCallFinder(self.log, self.resolver, clock=lambda: self.now)

    async def test_first_read_only_takes_note(self) -> None:
        self.log.hits = [hit("Old call", NOW - 30, log_id="old")]
        self.assertEqual(self.finder.offer([hit("Pushed", NOW, log_id="p")]), [])
        self.assertEqual(await self.finder.scan(), [])  # baseline: nothing rings
        self.log.hits.append(hit("Viewer only", NOW + 5, log_id="new"))
        self.now += 10
        found = await self.finder.scan()
        self.assertEqual([e.name for e in found], ["Viewer only"])
        self.assertEqual(found[0].intercom_id, INTERCOM)

    async def test_failed_first_read_does_not_swallow_a_new_call(self) -> None:
        """Found by the logic campaign: the first read fails (console busy at
        start-up), a Viewer-only call happens, the next read must ring it."""

        self.log.hits = [hit("Old call", NOW - 30, log_id="old")]
        self.log.error = TimeoutError("busy")
        self.assertEqual(await self.finder.scan(), [])
        self.log.error = None
        self.log.hits.append(hit("Viewer only", NOW + 4, log_id="new"))
        self.now += 10
        self.assertEqual([e.name for e in await self.finder.scan()], ["Viewer only"])

    async def test_after_a_long_outage_only_recent_calls_ring(self) -> None:
        await self.finder.scan()
        self.log.error = ConnectionError("down")
        self.now += 50
        await self.finder.scan()
        self.log.error = None
        self.now += 50  # 100 s without a read (more than max_gap)
        self.log.hits = [hit("Long ago", NOW + 40, log_id="old"), hit("Just now", NOW + 90, log_id="new")]
        self.assertEqual([e.name for e in await self.finder.scan()], ["Just now"])

    async def test_claimed_calls_are_skipped(self) -> None:
        await self.finder.scan()
        self.log.hits = [hit("Notified", NOW + 1, log_id="n"), hit("Viewer only", NOW + 2, log_id="v")]
        self.resolver.mark_used("n")  # taken by a notified call
        self.now += 5
        self.assertEqual([e.log_id for e in await self.finder.scan()], ["v"])
        self.assertEqual([e.log_id for e in self.finder.offer(self.log.hits)], ["v"])

    async def test_long_gap_takes_note_again(self) -> None:
        await self.finder.scan()
        self.log.error = OSError("console unreachable")
        self.now += 30
        self.assertEqual(await self.finder.scan(), [])
        self.log.error = None
        self.log.hits = [hit("Missed while offline", NOW + 40, log_id="m")]
        self.now += 50  # 80 s since the last good read: too old to ring now
        self.assertEqual(await self.finder.scan(), [])
        self.assertTrue(self.resolver.is_used("m"))

    async def test_no_gap_limit_when_regular_checks_are_off(self) -> None:
        finder = MissedCallFinder(self.log, self.resolver, clock=lambda: self.now,
                                  max_gap=float("inf"))
        await finder.scan()
        self.log.hits = [hit("Viewer only", NOW + 300, log_id="v")]
        self.now += 300  # first read in 5 minutes: still not a fresh start
        self.assertEqual([e.log_id for e in await finder.scan()], ["v"])

    async def test_calls_without_entry_are_counted_once(self) -> None:
        """A call recorded without a directory entry (an Access update could
        drop it) must show up in the routing health, once per call."""

        def unnamed(log_id: str, published_s: float) -> dict[str, Any]:
            data = hit("x", published_s, log_id=log_id)
            data["_source"]["target"] = [t for t in data["_source"]["target"]
                                         if t["type"] != "directory"]
            return data

        self.log.hits = [unnamed("old", NOW - 50)]
        await self.finder.scan()
        self.assertEqual(self.finder.take_unnamed(), 0)  # before start-up: not counted
        self.log.hits += [unnamed("u1", NOW + 3), hit("Rossi", NOW + 4, log_id="named")]
        self.now += 10
        self.assertEqual([e.log_id for e in await self.finder.scan()], ["named"])
        self.assertEqual(self.finder.take_unnamed(), 1)
        self.assertEqual(self.finder.take_unnamed(), 0)
        self.now += 10
        await self.finder.scan()  # same entries again
        self.assertEqual(self.finder.take_unnamed(), 0)
        self.finder.offer([unnamed("u1", NOW + 3), unnamed("u2", NOW + 19)])
        self.assertEqual(self.finder.take_unnamed(), 1)

    async def test_missing_permission(self) -> None:
        self.log.error = ApiError(403)
        with self.assertLogs("family_router.directory", level="ERROR") as logs:
            self.assertEqual(await self.finder.scan(), [])
        self.assertIn("view:system_log", logs.output[0])
        self.assertTrue(self.resolver.permission_error)
        self.assertEqual(await self.finder.scan(), [])
        self.assertEqual(self.log.calls, 1)


if __name__ == "__main__":
    unittest.main()
