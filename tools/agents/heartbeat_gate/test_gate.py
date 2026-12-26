import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from gate import validate_heartbeat

BELLS = {"abc", "def"}
GOOD = {"event_id": "e", "role": "platform", "progress": "a b c",
        "bell_sha": "abc", "timestamp": 1000}


def check(h=GOOD, ev="e", ro="platform", bs=BELLS, seen=frozenset(), now=1100):
    return validate_heartbeat(h, ev, ro, bs,
                              seen_fingerprints=seen, now=now)


class T(unittest.TestCase):
    def assertBad(self, result):
        self.assertFalse(result["valid"])
        self.assertFalse(result["reset"])
        self.assertEqual(result["ping_within_s"], 120)

    def test_valid_and_boundary(self):
        self.assertTrue(check()["valid"])
        self.assertTrue(check(now=1300)["valid"])  # age exactly 300
        self.assertTrue(check({**GOOD, "ttl_deadline": 2000,
                               "lease_expires_at": 2000})["valid"])
        changed = {**GOOD, "progress": "d e f", "bell_sha": "def"}
        fp = check()["fingerprint"]
        self.assertTrue(check(changed, seen={fp})["valid"])

    def test_f1_strict(self):
        for h, ev, ro, bs in [
                ({}, "e", "platform", BELLS), (GOOD, None, "platform", BELLS),
                (GOOD, "e", None, BELLS),
                ({**GOOD, "bell_sha": ["abc"]}, "e", "platform", BELLS),
                ({**GOOD, "bell_sha": True}, "e", "platform", {1}),
                (GOOD, "e", "platform", 123), (GOOD, "e", "platform", "abc"),
                ({**GOOD, "event_id": 1}, True, "platform", BELLS),
                ({**GOOD, "progress": "a a a"}, "e", "platform", BELLS),
                ({**GOOD, "replay": True}, "e", "platform", BELLS)]:
            self.assertBad(check(h, ev, ro, bs))

    def test_freshness_mandatory_and_finite(self):
        # Missing now/seen must not bypass freshness or replay.
        self.assertBad(validate_heartbeat(GOOD, "e", "platform", BELLS,
                                          seen_fingerprints=set()))
        self.assertBad(validate_heartbeat(GOOD, "e", "platform", BELLS,
                                          now=1100))
        self.assertBad(validate_heartbeat(
            {**GOOD, "timestamp": 1577836800}, "e", "platform", BELLS,
            seen_fingerprints=set()))  # 2020 heartbeat, no now
        for bad_ts in (math.nan, math.inf, -math.inf, -1, True, "1000",
                       None, 10 ** 5000):
            self.assertBad(check({**GOOD, "timestamp": bad_ts}))
        for bad_now in (math.nan, math.inf, -math.inf, -1, True, "1100",
                        10 ** 5000):
            self.assertBad(check(now=bad_now))
        self.assertBad(check(now=1301))       # expired 301s
        self.assertBad(check(now=999))        # future timestamp
        no_ts = {k: v for k, v in GOOD.items() if k != "timestamp"}
        self.assertBad(check(no_ts))

    def test_seen_corrupt_and_replay(self):
        fp = check()["fingerprint"]
        self.assertBad(check(seen={fp}))                    # exact replay
        self.assertBad(check(seen=[list(fp)]))              # list form
        for corrupt in (123, "abc", {"fp": 1}, {123}, {"abc"},
                        {("e", "platform")},
                        {("e", "platform", "a b c", 123)},
                        [("e", "platform", "a b c", None)], b"abc"):
            self.assertBad(check(seen=corrupt))

    def test_ttl_lease_and_unchanged_progress(self):
        for field in ("ttl_deadline", "lease_expires_at", "ttl"):
            self.assertBad(check({**GOOD, field: 1099}))    # past
            self.assertBad(check({**GOOD, field: 1100}))    # at expiry
            for corrupt in (math.nan, math.inf, -5, True, "2000", None):
                self.assertBad(check({**GOOD, field: corrupt}))
        fp = check()["fingerprint"]  # bell abc, progress "a b c"
        fresh_bell = {**GOOD, "bell_sha": "def"}
        self.assertBad(check(fresh_bell, seen={fp}))        # unchanged
        other_event = ("other", "platform", "a b c", "abc")
        self.assertTrue(check(fresh_bell, seen={other_event})["valid"])


if __name__ == "__main__":
    unittest.main()
