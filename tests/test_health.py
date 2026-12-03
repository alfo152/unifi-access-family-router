"""Routing health: notice when directory entries can no longer be read."""

from __future__ import annotations

import json
import unittest

from family_router.health import NOT_FOUND, PERMISSION, RoutingHealth


class RoutingHealthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1000.0
        self.health = RoutingHealth(lambda: self.now, threshold=3, grace=30.0)

    def test_three_calls_not_found_raise_the_problem(self) -> None:
        for _ in range(3):
            self.assertFalse(self.health.not_found())
            self.now += 5
        self.assertFalse(self.health.tick())  # still within the grace time
        self.now += 30
        self.assertTrue(self.health.tick())
        self.assertTrue(self.health.problem)
        self.assertEqual(self.health.reason, NOT_FOUND)
        self.assertEqual(json.loads(self.health.payload()),
                         {"problem": True, "reason": NOT_FOUND, "missed_in_a_row": 3})
        # the next entry found clears it
        self.assertTrue(self.health.found())
        self.assertFalse(self.health.problem)
        self.assertEqual(self.health.missed, 0)
        self.assertFalse(self.health.found())  # no change, nothing to publish

    def test_entry_found_later_by_the_log_checks_is_not_a_miss(self) -> None:
        self.health.not_found()
        self.now += 8
        self.health.found_in_log()  # written late, routed by the regular check
        self.now += 60
        self.assertFalse(self.health.tick())
        self.assertEqual(self.health.missed, 0)

    def test_found_entries_reset_the_count(self) -> None:
        self.health.unnamed_call()
        self.health.unnamed_call()
        self.health.found()
        self.health.unnamed_call()
        self.health.unnamed_call()
        self.assertFalse(self.health.problem)
        self.assertTrue(self.health.unnamed_call())
        self.assertTrue(self.health.problem)

    def test_a_call_without_entry_counts_once(self) -> None:
        # the log check sees the call before its lookup gives up ...
        self.health.unnamed_call()
        self.now += 10
        self.health.not_found()
        self.now += 60
        self.health.tick()
        self.assertEqual(self.health.missed, 1)
        # ... or the other way round
        self.health.not_found()
        self.now += 5
        self.health.unnamed_call()
        self.now += 60
        self.health.tick()
        self.assertEqual(self.health.missed, 2)

    def test_old_unnamed_calls_do_not_hide_a_new_lookup(self) -> None:
        self.health.unnamed_call()
        self.now += 120  # long ago: not this call
        self.health.not_found()
        self.now += 31
        self.health.tick()
        self.assertEqual(self.health.missed, 2)

    def test_missing_permission(self) -> None:
        self.assertTrue(self.health.no_permission())
        self.assertEqual(self.health.reason, PERMISSION)
        for _ in range(5):
            self.health.unnamed_call()
        self.assertEqual(self.health.reason, PERMISSION)  # stays the clearer reason

    def test_starts_without_problem(self) -> None:
        self.assertEqual(json.loads(self.health.payload()),
                         {"problem": False, "reason": "", "missed_in_a_row": 0})


if __name__ == "__main__":
    unittest.main()
