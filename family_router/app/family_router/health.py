"""Notice when the pressed directory entry can no longer be read.

The router tells families apart by the directory entry recorded in the
Access system log. Ubiquiti support confirmed (December 2026) that this
entry is an internal log detail, not a supported API: an Access update may
change or remove it. Calls would then silently stop ringing, so
:class:`RoutingHealth` watches for it and the service shows a "Routing
problem" sensor in Home Assistant and a warning in the log.

A call counts as *missed* when

* a notified call's entry was not found by the lookup, nor in the system
  log within ``grace`` seconds afterwards (an entry written late is still
  routed by the regular log checks), or
* the system log records a call with no directory entry in it.

Any entry found (by the lookup or by the log checks) counts as working.
``threshold`` missed calls in a row raise the problem; the next entry found
clears it.
"""

from __future__ import annotations

import json
import time
from collections import deque
from typing import Callable

__all__ = ["RoutingHealth", "MISSED_IN_A_ROW", "GRACE_SECONDS"]

MISSED_IN_A_ROW = 3
GRACE_SECONDS = 30.0

#: problem reasons published on the "routing" topic
NOT_FOUND = "entries_not_found"
PERMISSION = "no_system_log_permission"


class RoutingHealth:
    """Count calls whose directory entry could not be read."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        threshold: int = MISSED_IN_A_ROW,
        grace: float = GRACE_SECONDS,
    ) -> None:
        self._clock = clock
        self._threshold = max(1, threshold)
        self._grace = grace
        #: notified calls the lookup gave up on, still waiting for the log checks
        self._unresolved: deque[float] = deque(maxlen=50)
        #: calls without entry counted before their lookup gave up (the log
        #: checks often see them first): their lookup must not count again
        self._counted: deque[float] = deque(maxlen=50)
        self.missed = 0
        self.reason = ""

    @property
    def problem(self) -> bool:
        return bool(self.reason)

    # Every method returns True when ``reason`` changed.

    def found(self) -> bool:
        """The lookup found the entry of a notified call."""

        self.missed = 0
        return self._set("")

    def found_in_log(self) -> bool:
        """The log checks found an entry (late entry or a call without notification)."""

        if self._unresolved:
            self._unresolved.popleft()
        return self.found()

    def not_found(self) -> bool:
        """The lookup gave up on a notified call: the log checks may still find it."""

        now = self._clock()
        self._expire(now)
        if self._counted:
            self._counted.popleft()  # already counted as a call without entry
        else:
            self._unresolved.append(now)
        return False

    def unnamed_call(self) -> bool:
        """The system log recorded a call without a directory entry."""

        if self._unresolved:
            self._unresolved.popleft()  # most likely that same call
        else:
            self._counted.append(self._clock())
        return self._miss()

    def no_permission(self) -> bool:
        """The token cannot read the system log at all."""

        return self._set(PERMISSION)

    def tick(self) -> bool:
        """Count the notified calls nobody found within the grace time."""

        now = self._clock()
        self._expire(now)
        changed = False
        while self._unresolved and now - self._unresolved[0] >= self._grace:
            self._unresolved.popleft()
            changed = self._miss() or changed
        return changed

    def payload(self) -> str:
        return json.dumps(
            {"problem": self.problem, "reason": self.reason, "missed_in_a_row": self.missed},
            separators=(",", ":"),
            sort_keys=True,
        )

    # ------------------------------------------------------------- internal

    def _expire(self, now: float) -> None:
        while self._counted and now - self._counted[0] >= self._grace:
            self._counted.popleft()

    def _miss(self) -> bool:
        self.missed += 1
        if self.missed >= self._threshold and self.reason != PERMISSION:
            return self._set(NOT_FOUND)
        return False

    def _set(self, reason: str) -> bool:
        changed = reason != self.reason
        self.reason = reason
        return changed
