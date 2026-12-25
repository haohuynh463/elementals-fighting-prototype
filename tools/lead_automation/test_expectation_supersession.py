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
    _matches,
    complete_event,
    declare_supersession,
    due_alerts,
    empty_registry,
    load_registry,
    register_expectation,
    restore,
    save_registry,
    snapshot,
    validate_registry,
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

    def test_declare_without_expected_identity_fail_closed(self):
        # QA FAIL bb8a9bc exact case: declare(old, new) with no
        # work_key/head, then complete(new, totally:different,
        # deadbee) tombstoned old. Declare must now refuse, and a
        # restored registry carrying null expected identity must
        # never match any completing identity.
        for work_key, head in [(None, None), ("qa:x:v1", None),
                               (None, "4aa838b"), ("", "4aa838b"),
                               ("qa:x:v1", "  "), (True, "4aa838b")]:
            registry = empty_registry()
            register_expectation(registry, OLD, work_key="qa:preview:v1",
                                 deadline=DEADLINE, status_seq=100)
            with self.assertRaises(ValueError):
                declare_supersession(registry, OLD, NEW,
                                     work_key=work_key, head=head,
                                     status_seq=101)
            self.assertEqual(registry["expectations"][OLD]["state"],
                             "pending")
            self.assertIsNone(
                registry["expectations"][OLD]["superseded_by"])
        legacy = empty_registry()
        register_expectation(legacy, OLD, work_key="qa:preview:v1",
                             deadline=DEADLINE, status_seq=100)
        legacy["expectations"][OLD]["superseded_by"] = NEW
        legacy["expectations"][OLD]["expected_work_key"] = None
        legacy["expectations"][OLD]["expected_head"] = None
        self.assertFalse(_matches(legacy["expectations"][OLD],
                                  "totally:different", "deadbee"))
        _, detail = complete_event(
            legacy, NEW, work_key="totally:different", head="deadbee",
            status_seq=101)
        self.assertEqual(detail["tombstoned"], [])
        self.assertEqual(legacy["expectations"][OLD]["state"], "pending")
        self.assertEqual(due_alerts(legacy, DEADLINE), [OLD])

    def test_validate_registry_rejects_bool_version_and_seq(self):
        for field in ("version", "last_status_seq"):
            registry = empty_registry()
            registry[field] = True
            with self.assertRaises(ValueError):
                validate_registry(registry)

    def test_due_alerts_mixed_offset_and_naive_fail_closed(self):
        registry = empty_registry()
        register_expectation(registry, "mixed", work_key="w:v1",
                             deadline=DEADLINE, status_seq=1)
        # 23:44+07:00 == 16:44Z; lexicographic compare would miss it.
        self.assertEqual(due_alerts(registry, "2026-12-25T16:43:59Z"), [])
        self.assertEqual(due_alerts(registry, "2026-12-25T16:44:00Z"),
                         ["mixed"])
        naive = empty_registry()
        register_expectation(naive, "naive", work_key="w:v1",
                             deadline="2026-12-25T23:44:00", status_seq=1)
        with self.assertRaises(ValueError):
            due_alerts(naive, DEADLINE)
        with self.assertRaises(ValueError):
            due_alerts(naive, "2026-12-25T23:44:00")


if __name__ == "__main__":
    unittest.main()
