"""Service orchestration: Access notifications -> router -> MQTT.

The Access WebSocket and the MQTT connection are independent: each one
reconnects on its own. Messages produced while MQTT is down are queued;
ring triggers that are too old by the time MQTT is back are dropped, so a
family is never rung minutes after the visitor left.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
import time
from collections import deque
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Protocol

from .aiotools import with_timeout
from .config import Config, DoorConfig
from .directory import DEFAULT_WAITS, CallEntry, DirectoryResolver, MissedCallFinder
from .discovery import discovery_filter, discovery_messages
from .events import CallEnded, CallHint, RingEvent, parse_message
from .health import NOT_FOUND, RoutingHealth
from .mqtt import Message, MqttClient, Will
from .router import FamilyRouter, Publish

__all__ = ["Service"]

_LOGGER = logging.getLogger(__name__)

#: ring triggers older than this are not delivered after an MQTT outage
STALE_RING_SECONDS = 15.0
UNLOCK_PAYLOADS = frozenset({"PRESS", "UNLOCK"})
LOCK_PAYLOAD = "LOCK"
_QUEUE_LIMIT = 500
#: a call found in the log this close to a call rung by ``ring_when_unknown``
#: is taken for that same call (seconds, console clock)
_FALLBACK_SAME_CALL = 20.0
_ISSUES_URL = "https://github.com/alfo152/unifi-access-family-router/issues"


class AccessLike(Protocol):
    async def listen(
        self,
        on_message: Callable[[str | bytes], Awaitable[None]],
        on_state: Callable[[bool], None] | None = None,
    ) -> None: ...

    async def unlock(self, door_id: str, actor_id: str, actor_name: str) -> None: ...


class MqttLike(Protocol):
    async def connect(self) -> None: ...

    async def disconnect(self) -> None: ...

    async def publish(
        self, topic: str, payload: str | bytes, qos: int = 0, retain: bool = False
    ) -> None: ...

    async def subscribe(self, topic_filter: str, qos: int = 1) -> int: ...

    def messages(self) -> Any: ...

    async def wait_closed(self) -> None: ...


MqttFactory = Callable[[Will], MqttLike]


def _mqtt_ssl(config: Config) -> ssl.SSLContext | None:
    if not config.mqtt.tls:
        return None
    ctx = ssl.create_default_context()
    if config.mqtt.tls_insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def _cancel_and_wait(tasks: list["asyncio.Task[Any]"], timeout: float = 5.0) -> None:
    """Cancel tasks and wait for them, without ever hanging forever."""

    for task in tasks:
        task.cancel()
    done, pending = await asyncio.wait(tasks, timeout=timeout)
    for task in pending:
        _LOGGER.error("Task %s did not stop within %.0fs", task.get_name(), timeout)
    for task in done:
        if not task.cancelled():
            task.exception()  # mark as retrieved


class Service:
    def __init__(
        self,
        config: Config,
        *,
        access: AccessLike | None = None,
        mqtt_factory: MqttFactory | None = None,
        clock: Callable[[], float] = time.monotonic,
        expiry_interval: float = 2.0,
        mqtt_initial_backoff: float = 1.0,
        mqtt_max_backoff: float = 30.0,
        resolver: DirectoryResolver | None = None,
        finder: MissedCallFinder | None = None,
        burst_waits: tuple[float, ...] = DEFAULT_WAITS,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.router = FamilyRouter(config, clock=clock)
        self.topics = self.router.topics
        self._clock = clock
        self._wall_clock = wall_clock
        #: console clock - this computer's clock, learnt from notifications
        #: (0 unless the two differ by more than 30 s)
        self._console_offset = 0.0
        self._expiry_interval = expiry_interval
        self._mqtt_initial_backoff = mqtt_initial_backoff
        self._mqtt_max_backoff = mqtt_max_backoff
        if access is None:
            from .access_api import AccessClient

            access = AccessClient(config.access)
        self.access: AccessLike = access
        if resolver is None and self.router.needs_directory and hasattr(
            access, "search_system_logs"
        ):
            resolver = DirectoryResolver(access)  # type: ignore[arg-type]
        self._resolver = resolver
        if finder is None and isinstance(resolver, DirectoryResolver):
            poll = config.log_poll_seconds
            # Without regular reads the gap between two reads can be long:
            # the 2-minute read window alone keeps old calls from ringing.
            max_gap = poll + 30.0 if poll > 0 else float("inf")
            finder = MissedCallFinder(
                access,  # type: ignore[arg-type]
                resolver,
                clock=self._console_time,
                max_gap=max(60.0, max_gap),
            )
        self._finder = finder
        self._health = RoutingHealth(clock) if resolver is not None else None
        #: (router clock, press time on the console clock) of calls rung by
        #: ``ring_when_unknown``: their entry, if found later, must not ring again
        self._fallback_calls: deque[tuple[float, float]] = deque(maxlen=20)
        #: lookups of calls already rung by ``ring_when_unknown``
        self._checks: set["asyncio.Task[Any]"] = set()
        self._burst_waits = burst_waits
        self._burst_task: "asyncio.Task[None] | None" = None
        self._scan_lock = asyncio.Lock()
        self._pending: dict[str, "asyncio.Task[None]"] = {}
        self._ended_early: set[str] = set()
        self._mqtt_factory = mqtt_factory or self._default_mqtt_factory
        self._queue: deque[tuple[float, Publish]] = deque()
        self._queue_event = asyncio.Event()
        self._doors: dict[str, DoorConfig] = (
            {self.topics.door_command(door): door for door in config.unlock.doors}
            if config.unlock.enabled
            else {}
        )
        self._last_unlock: dict[str, float] = {}
        self._relock_tasks: dict[str, "asyncio.Task[None]"] = {}
        self._discovery_filter = discovery_filter(config) if config.mqtt.discovery else ""
        self._discovery_topics: frozenset[str] = frozenset()
        self.access_connected = False
        self.mqtt_connected = asyncio.Event()

    # ------------------------------------------------------------ factory

    def _default_mqtt_factory(self, will: Will) -> MqttLike:
        q = self.config.mqtt
        return MqttClient(
            q.host,
            q.port,
            client_id=q.client_id,
            username=q.username,
            password=q.password,
            keepalive=q.keepalive,
            will=will,
            ssl_context=_mqtt_ssl(self.config),
        )

    # -------------------------------------------------------------- queue

    def _enqueue(self, messages: list[Publish]) -> None:
        now = self._clock()
        for message in messages:
            if len(self._queue) >= _QUEUE_LIMIT:
                dropped = self._queue.popleft()
                _LOGGER.warning("Outgoing queue full, dropping %s", dropped[1].topic)
            self._queue.append((now, message))
        if messages:
            self._queue_event.set()

    def _is_stale(self, queued_at: float, message: Publish) -> bool:
        ring_topics = {self.topics.ring, self.topics.homebridge_doorbell}
        return (
            message.topic in ring_topics
            and self._clock() - queued_at > STALE_RING_SECONDS
        )

    # ------------------------------------------------------------ handlers

    async def _on_access_message(self, raw: str | bytes) -> None:
        event = parse_message(raw)
        if isinstance(event, CallHint):
            if self._finder is not None:
                if event.kind == "log":
                    async with self._scan_lock:
                        entries = self._finder.offer(event.entries)
                        self._note_unnamed()
                        self._route_missed(entries, "access.logs.add")
                else:
                    self._start_burst()
            return
        if isinstance(event, RingEvent) and event.create_time:
            self._learn_console_clock(event.create_time)
        if isinstance(event, RingEvent) and self._resolver is not None:
            if event.request_id not in self._pending and not self.router.has_seen(
                event.request_id
            ):
                # The system log lookup takes a moment: never block the socket.
                self._pending[event.request_id] = asyncio.create_task(
                    self._resolve_and_route(event), name=f"resolve-{event.request_id}"
                )
            return
        if isinstance(event, CallEnded) and event.request_id in self._pending:
            self._ended_early.add(event.request_id)
            return
        self._enqueue(self.router.handle(event))

    async def _resolve_and_route(self, ring: RingEvent) -> None:
        assert self._resolver is not None
        early = self._fallback_now()
        task = asyncio.current_task()
        if early:
            # Entries cannot be read at the moment: ring at once instead of
            # after the whole lookup. The lookup still runs, to notice when
            # routing works again.
            self._pending.pop(ring.request_id, None)
            if task is not None:
                self._checks.add(task)
            _LOGGER.info(
                "Ring %s: directory entries cannot be read at the moment, ringing at once "
                "(ring_when_unknown)",
                ring.request_id,
            )
            self._ring_unknown(ring)
        try:
            entry = await self._resolver.resolve(ring)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - route without the entry name
            _LOGGER.exception("Error while looking up the pressed directory entry")
            entry = None
        finally:
            if early:
                if task is not None:
                    self._checks.discard(task)
            else:
                self._pending.pop(ring.request_id, None)
        self._note_lookup(entry)
        if early:
            return
        if entry is not None:
            ring = replace(ring, directory_name=entry.name, directory_id=entry.entry_id)
        if ring.request_id in self._ended_early:
            self._ended_early.discard(ring.request_id)
            _LOGGER.info(
                "Call %s (entry '%s') ended before it could be routed: not ringing",
                ring.request_id,
                ring.directory_name or "?",
            )
            return
        if entry is None and self.config.family.match.ring_when_unknown:
            self._ring_unknown(ring)
            return
        self._enqueue(self.router.handle(ring))

    # ------------------------------------------------------ routing health

    def _fallback_now(self) -> bool:
        return (
            self.config.family.match.ring_when_unknown
            and self._health is not None
            and self._health.problem
        )

    def _ring_unknown(self, ring: RingEvent) -> None:
        """Route a call whose entry is unknown; remember it if it rings."""

        messages = self.router.handle(ring)
        if any(m.topic == self.topics.ring for m in messages):
            created = ring.create_time or 0
            anchor = created / 1000.0 if created > 10_000_000_000 else float(created)
            if anchor < 1_500_000_000:
                anchor = self._console_time()
            self._fallback_calls.append((self._clock(), anchor))
        self._enqueue(messages)

    def _rung_by_fallback(self, entry: CallEntry) -> bool:
        """True if ``entry`` is most likely a call ``ring_when_unknown`` already rang."""

        now = self._clock()
        while self._fallback_calls and now - self._fallback_calls[0][0] > 60:
            self._fallback_calls.popleft()
        pressed = entry.published_ms / 1000.0
        for item in self._fallback_calls:
            if abs(pressed - item[1]) <= _FALLBACK_SAME_CALL:
                self._fallback_calls.remove(item)
                return True
        return False

    def _note_lookup(self, entry: CallEntry | None) -> None:
        if self._health is None:
            return
        if getattr(self._resolver, "permission_error", False):
            changed = self._health.no_permission()
        elif entry is not None:
            changed = self._health.found()
        else:
            changed = self._health.not_found()
        self._health_changed(changed)

    def _note_unnamed(self) -> None:
        """Count calls the system log recorded without a directory entry."""

        take = getattr(self._finder, "take_unnamed", None)
        if self._health is None or take is None:
            return
        for _ in range(take()):
            self._health_changed(self._health.unnamed_call())

    def _health_changed(self, changed: bool) -> None:
        if not changed or self._health is None:
            return
        if self._health.reason == NOT_FOUND:
            _LOGGER.warning(
                "ROUTING PROBLEM: the directory entry of the last %d calls could not be read "
                "from the Access system log. An Access update may have changed the log (this "
                "detail is not a supported Ubiquiti API), so this family's calls may not "
                "ring. %s",
                self._health.missed,
                "Unknown calls ring anyway (ring_when_unknown)."
                if self.config.family.match.ring_when_unknown
                else "Meanwhile 'ring_when_unknown' rings on every unknown call. Please report "
                f"it: {_ISSUES_URL}",
            )
        elif not self._health.problem:
            _LOGGER.info("Routing works again: directory entries are found in the system log")
        self._enqueue([Publish(self.topics.routing, self._health.payload(), retain=True, qos=1)])

    def _console_time(self) -> float:
        """Now on the console's clock (log reads use it)."""

        return self._wall_clock() + self._console_offset

    def _learn_console_clock(self, create_time: int) -> None:
        seconds = create_time / 1000.0 if create_time > 10_000_000_000 else float(create_time)
        if seconds < 1_500_000_000:
            return
        diff = seconds - self._wall_clock()
        offset = round(diff) if abs(diff) > 30 else 0.0
        if abs(offset - self._console_offset) > 5:  # create_time has 1 s steps
            if offset:
                _LOGGER.warning(
                    "The console clock is %+.0f s from this computer's: reading the system "
                    "log on the console's time (check NTP on both)",
                    offset,
                )
            self._console_offset = offset

    # ------------------------------------------ calls without notification

    def _route_missed(self, entries: list[CallEntry], found_by: str) -> bool:
        """Route log-only calls; ``False`` if postponed. Call with the lock held.

        ``found_by`` names what found them: "thumbnail" (reads after a door
        thumbnail update), "access.logs.add" (entry pushed on the WebSocket)
        or "poll" (the regular check every ``log_poll_seconds``).
        """

        if not entries:
            return False
        if self._pending:
            # A notified call is still looking for its own log entry: wait,
            # or that entry could be taken for a call without notification.
            return False
        assert self._resolver is not None
        now = self._console_time()  # the log's published times use the console clock
        for entry in entries:
            self._resolver.mark_used(entry.log_id)
            # console and router clocks may differ a little: never negative
            delay = round(max(0.0, now - entry.published_ms / 1000.0), 1)
            ring = RingEvent(
                request_id=f"log-{entry.log_id}",
                room_id="",
                device_id=entry.intercom_id,
                device_name=entry.intercom_name,
                device_type=entry.intercom_type,
                door_name=entry.door_name,
                create_time=entry.published_ms // 1000,
                directory_name=entry.name,
                directory_id=entry.entry_id,
                source="system_log",
                found_by=found_by,
                found_after=delay,
            )
            if self._health is not None:
                self._health_changed(self._health.found_in_log())
            if (
                self._fallback_calls
                and self.router.matches(ring)[0]
                and self._rung_by_fallback(entry)
            ):
                _LOGGER.info(
                    "A call found in the system log %.1f s after the press was already rung "
                    "(ring_when_unknown): not ringing it again",
                    delay,
                )
                continue
            # no entry name at INFO: the call may be a neighbour's
            _LOGGER.info(
                "A call came without a notification (an entry that rings only "
                "Intercom Viewers?): found by %s %.1f s after the press, routing it "
                "from the system log",
                found_by,
                delay,
            )
            _LOGGER.debug("Call without notification: entry '%s'", entry.name)
            self._enqueue(self.router.handle(ring))
        return True

    async def _scan_missed(self, found_by: str) -> bool:
        assert self._finder is not None
        async with self._scan_lock:
            entries = await self._finder.scan()
            self._note_unnamed()  # missed calls first: a found entry then clears them
            return self._route_missed(entries, found_by)

    def _start_burst(self) -> None:
        """A call may have just happened: read the log a few times soon."""

        if self._burst_task is not None and not self._burst_task.done():
            self._burst_task.cancel()
        self._burst_task = asyncio.create_task(self._burst(), name="log-burst")

    async def _burst(self) -> None:
        for wait in (0.0, *self._burst_waits):
            await asyncio.sleep(wait)
            if await self._scan_missed("thumbnail"):
                return

    async def _poll_loop(self) -> None:
        """First read: note the calls already in the log. Then check regularly."""

        if self._finder is None:
            return
        await self._scan_missed("poll")
        interval = self.config.log_poll_seconds
        if interval <= 0:
            return
        while True:
            await asyncio.sleep(interval)
            await self._scan_missed("poll")

    def _on_access_state(self, connected: bool) -> None:
        self.access_connected = connected

    async def _handle_command(self, client: MqttLike, message: Message) -> None:
        if self._discovery_filter and self._is_discovery_topic(message.topic):
            await self._clean_discovery(client, message)
            return
        door = self._doors.get(message.topic)
        if door is None:
            return
        payload = message.payload.decode("utf-8", "replace").strip().upper()
        if not payload:
            return  # empty payload = a retained command being cleared
        if message.retain:
            # A retained command would otherwise open the door at every
            # reconnect: ignore it and delete it from the broker.
            _LOGGER.warning("Ignoring and clearing retained unlock command on %s", message.topic)
            await client.publish(message.topic, b"", qos=1, retain=True)
            return
        label = door.name or "door"
        if payload == LOCK_PAYLOAD:
            # Access doors relock by themselves: just confirm the state.
            _LOGGER.info("Lock request for %s: the door relocks by itself", label)
            await client.publish(self.topics.door_state(door), "LOCKED", qos=1, retain=True)
            return
        if payload not in UNLOCK_PAYLOADS:
            _LOGGER.warning("Ignoring unlock command with payload %r", payload[:20])
            return
        now = self._clock()
        if now - self._last_unlock.get(door.key, float("-inf")) < self.config.unlock.cooldown_seconds:
            _LOGGER.info("Unlock of %s ignored: cooldown active", label)
            return
        self._last_unlock[door.key] = now
        result: dict[str, Any] = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "door": door.name,
        }
        try:
            await self.access.unlock(
                door.door_id,
                actor_id=f"family-router-{self.config.family.id}",
                actor_name=self.config.unlock.actor_name,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - report every failure
            _LOGGER.error("Unlock of %s failed: %s", label, exc)
            result.update(ok=False, error=str(exc)[:200])
            state = "JAMMED"
        else:
            _LOGGER.info("%s unlocked for family '%s'", label.capitalize(), self.config.family.name)
            result.update(ok=True)
            state = "UNLOCKED"
        await client.publish(
            self.topics.door_result(door), json.dumps(result, sort_keys=True), qos=1
        )
        await client.publish(self.topics.door_state(door), state, qos=1, retain=True)
        previous = self._relock_tasks.pop(door.key, None)
        if previous is not None:
            previous.cancel()
        self._relock_tasks[door.key] = asyncio.create_task(
            self._relock(client, door), name=f"relock-{door.key or 'door'}"
        )

    async def _relock(self, client: MqttLike, door: DoorConfig) -> None:
        """Show the lock entity as locked again once the door has relocked."""

        await asyncio.sleep(self.config.unlock.relock_seconds)
        try:
            await client.publish(self.topics.door_state(door), "LOCKED", qos=1, retain=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the next session republishes it
            _LOGGER.debug("Cannot publish the relocked state: %s", exc)

    def _is_discovery_topic(self, topic: str) -> bool:
        parts = topic.split("/")
        prefix = self.config.mqtt.discovery_prefix.split("/")
        return (
            len(parts) == len(prefix) + 4
            and parts[: len(prefix)] == prefix
            and parts[len(prefix) + 1] == f"access_family_router_{self.config.family.id}"
            and parts[-1] == "config"
        )

    async def _clean_discovery(self, client: MqttLike, message: Message) -> None:
        """Remove entities this family published earlier but no longer has.

        Renaming or removing a door would otherwise leave an "unavailable"
        entity behind in Home Assistant.
        """

        if not message.payload or message.topic in self._discovery_topics:
            return
        _LOGGER.info("Removing an entity that is no longer configured: %s", message.topic)
        await client.publish(message.topic, b"", qos=1, retain=True)

    async def _log_doors(self) -> None:
        """Learn mode helper: print the door IDs (needed for unlock.door_id)."""

        list_doors = getattr(self.access, "list_doors", None)
        if list_doors is None:
            return
        try:
            doors = await list_doors()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - informational only
            log = _LOGGER.warning if self.config.unlock.enabled else _LOGGER.info
            log("LEARN: cannot list doors (%s). The token needs 'view:space' for unlock.", exc)
            return
        for door in doors:
            name = door.get("full_name") or door.get("name") or "?"
            short = str(door.get("name") or name).strip()
            _LOGGER.warning(
                "LEARN: door '%s' -> door_id %s (add-on: unlock.doors \"%s=%s\")",
                name,
                door.get("id", "?"),
                short,
                door.get("id", "?"),
            )

    # --------------------------------------------------------------- loops

    async def _expiry_loop(self) -> None:
        while True:
            await asyncio.sleep(self._expiry_interval)
            self._enqueue(self.router.expire())
            if self._health is not None:
                self._health_changed(self._health.tick())

    async def _publisher(self, client: MqttLike) -> None:
        while True:
            while self._queue:
                queued_at, message = self._queue[0]
                if self._is_stale(queued_at, message):
                    self._queue.popleft()
                    _LOGGER.warning("Dropping stale ring message for %s", message.topic)
                    continue
                await client.publish(message.topic, message.payload, message.qos, message.retain)
                self._queue.popleft()
            self._queue_event.clear()
            await self._queue_event.wait()

    async def _commands(self, client: MqttLike) -> None:
        async for message in client.messages():
            await self._handle_command(client, message)

    async def _mqtt_session(self, client: MqttLike) -> None:
        await client.publish(self.topics.status, "online", qos=1, retain=True)
        discovery = discovery_messages(self.config, self.topics)
        self._discovery_topics = frozenset(m.topic for m in discovery if m.payload)
        for message in discovery:
            await client.publish(message.topic, message.payload, message.qos, message.retain)
        for message in self.router.reset_messages():
            await client.publish(message.topic, message.payload, message.qos, message.retain)
        if self._health is not None:
            await client.publish(self.topics.routing, self._health.payload(), qos=1, retain=True)
        for door in self._doors.values():
            await client.publish(self.topics.door_state(door), "LOCKED", qos=1, retain=True)
        for topic in self._doors:
            await client.subscribe(topic, qos=1)
        if self._discovery_filter:
            # retained discovery configs arrive right away: stale ones are removed
            await client.subscribe(self._discovery_filter, qos=1)
        self.mqtt_connected.set()
        _LOGGER.info(
            "MQTT ready on %s:%s (topics under %s)",
            self.config.mqtt.host,
            self.config.mqtt.port,
            self.topics.base,
        )
        tasks = [
            asyncio.create_task(self._publisher(client), name="mqtt-publisher"),
            asyncio.create_task(self._commands(client), name="mqtt-commands"),
            asyncio.create_task(client.wait_closed(), name="mqtt-wait-closed"),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # re-raise the reason
            raise ConnectionError("MQTT session ended")
        finally:
            relocks = list(self._relock_tasks.values())
            self._relock_tasks.clear()
            await _cancel_and_wait(tasks + relocks)

    async def _mqtt_loop(self) -> None:
        delay = self._mqtt_initial_backoff
        will = Will(self.topics.status, b"offline", qos=1, retain=True)
        while True:
            client = self._mqtt_factory(will)
            started = self._clock()
            try:
                await client.connect()
                try:
                    await self._mqtt_session(client)
                finally:
                    self.mqtt_connected.clear()
            except asyncio.CancelledError:
                try:
                    await with_timeout(
                        client.publish(self.topics.status, "offline", qos=1, retain=True), 2.0
                    )
                except BaseException:  # noqa: BLE001 - best effort on shutdown
                    pass
                try:
                    await with_timeout(client.disconnect(), 2.0)
                except BaseException:  # noqa: BLE001
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect on any failure
                _LOGGER.warning(
                    "MQTT connection to %s:%s failed: %s",
                    self.config.mqtt.host,
                    self.config.mqtt.port,
                    exc or exc.__class__.__name__,
                )
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            if self._clock() - started > 60:
                delay = self._mqtt_initial_backoff
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._mqtt_max_backoff)

    # ---------------------------------------------------------------- run

    async def run(self) -> None:
        """Run until cancelled."""

        _LOGGER.info(
            "Starting for family '%s' (%s)%s",
            self.config.family.name,
            self.config.family.id,
            " in LEARN MODE" if self.config.learn_mode else "",
        )
        match = self.config.family.match
        if match.directory_names:
            _LOGGER.info(
                "Ringing for the directory entr%s %s%s",
                "y" if len(match.directory_names) == 1 else "ies",
                ", ".join(f"'{name}'" for name in match.directory_names),
                " (the family name: set 'family.directory_names' if your entry is "
                "called differently)"
                if self.config.family.directory_from_name
                else "",
            )
        if match.room_ids:
            _LOGGER.warning(
                "'room_ids' is deprecated: room_id changes on every call on a real G3 "
                "Intercom. Use 'family.directory_names' (the name of your directory entry)."
            )
        tasks = [
            asyncio.create_task(self._mqtt_loop(), name="mqtt-loop"),
            asyncio.create_task(
                self.access.listen(self._on_access_message, self._on_access_state),
                name="access-listen",
            ),
            asyncio.create_task(self._expiry_loop(), name="expiry"),
        ]
        helpers = []
        if self.config.learn_mode:
            helpers.append(asyncio.create_task(self._log_doors(), name="learn-doors"))
        if self._finder is not None:
            helpers.append(asyncio.create_task(self._poll_loop(), name="log-poll"))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise RuntimeError("a service task stopped unexpectedly")
        finally:
            burst = [self._burst_task] if self._burst_task is not None else []
            await _cancel_and_wait(
                tasks + helpers + burst + list(self._pending.values()) + list(self._checks),
                timeout=10.0,
            )
