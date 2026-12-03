"""Service orchestration tests with in-memory doubles (fast, deterministic)."""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any, AsyncIterator, Callable

from family_router.mqtt import Message, MqttError, Will
from family_router.service import STALE_RING_SECONDS, Service

from .support import MAC, ROOM_A, ROOM_B, end_message, make_config, ring_message

DISCOVERY_FILTER = "homeassistant/+/access_family_router_family_a/+/config"
DOORS = ["Portone=door-portone", {"name": "Cancello carrabile", "door_id": "door-cancello"}]
BASE = "access_family_router/family_a"


class FakeClock:
    def __init__(self) -> None:
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


class FakeAccess:
    def __init__(self) -> None:
        self.on_message: Callable[[str | bytes], Any] | None = None
        self.unlocks: list[tuple[str, str, str]] = []
        self.unlock_error: Exception | None = None
        self.ready = asyncio.Event()

    async def listen(self, on_message, on_state=None) -> None:  # type: ignore[no-untyped-def]
        self.on_message = on_message
        if on_state:
            on_state(True)
        self.ready.set()
        await asyncio.Event().wait()

    async def emit(self, raw: str) -> None:
        await self.ready.wait()
        assert self.on_message is not None
        await self.on_message(raw)

    async def unlock(self, door_id: str, actor_id: str, actor_name: str) -> None:
        self.unlocks.append((door_id, actor_id, actor_name))
        if self.unlock_error:
            raise self.unlock_error


class FakeMqtt:
    instances: list["FakeMqtt"] = []
    fail_connects = 0

    def __init__(self, will: Will) -> None:
        self.will = will
        self.published: list[tuple[str, str, int, bool]] = []
        self.subscriptions: list[str] = []
        self.incoming: asyncio.Queue[Message | None] = asyncio.Queue()
        self.closed = asyncio.Event()
        self.disconnected = False
        self.fail_publish = False
        FakeMqtt.instances.append(self)

    async def connect(self) -> None:
        if FakeMqtt.fail_connects > 0:
            FakeMqtt.fail_connects -= 1
            raise ConnectionRefusedError("broker down")

    async def disconnect(self) -> None:
        self.disconnected = True
        self.closed.set()

    async def publish(self, topic: str, payload: str | bytes, qos: int = 0, retain: bool = False) -> None:
        if self.closed.is_set() or self.fail_publish:
            raise MqttError("connection lost")
        text = payload.decode() if isinstance(payload, bytes) else payload
        self.published.append((topic, text, qos, retain))

    async def subscribe(self, topic_filter: str, qos: int = 1) -> int:
        self.subscriptions.append(topic_filter)
        return 1

    async def messages(self) -> AsyncIterator[Message]:
        while True:
            item = await self.incoming.get()
            if item is None:
                raise MqttError("connection lost")
            yield item

    async def wait_closed(self) -> None:
        await self.closed.wait()
        raise MqttError("connection lost")

    def drop(self) -> None:
        self.closed.set()
        self.incoming.put_nowait(None)

    def topics(self) -> list[str]:
        return [p[0] for p in self.published]


async def until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        FakeMqtt.instances = []
        FakeMqtt.fail_connects = 0
        self.clock = FakeClock()
        self.access = FakeAccess()

    async def start(self, **sections: Any) -> Service:
        cfg = make_config(**sections)
        service = Service(
            cfg,
            access=self.access,
            mqtt_factory=FakeMqtt,
            clock=self.clock,
            expiry_interval=0.02,
            mqtt_initial_backoff=0.01,
            mqtt_max_backoff=0.05,
        )
        self.task = asyncio.create_task(service.run())
        await asyncio.wait_for(service.mqtt_connected.wait(), 3)
        await self.access.ready.wait()
        return service

    async def asyncTearDown(self) -> None:
        if hasattr(self, "task"):
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def test_startup_messages(self) -> None:
        await self.start(unlock={"enabled": True, "door_id": "door-1"})
        mqtt = FakeMqtt.instances[0]
        self.assertEqual(mqtt.will, Will("access_family_router/family_a/status", b"offline", 1, True))
        self.assertEqual(mqtt.published[0], ("access_family_router/family_a/status", "online", 1, True))
        discovery = [t for t in mqtt.topics() if t.startswith("homeassistant/")]
        # doorbell, call result, call active, learn (removed), routing
        # (removed: no directory names), button, lock
        self.assertEqual(len(discovery), 7)
        self.assertIn(("access_family_router/family_a/call", "OFF", 1, True), mqtt.published)
        self.assertIn(("access_family_router/family_a/unlock/state", "LOCKED", 1, True), mqtt.published)
        self.assertEqual(
            mqtt.subscriptions,
            ["access_family_router/family_a/unlock/set", DISCOVERY_FILTER],
        )

    async def test_no_subscription_without_unlock(self) -> None:
        await self.start()
        self.assertEqual(FakeMqtt.instances[0].subscriptions, [DISCOVERY_FILTER])

    async def test_no_cleanup_subscription_without_discovery(self) -> None:
        await self.start(mqtt={"discovery": False})
        self.assertEqual(FakeMqtt.instances[0].subscriptions, [])

    async def test_ring_routing(self) -> None:
        await self.start()
        mqtt = FakeMqtt.instances[0]
        before = len(mqtt.published)
        await self.access.emit("Hello")
        await self.access.emit(ring_message(ROOM_B, "other-family"))
        await asyncio.sleep(0.05)
        self.assertEqual(len(mqtt.published), before, "a call for another family must not publish")
        await self.access.emit(ring_message(ROOM_A, "mine"))
        await until(lambda: f"unifi/protect/{MAC}/doorbell/set" in mqtt.topics())
        await until(lambda: ("access_family_router/family_a/call", "ON", 1, True) in mqtt.published)
        await self.access.emit(end_message("mine", 107))
        await until(lambda: mqtt.published[-1] == ("access_family_router/family_a/call", "OFF", 1, True))
        result = [p for p in mqtt.published if p[0].endswith("/call_result")][-1]
        self.assertEqual(json.loads(result[1])["event_type"], "unlocked")

    async def test_unlock_command(self) -> None:
        service = await self.start(unlock={"enabled": True, "door_id": "door-1", "actor_name": "Casa A"})
        mqtt = FakeMqtt.instances[0]
        topic = "access_family_router/family_a/unlock/set"

        mqtt.incoming.put_nowait(Message(topic, b"PRESS", 1, True))   # retained -> ignored
        mqtt.incoming.put_nowait(Message(topic, b"open", 1, False))   # wrong payload
        mqtt.incoming.put_nowait(Message("other/topic", b"PRESS", 1, False))
        mqtt.incoming.put_nowait(Message(topic, b"press", 1, False))  # accepted (case-insensitive)
        await until(lambda: len(self.access.unlocks) == 1)
        self.assertEqual(self.access.unlocks[0], ("door-1", "family-router-family_a", "Casa A"))
        self.assertIn((topic, "", 1, True), mqtt.published, "retained command must be cleared")
        mqtt.incoming.put_nowait(Message(topic, b"", 1, False))  # the clear echo is ignored
        await until(lambda: any(p[0].endswith("/unlock/result") for p in mqtt.published))
        result = json.loads([p for p in mqtt.published if p[0].endswith("/unlock/result")][-1][1])
        self.assertTrue(result["ok"])

        # cooldown: a second press within 3 s is ignored
        mqtt.incoming.put_nowait(Message(topic, b"PRESS", 1, False))
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.access.unlocks), 1)

        # after the cooldown a failure is reported, not raised
        self.clock.now += 5
        self.access.unlock_error = RuntimeError("HTTP 403 forbidden")
        mqtt.incoming.put_nowait(Message(topic, b"UNLOCK", 1, False))
        await until(lambda: len(self.access.unlocks) == 2)
        await until(lambda: sum(p[0].endswith("/unlock/result") for p in mqtt.published) == 2)
        result = json.loads([p for p in mqtt.published if p[0].endswith("/unlock/result")][-1][1])
        self.assertFalse(result["ok"])
        self.assertIn("403", result["error"])
        self.assertTrue(service.mqtt_connected.is_set())

    def results(self, mqtt: "FakeMqtt", key: str) -> list[dict[str, Any]]:
        return [json.loads(p[1]) for p in mqtt.published if p[0] == f"{BASE}/unlock/{key}/result"]

    def states(self, mqtt: "FakeMqtt", key: str) -> list[str]:
        return [p[1] for p in mqtt.published if p[0] == f"{BASE}/unlock/{key}/state"]

    async def test_multiple_doors(self) -> None:
        await self.start(unlock={"enabled": True, "doors": DOORS, "relock_seconds": 1})
        mqtt = FakeMqtt.instances[0]
        portone = f"{BASE}/unlock/portone/set"
        cancello = f"{BASE}/unlock/cancello_carrabile/set"
        self.assertEqual(mqtt.subscriptions, [portone, cancello, DISCOVERY_FILTER])
        self.assertEqual(self.states(mqtt, "portone"), ["LOCKED"])
        self.assertEqual(self.states(mqtt, "cancello_carrabile"), ["LOCKED"])
        # the single-door topic of 'unlock.door_id' is not listened to
        mqtt.incoming.put_nowait(Message(f"{BASE}/unlock/set", b"PRESS", 1, False))

        # each door opens its own door_id, the two cooldowns are independent
        mqtt.incoming.put_nowait(Message(portone, b"PRESS", 1, False))
        mqtt.incoming.put_nowait(Message(cancello, b"UNLOCK", 1, False))
        await until(lambda: len(self.access.unlocks) == 2)
        self.assertEqual([u[0] for u in self.access.unlocks], ["door-portone", "door-cancello"])
        await until(lambda: len(self.results(mqtt, "cancello_carrabile")) == 1)
        self.assertEqual(self.results(mqtt, "portone")[0]["door"], "Portone")
        self.assertTrue(self.results(mqtt, "portone")[0]["ok"])
        self.assertEqual(self.results(mqtt, "cancello_carrabile")[0]["door"], "Cancello carrabile")

        # the lock entity shows "unlocked", then "locked" again after relock_seconds
        await until(lambda: self.states(mqtt, "portone") == ["LOCKED", "UNLOCKED"])
        await until(lambda: self.states(mqtt, "portone") == ["LOCKED", "UNLOCKED", "LOCKED"], 3)
        self.assertTrue(all(p[3] for p in mqtt.published if p[0].endswith("/state")))

        # a second press on the same door within the cooldown is ignored
        mqtt.incoming.put_nowait(Message(portone, b"PRESS", 1, False))
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.access.unlocks), 2)

        # "LOCK" (Home Assistant lock entity) never calls the API
        mqtt.incoming.put_nowait(Message(cancello, b"LOCK", 1, False))
        await until(lambda: self.states(mqtt, "cancello_carrabile")[-1] == "LOCKED")
        self.assertEqual(len(self.access.unlocks), 2)

    async def test_failed_unlock_shows_jammed(self) -> None:
        await self.start(unlock={"enabled": True, "doors": DOORS, "relock_seconds": 1})
        mqtt = FakeMqtt.instances[0]
        self.access.unlock_error = RuntimeError("CODE_DEVICE_NOT_FOUND")
        mqtt.incoming.put_nowait(Message(f"{BASE}/unlock/portone/set", b"PRESS", 1, False))
        await until(lambda: self.states(mqtt, "portone")[-1:] == ["JAMMED"])
        self.assertFalse(self.results(mqtt, "portone")[0]["ok"])
        self.assertIn("NOT_FOUND", self.results(mqtt, "portone")[0]["error"])
        await until(lambda: self.states(mqtt, "portone")[-1] == "LOCKED", 3)

    async def test_retained_door_command_is_cleared(self) -> None:
        await self.start(unlock={"enabled": True, "doors": DOORS})
        mqtt = FakeMqtt.instances[0]
        topic = f"{BASE}/unlock/portone/set"
        mqtt.incoming.put_nowait(Message(topic, b"PRESS", 1, True))
        await until(lambda: (topic, "", 1, True) in mqtt.published)
        self.assertEqual(self.access.unlocks, [])

    async def test_stale_entities_are_removed(self) -> None:
        await self.start(unlock={"enabled": True, "doors": DOORS})
        mqtt = FakeMqtt.instances[0]
        node = "homeassistant/{}/access_family_router_family_a/{}/config"
        stale_button = node.format("button", "unlock_garage")
        stale_lock = node.format("lock", "lock_garage")
        current = node.format("button", "unlock_portone")
        other_family = "homeassistant/button/access_family_router_family_b/unlock_garage/config"
        for topic in (stale_button, stale_lock, current, other_family):
            mqtt.incoming.put_nowait(Message(topic, b'{"name":"x"}', 1, True))
        mqtt.incoming.put_nowait(Message(node.format("button", "unlock_old"), b"", 1, True))
        await until(lambda: (stale_lock, "", 1, True) in mqtt.published)
        self.assertIn((stale_button, "", 1, True), mqtt.published)
        removed = [p[0] for p in mqtt.published[-10:] if p[1] == "" and p[0].startswith("homeassistant/")]
        self.assertNotIn(current, removed)
        self.assertNotIn(other_family, removed)
        self.assertEqual(len(self.access.unlocks), 0)

    async def test_stale_cleanup_with_nested_prefix(self) -> None:
        await self.start(mqtt={"discovery_prefix": "ha/disc"}, unlock={"enabled": True, "doors": DOORS})
        mqtt = FakeMqtt.instances[0]
        self.assertIn("ha/disc/+/access_family_router_family_a/+/config", mqtt.subscriptions)
        stale = "ha/disc/button/access_family_router_family_a/unlock_garage/config"
        wrong_depth = "ha/button/access_family_router_family_a/unlock_garage/config"
        mqtt.incoming.put_nowait(Message(wrong_depth, b"{}", 1, True))
        mqtt.incoming.put_nowait(Message(stale, b"{}", 1, True))
        await until(lambda: (stale, "", 1, True) in mqtt.published)
        self.assertNotIn((wrong_depth, "", 1, True), mqtt.published)

    async def test_reconnect_and_queue(self) -> None:
        service = await self.start()
        first = FakeMqtt.instances[0]
        FakeMqtt.fail_connects = 2
        first.drop()
        await until(lambda: not service.mqtt_connected.is_set())

        # while MQTT is down: one fresh ring and one that becomes stale
        await self.access.emit(ring_message(ROOM_A, "old"))
        self.clock.now += STALE_RING_SECONDS + 1
        await self.access.emit(ring_message(ROOM_A, "fresh"))

        await asyncio.wait_for(service.mqtt_connected.wait(), 3)
        second = FakeMqtt.instances[-1]
        self.assertGreaterEqual(len(FakeMqtt.instances), 4)  # 2 failed attempts + 1 good
        self.assertEqual(second.published[0][1], "online")
        await until(lambda: any('"fresh"' in p[1] for p in second.published))
        rings = [json.loads(p[1])["request_id"] for p in second.published if p[0].endswith("/ring")]
        self.assertEqual(rings, ["fresh"], "stale ring must be dropped, fresh one delivered")
        doorbell = [p for p in second.published if p[0].endswith("/doorbell/set")]
        self.assertEqual(len(doorbell), 1)
        # retained call state is still delivered in order
        self.assertIn(("access_family_router/family_a/call", "ON", 1, True), second.published)

    async def test_publish_failure_keeps_message(self) -> None:
        service = await self.start()
        first = FakeMqtt.instances[0]
        first.fail_publish = True
        await self.access.emit(ring_message(ROOM_A, "r1"))
        await until(lambda: len(FakeMqtt.instances) >= 2 and service.mqtt_connected.is_set())
        second = FakeMqtt.instances[-1]
        await until(lambda: any(p[0].endswith("/ring") for p in second.published))

    async def test_expiry(self) -> None:
        await self.start()
        mqtt = FakeMqtt.instances[0]
        await self.access.emit(ring_message(ROOM_A, "r1"))
        await until(lambda: ("access_family_router/family_a/call", "ON", 1, True) in mqtt.published)
        self.clock.now += 61

        def expired() -> bool:
            return any(
                p[0].endswith("/call_result") and json.loads(p[1])["event_type"] == "expired"
                for p in mqtt.published
            )

        await until(expired)
        await until(lambda: mqtt.published[-1] == ("access_family_router/family_a/call", "OFF", 1, True))

    async def start_with_entries(self, resolve: Callable[..., Any],
                                 **match: Any) -> Service:
        """Family 'Famiglia A' with no rule: its entry name is the family name."""

        from family_router.directory import CallEntry

        class Resolver:
            calls: list[str] = []
            used: list[str] = []

            async def resolve(self, ring: Any) -> CallEntry | None:
                Resolver.calls.append(ring.request_id)
                name = await resolve(ring)
                if name is None:
                    return None
                return CallEntry(f"log-{ring.request_id}", 0, name, f"id-{name}", frozenset())

            def mark_used(self, log_id: str) -> None:
                Resolver.used.append(log_id)

        Resolver.calls = []
        self.resolver_calls = Resolver.calls
        cfg = make_config(family={"id": "family_a", "name": "Famiglia A", "match": match})
        service = Service(cfg, access=self.access, mqtt_factory=FakeMqtt, clock=self.clock,
                          expiry_interval=0.02, resolver=Resolver())  # type: ignore[arg-type]
        self.task = asyncio.create_task(service.run())
        await asyncio.wait_for(service.mqtt_connected.wait(), 3)
        await self.access.ready.wait()
        return service

    async def test_routing_by_directory_entry(self) -> None:
        names = {"other": "Famiglia B", "mine": "famiglia a", "lost": None}

        async def resolve(ring: Any) -> str | None:
            return names[ring.request_id]

        await self.start_with_entries(resolve)
        mqtt = FakeMqtt.instances[0]
        before = len(mqtt.published)
        await self.access.emit(ring_message("WR-random-1", "other"))
        with self.assertLogs("family_router", level="DEBUG"):
            await self.access.emit(ring_message("WR-random-2", "lost"))
            await asyncio.sleep(0.05)
        self.assertEqual(len(mqtt.published), before, "another entry must not ring")
        await self.access.emit(ring_message("WR-random-3", "mine"))
        await until(lambda: f"unifi/protect/{MAC}/doorbell/set" in mqtt.topics())
        ring = json.loads([p for p in mqtt.published if p[0] == f"{BASE}/ring"][-1][1])
        self.assertEqual(ring["directory_name"], "famiglia a")
        await self.access.emit(end_message("mine", 400))
        await until(lambda: mqtt.published[-1] == (f"{BASE}/call", "OFF", 1, True))
        # a late duplicate frame of a handled call: no second lookup, no ring
        calls = len(self.resolver_calls)
        await self.access.emit(ring_message("WR-random-3", "mine"))
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.resolver_calls), calls)

    @staticmethod
    def routing(mqtt: "FakeMqtt") -> list[dict[str, Any]]:
        return [json.loads(p[1]) for p in mqtt.published if p[0] == f"{BASE}/routing"]

    async def test_routing_problem_is_reported_and_clears(self) -> None:
        """Ubiquiti: the directory entry in the log is not a supported API and
        may change. Calls whose entry cannot be read must be noticed."""

        async def resolve(ring: Any) -> str | None:
            return "Famiglia B" if ring.request_id == "ok" else None

        await self.start_with_entries(resolve)
        mqtt = FakeMqtt.instances[0]
        self.assertIn((f"{BASE}/routing", '{"missed_in_a_row":0,"problem":false,"reason":""}',
                       1, True), mqtt.published)
        for n in range(3):
            await self.access.emit(ring_message("WR-x", f"lost-{n}"))
        await until(lambda: len(self.resolver_calls) == 3)
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.routing(mqtt)), 1, "within the grace time: no problem yet")
        with self.assertLogs("family_router.service", level="WARNING") as logs:
            self.clock.now += 31
            await until(lambda: self.routing(mqtt)[-1]["problem"])
        self.assertIn("ROUTING PROBLEM", logs.output[0])
        self.assertIn("ring_when_unknown", logs.output[0])
        self.assertEqual(self.routing(mqtt)[-1]["reason"], "entries_not_found")
        self.assertNotIn(f"{BASE}/ring", mqtt.topics(), "unknown calls do not ring by default")
        # a reconnect republishes the current state
        mqtt.drop()
        await until(lambda: len(FakeMqtt.instances) == 2 and bool(self.routing(FakeMqtt.instances[1])))
        self.assertTrue(self.routing(FakeMqtt.instances[1])[0]["problem"])
        # an entry found (even another family's) clears it
        mqtt = FakeMqtt.instances[1]
        with self.assertLogs("family_router.service", level="INFO") as logs:
            await self.access.emit(ring_message("WR-x", "ok"))
            await until(lambda: not self.routing(mqtt)[-1]["problem"])
        self.assertIn("Routing works again", "\n".join(logs.output))

    async def test_ring_when_unknown(self) -> None:
        import time as _time

        from family_router.directory import CallEntry

        gate = asyncio.Event()

        async def resolve(ring: Any) -> str | None:
            if ring.request_id == "slow":
                await gate.wait()
            return None

        service = await self.start_with_entries(resolve, ring_when_unknown=True)
        mqtt = FakeMqtt.instances[0]

        def rings() -> list[str]:
            return [json.loads(p[1])["request_id"] for p in mqtt.published if p[0] == f"{BASE}/ring"]

        # 1. unknown entry: rings once the lookup gives up
        for n in range(3):
            await self.access.emit(ring_message("WR-x", f"lost-{n}"))
        await until(lambda: len(rings()) == 3)
        ring = json.loads([p for p in mqtt.published if p[0] == f"{BASE}/ring"][-1][1])
        self.assertFalse(ring["directory_name"])
        # 2. three in a row: routing problem
        with self.assertLogs("family_router.service", level="WARNING"):
            self.clock.now += 31
            await until(lambda: bool(self.routing(mqtt)) and self.routing(mqtt)[-1]["problem"])
        # 3. now unknown calls ring at once, before the lookup is over
        pressed = int(_time.time())
        await self.access.emit(ring_message("WR-x", "slow", create_time=pressed))
        await until(lambda: "slow" in rings())
        self.assertFalse(gate.is_set())
        self.assertEqual(service._pending, {})  # noqa: SLF001 - the call can end normally
        await self.access.emit(end_message("slow", 107))
        await until(lambda: any(p[0] == f"{BASE}/call_result" and '"slow"' in p[1]
                                for p in mqtt.published))
        gate.set()
        await until(lambda: not service._checks)  # noqa: SLF001
        self.assertEqual(rings().count("slow"), 1)
        # 4. the same call found later in the log does not ring a second time ...
        late = CallEntry("late", pressed * 1000 + 600, "Famiglia A", "id-a", frozenset())
        with self.assertLogs("family_router.service", level="INFO") as logs:
            async with service._scan_lock:  # noqa: SLF001
                self.assertTrue(service._route_missed([late], "poll"))  # noqa: SLF001
        self.assertIn("already rung", "\n".join(logs.output))
        self.assertNotIn("log-late", rings())
        # ... but another call of this family does
        other = CallEntry("other", (pressed + 90) * 1000, "Famiglia A", "id-a", frozenset())
        async with service._scan_lock:  # noqa: SLF001
            service._route_missed([other], "poll")  # noqa: SLF001
        await until(lambda: "log-other" in rings())

    async def test_call_ended_before_lookup_does_not_ring(self) -> None:
        release = asyncio.Event()

        async def resolve(ring: Any) -> str:
            await release.wait()
            return "Famiglia A"

        await self.start_with_entries(resolve)
        mqtt = FakeMqtt.instances[0]
        before = len(mqtt.published)
        await self.access.emit(ring_message("WR-random-1", "short"))
        await self.access.emit(ring_message("WR-random-1", "short"))  # duplicate frame
        await self.access.emit(end_message("short", 108))
        with self.assertLogs("family_router.service", level="INFO") as logs:
            release.set()
            await until(lambda: any("ended before" in line for line in logs.output))
        self.assertEqual(len(mqtt.published), before)
        self.assertEqual(self.resolver_calls, ["short"])

    async def start_with_log(self) -> tuple[Service, list[dict[str, Any]]]:
        """Real resolver and finder over a fake system log, fast timings."""

        import time as _time

        from family_router.directory import DirectoryResolver

        hits: list[dict[str, Any]] = []
        reads: list[float] = []

        async def search_system_logs(since: int, until: int, *, topic: str = "all",
                                     page_size: int = 50) -> list[dict[str, Any]]:
            reads.append(_time.time())
            return list(hits)

        self.access.search_system_logs = search_system_logs  # type: ignore[attr-defined]
        self.reads = reads
        resolver = DirectoryResolver(self.access, waits=(0.02,) * 10)  # type: ignore[arg-type]
        cfg = make_config(family={"id": "family_a", "name": "Famiglia A", "match": {}},
                          log_poll_seconds=0)
        service = Service(cfg, access=self.access, mqtt_factory=FakeMqtt, clock=self.clock,
                          expiry_interval=0.02, resolver=resolver, burst_waits=(0.02,) * 5)
        self.task = asyncio.create_task(service.run())
        await asyncio.wait_for(service.mqtt_connected.wait(), 3)
        await self.access.ready.wait()
        await until(lambda: len(reads) >= 1)  # start-up read: takes note of the log
        return service, hits

    @staticmethod
    def log_hit(name: str, log_id: str, published: float | None = None) -> dict[str, Any]:
        import time as _time

        return {
            "_id": log_id,
            "_source": {
                "event": {"type": "access.remotecall.request",
                          "published": int((published or _time.time()) * 1000)},
                "target": [
                    {"type": "UA-G3-Intercom", "id": "e4388386be1d", "display_name": "G3"},
                    {"type": "door", "id": "d1", "display_name": "Portone"},
                    {"type": "UA-Int-Viewer", "id": "v1", "display_name": "Viewer"},
                    {"type": "directory", "id": f"id-{log_id}", "display_name": name},
                ],
            },
        }

    async def test_viewer_only_call_rings_from_the_system_log(self) -> None:
        import time as _time

        service, hits = await self.start_with_log()
        mqtt = FakeMqtt.instances[0]
        location = json.dumps({"event": "access.data.v2.location.update",
                               "data": {"id": "d1", "thumbnail": {"url": "x"}},
                               "meta": {"target_field": ["thumbnail"]}})
        # 1. no notification, only the door thumbnail update; the log entry
        #    becomes searchable a moment later
        with self.assertLogs("family_router.service", level="INFO") as logs:
            await self.access.emit(location)
            await asyncio.sleep(0.05)
            hits.append(self.log_hit("famiglia a", "viewer-1", published=_time.time() - 3))
            await until(lambda: f"unifi/protect/{MAC}/doorbell/set" in mqtt.topics())
        ring = json.loads([p for p in mqtt.published if p[0] == f"{BASE}/ring"][-1][1])
        self.assertEqual((ring["source"], ring["directory_name"]), ("system_log", "famiglia a"))
        self.assertEqual(ring["request_id"], "log-viewer-1")
        # the intercom's name from the log target fills device_name
        self.assertEqual(ring["device_name"], "G3")
        # the log tells which path found the call and how long after the press
        line = next(x for x in logs.output if "came without a notification" in x)
        self.assertRegex(line, r"found by thumbnail 3\.\d s after the press")

        # 2. a notified call: the burst from its thumbnail update must not ring it twice
        before = len([p for p in mqtt.published if p[0] == f"{BASE}/ring"])
        hits.append(self.log_hit("Famiglia A", "notified-1"))
        await self.access.emit(ring_message("WR-x-1", "notified", create_time=int(_time.time())))
        await self.access.emit(location)
        await asyncio.sleep(0.4)
        rings = [json.loads(p[1]) for p in mqtt.published if p[0] == f"{BASE}/ring"]
        self.assertEqual(len(rings), before + 1)
        self.assertEqual(rings[-1]["source"], "notification")

        # 3. a log entry pushed on the WebSocket is routed at once (another family's here)
        with self.assertLogs("family_router.service", level="INFO") as logs:
            await self.access.emit(json.dumps({"event": "access.logs.add",
                                               "data": self.log_hit("Famiglia B", "pushed-1")}))
        self.assertIn("came without a notification", "\n".join(logs.output))
        self.assertIn("found by access.logs.add", "\n".join(logs.output))
        rings = [p for p in mqtt.published if p[0] == f"{BASE}/ring"]
        self.assertEqual(len(rings), before + 1)
        self.assertTrue(service._resolver.is_used("pushed-1"))  # type: ignore[union-attr]

    async def test_missed_call_waits_for_pending_lookups(self) -> None:
        import time as _time

        service, hits = await self.start_with_log()
        mqtt = FakeMqtt.instances[0]
        # a notified call whose own entry is not written yet: the log only
        # holds a Viewer-only call; it must wait until the lookup is over
        hits.append(self.log_hit("Famiglia A", "viewer-2", published=_time.time() - 30))
        await self.access.emit(ring_message("WR-x-2", "slow", create_time=int(_time.time())))
        self.assertTrue(service._pending)
        async with service._scan_lock:
            self.assertFalse(service._route_missed(service._finder.offer(hits), "poll"))  # type: ignore[union-attr]
        with self.assertLogs("family_router.directory", level="WARNING"):
            await until(lambda: not service._pending)  # lookup gives up (own entry never came)
        with self.assertLogs("family_router.service", level="INFO") as logs:
            self.assertTrue(await service._scan_missed("poll"))
        self.assertRegex("\n".join(logs.output), r"found by poll 3\d\.\d s after the press")
        await until(lambda: any(p[0] == f"{BASE}/ring" for p in mqtt.published))
        ring = json.loads([p for p in mqtt.published if p[0] == f"{BASE}/ring"][-1][1])
        self.assertEqual(ring["request_id"], "log-viewer-2")

    async def test_calls_without_entry_in_the_log_raise_the_problem(self) -> None:
        """Viewer-only calls have no notification: if the log stops naming
        the entry, the calls themselves must show the problem."""

        import time as _time

        service, hits = await self.start_with_log()
        mqtt = FakeMqtt.instances[0]
        for n in range(3):
            unnamed = self.log_hit("x", f"u{n}", published=_time.time())
            unnamed["_source"]["target"] = unnamed["_source"]["target"][:3]
            hits.append(unnamed)
        with self.assertLogs("family_router.service", level="WARNING") as logs:
            await service._scan_missed("poll")  # noqa: SLF001
            await until(lambda: bool(self.routing(mqtt)) and self.routing(mqtt)[-1]["problem"])
        self.assertIn("last 3 calls", logs.output[0])
        hits.append(self.log_hit("Famiglia B", "named", published=_time.time()))
        await service._scan_missed("poll")  # noqa: SLF001
        await until(lambda: not self.routing(mqtt)[-1]["problem"])

    async def test_learn_mode_logs_doors(self) -> None:
        from family_router.config import parse_config

        from .support import raw_config

        async def list_doors() -> list[dict[str, str]]:
            return [{"id": "door-xyz", "full_name": "Console - Portone"}]

        self.access.list_doors = list_doors  # type: ignore[attr-defined]
        cfg = parse_config({**raw_config(family={"match": {}}), "learn_mode": True}, env={})
        with self.assertLogs("family_router.service", level="WARNING") as logs:
            service = Service(cfg, access=self.access, mqtt_factory=FakeMqtt, clock=self.clock)
            self.task = asyncio.create_task(service.run())
            await asyncio.wait_for(service.mqtt_connected.wait(), 3)
            await until(lambda: any("door-xyz" in line for line in logs.output))
        self.assertIn("LEARN: door 'Console - Portone' -> door_id door-xyz", "\n".join(logs.output))

        async def failing() -> list[dict[str, str]]:
            raise RuntimeError("HTTP 403")

        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.access.list_doors = failing  # type: ignore[attr-defined]
        # unlock off: a read-only token is expected, so only an info line
        with self.assertLogs("family_router.service", level="INFO") as logs:
            service = Service(cfg, access=self.access, mqtt_factory=FakeMqtt, clock=self.clock)
            self.task = asyncio.create_task(service.run())
            await asyncio.wait_for(service.mqtt_connected.wait(), 3)
            await until(lambda: any("view:space" in line for line in logs.output))
        self.assertTrue(any(line.startswith("INFO:") and "view:space" in line for line in logs.output))

    async def test_shutdown_publishes_offline(self) -> None:
        await self.start()
        mqtt = FakeMqtt.instances[0]
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.assertEqual(mqtt.published[-1], ("access_family_router/family_a/status", "offline", 1, True))
        self.assertTrue(mqtt.disconnected)

    async def test_console_clock_offset_is_learnt_from_notifications(self) -> None:
        """Found by the logic campaign: with this computer's clock far off,
        log reads for calls without notification used the wrong time."""

        import time as _time

        service = await self.start()
        with self.assertLogs("family_router.service", level="WARNING") as logs:
            service._learn_console_clock(int(_time.time()) + 400)  # noqa: SLF001
        self.assertAlmostEqual(service._console_time() - _time.time(), 400, delta=2)  # noqa: SLF001
        self.assertIn("check NTP", logs.output[0])
        service._learn_console_clock(int(_time.time()) + 3)  # noqa: SLF001 - a few s: ignored
        self.assertAlmostEqual(service._console_time() - _time.time(), 0, delta=1)  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
