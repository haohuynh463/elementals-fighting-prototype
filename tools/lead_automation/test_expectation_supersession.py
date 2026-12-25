"""Fault-injection tests for stale expectation supersession (Issue #141).

Covers the ASSIGN acceptance matrix: manual expectation replaced by an
exact-head event then completed; replacement FAIL / not completed;
replacement with different work_key/head; stale STATUS seq; duplicate
complete/alert; registry lost/restored; genuinely silent worker still
alerts at deadline.
"""

import os
import tempfile
import unittest

from tools.lead_automation.expectation_supersession import (
    complete_event,
    declare_supersession,
    due_alerts,
    empty_registry,
    load_registry,
    register_expectation,
    restore,
    save_registry,
    snapshot,
)

OLD = "qa-reverdict-preview-capture-yavg-20261225-1902"
NEW = "qa-reverdict-pr221-4aa838b-20261225-2010"
DEADLINE = "2026-12-25T23:44:00+07:00"


def seeded():
    registry = empty_registry()
    register_expectation(registry, OLD, work_key="qa:preview:reverdict:v1",
                         deadline=DEADLINE, source="manual", status_seq=100)
    declare_supersession(registry, OLD, NEW,
                         work_key="qa:pr221:reverdict:v1", head="4aa838b",
                         status_seq=101)
    return registry


class SupersessionTest(unittest.TestCase):
    def test_manual_replaced_by_exact_head_complete_tombstones(self):
        registry = seeded()
        decision, detail = complete_event(
            registry, NEW, work_key="qa:pr221:reverdict:v1", head="4aa838b",
            status_seq=102, now="2026-12-25T20:25:27+07:00")
        self.assertEqual(decision, "complete")
        self.assertEqual(detail["tombstoned"], [OLD])
        self.assertEqual(registry["expectations"][OLD]["state"], "tombstoned")
        self.assertEqual(due_alerts(registry, DEADLINE), [])

    def test_replacement_fail_does_not_tombstone(self):
        registry = seeded()
        decision, detail = complete_event(
            registry, NEW, outcome="failed",
            work_key="qa:pr221:reverdict:v1", head="4aa838b", status_seq=102)
        self.assertEqual(decision, "failed")
        self.assertEqual(detail["tombstoned"], [])
        self.assertEqual(registry["expectations"][OLD]["state"], "pending")
        self.assertEqual(due_alerts(registry, DEADLINE), [OLD])

    def test_replacement_not_completed_old_still_alerts(self):
        registry = seeded()
        self.assertEqual(due_alerts(registry, DEADLINE), [OLD])

    def test_different_work_key_or_head_does_not_tombstone(self):
        for work_key, head in [("qa:other:v1", "4aa838b"),
                               ("qa:pr221:reverdict:v1", "deadbee")]:
            registry = seeded()
            _, detail = complete_event(registry, NEW, work_key=work_key,
                                       head=head, status_seq=102)
            self.assertEqual(detail["tombstoned"], [])
            self.assertEqual(registry["expectations"][OLD]["state"],
                             "pending")

    def test_stale_status_seq_never_resurrects(self):
        registry = seeded()
        complete_event(registry, NEW, work_key="qa:pr221:reverdict:v1",
                       head="4aa838b", status_seq=102)
        decision, _ = register_expectation(
            registry, OLD, work_key="qa:preview:reverdict:v1",
            deadline=DEADLINE, status_seq=50)
        self.assertEqual(decision, "stale-ignored")
        decision, detail = complete_event(
            registry, NEW, work_key="qa:pr221:reverdict:v1", head="4aa838b",
            status_seq=50)
        self.assertEqual(decision, "stale-ignored")
        self.assertEqual(detail["tombstoned"], [])
        self.assertEqual(registry["expectations"][OLD]["state"], "tombstoned")
        self.assertEqual(due_alerts(registry, DEADLINE), [])

    def test_duplicate_complete_and_alert_blocked(self):
        registry = seeded()
        complete_event(registry, NEW, work_key="qa:pr221:reverdict:v1",
                       head="4aa838b", status_seq=102,
                       now="2026-12-25T20:25:27+07:00")
        decision, detail = complete_event(
            registry, NEW, work_key="qa:pr221:reverdict:v1", head="4aa838b",
            status_seq=103, now="2026-12-25T20:35:31+07:00")
        self.assertEqual(decision, "duplicate-blocked")
        self.assertEqual(detail["tombstoned"], [])
        self.assertEqual(
            registry["expectations"][OLD]["tombstoned_at"],
            "2026-12-25T20:25:27+07:00")
        silent = empty_registry()
        register_expectation(silent, "worker-silent", work_key="w:v1",
                             deadline=DEADLINE, status_seq=1)
        self.assertEqual(due_alerts(silent, DEADLINE), ["worker-silent"])
        self.assertEqual(due_alerts(silent, DEADLINE), [])

    def test_registry_lost_and_restored_preserves_tombstone(self):
        registry = seeded()
        complete_event(registry, NEW, work_key="qa:pr221:reverdict:v1",
                       head="4aa838b", status_seq=102)
        restored = restore(snapshot(registry))
        self.assertEqual(restored["expectations"][OLD]["state"], "tombstoned")
        self.assertEqual(due_alerts(restored, DEADLINE), [])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "registry.json")
            missing, recovered = load_registry(path)
            self.assertTrue(recovered)
            self.assertEqual(missing["expectations"], {})
            save_registry(registry, path)
            loaded, recovered = load_registry(path)
            self.assertFalse(recovered)
            self.assertEqual(loaded["expectations"][OLD]["state"],
                             "tombstoned")

    def test_declare_after_replacement_complete_tombstones(self):
        registry = empty_registry()
        register_expectation(registry, OLD, work_key="qa:preview:v1",
                             deadline=DEADLINE, status_seq=100)
        complete_event(registry, NEW, work_key="qa:pr221:reverdict:v1",
                       head="4aa838b", status_seq=101)
        decision, _ = declare_supersession(
            registry, OLD, NEW, work_key="qa:pr221:reverdict:v1",
            head="4aa838b", status_seq=102,
            now="2026-12-25T20:35:31+07:00")
        self.assertEqual(decision, "tombstoned")
        self.assertEqual(due_alerts(registry, DEADLINE), [])

    def test_genuinely_silent_worker_alerts_at_deadline(self):
        registry = empty_registry()
        register_expectation(registry, "platform-silent",
                             work_key="platform:x:v1", deadline=DEADLINE,
                             status_seq=1)
        self.assertEqual(
            due_alerts(registry, "2026-12-25T23:43:59+07:00"), [])
        self.assertEqual(due_alerts(registry, DEADLINE), ["platform-silent"])

    def test_terminal_expectation_cannot_reregister(self):
        registry = seeded()
        complete_event(registry, NEW, work_key="qa:pr221:reverdict:v1",
                       head="4aa838b", status_seq=102)
        decision, _ = register_expectation(
            registry, OLD, work_key="qa:preview:reverdict:v1",
            deadline=DEADLINE, status_seq=200)
        self.assertEqual(decision, "duplicate-blocked")
        self.assertEqual(registry["expectations"][OLD]["state"], "tombstoned")


if __name__ == "__main__":
    unittest.main()
