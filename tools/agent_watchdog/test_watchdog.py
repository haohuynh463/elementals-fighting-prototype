import unittest
from tools.agent_watchdog.watchdog import (winning_claim, duplicate_attempts, latest_decision,
                      watchdog_alerts, latency_segments)


class T(unittest.TestCase):
    def test_smaller_claim_wins(self):
        claims = [{"comment_id": 9, "event_id": "e", "issue": 141},
                  {"comment_id": 3, "event_id": "e", "issue": 141}]
        self.assertEqual(winning_claim(claims)["comment_id"], 3)
        self.assertEqual(duplicate_attempts(claims), 1)

    def test_decision_supersedes_old_choice(self):
        ds = [{"decision_id": "d1", "effective_at": "2026-12-22T00:00:00+07:00"},
              {"decision_id": "d2", "supersedes": "d1",
               "effective_at": "2026-12-22T01:00:00+07:00"}]
        self.assertEqual(latest_decision(ds, "2026-12-22T02:00:00+07:00")["decision_id"], "d2")

    def test_watchdog_ack_and_silence_dedupe(self):
        ev = [{"event_id": "e1", "assigned_s": 0, "ack_s": None, "last_trace_s": None}]
        seen = set()
        a1 = watchdog_alerts(ev, 200, seen)
        a2 = watchdog_alerts(ev, 210, seen)
        self.assertEqual({a["kind"] for a in a1}, {"ack_overdue", "silent_unknown"})
        self.assertEqual(a2, [])

    def test_forgotten_bell_still_silent(self):
        ev = [{"event_id": "e2", "assigned_s": 0, "ack_s": 10, "last_trace_s": 10}]
        kinds = {a["kind"] for a in watchdog_alerts(ev, 200, set())}
        self.assertEqual(kinds, {"silent_unknown"})

    def test_latency_unknown_before_destination(self):
        seg = latency_segments({"push": 0, "destination": 480, "ack": 498})
        self.assertEqual(seg["push->webhook_ingress"], "unknown")
        self.assertEqual(seg["destination->model_start"], "unknown")


if __name__ == "__main__":
    unittest.main()
