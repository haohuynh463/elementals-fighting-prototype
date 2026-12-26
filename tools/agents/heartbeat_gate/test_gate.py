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


    def test_g1_surrogate_control_del_c1(self):
        bad_chars = ["\ud800", "\udfff", "\x00", "\x01", "\x1f",
                     "\x7f", "\x80", "\x9f"]
        for ch in bad_chars:
            # In progress, event_id, bell_sha, keys, bell set, seen.
            self.assertBad(check({**GOOD, "progress": ch + "a b c"}))
            self.assertBad(check({**GOOD, "progress": "a b c" + ch}))
            ev = "e" + ch
            self.assertBad(check({**GOOD, "event_id": ev}, ev=ev))
            bell = "abc" + ch
            self.assertBad(check({**GOOD, "bell_sha": bell},
                                 bs={bell}))
            self.assertBad(check({**GOOD, "zzz" + ch: 1}))
            self.assertBad(check(bs={"abc", "def" + ch}))
            self.assertBad(check(seen={("e", "platform",
                                        "x y z" + ch, "abc")}))
            self.assertBad(check(seen={("e" + ch, "platform",
                                        "x y z", "abc")}))
        # Clean non-ASCII progress still passes (only controls rejected).
        self.assertTrue(check({**GOOD,
                               "progress": "dang sua loi"})["valid"])

    def test_g2_unknown_deep_fence_path_alias(self):
        deep = cur = []
        for _ in range(300):
            nxt = []
            cur.append(nxt)
            cur = nxt
        for extra in ({"zzz_unknown": 1}, {"fence": 0}, {"fence": 1},
                      {"generation": 0}, {"generation": 1},
                      {"zzz": deep}, {"extra": {"a": {"b": 1}}}):
            self.assertBad(check({**GOOD, **extra}))
        # Deeply nested / wrong-typed known-field values fail closed.
        for field in ("progress", "bell_sha", "event_id", "role",
                      "timestamp", "ttl_deadline", "replay"):
            self.assertBad(check({**GOOD, field: deep}))
            self.assertBad(check({**GOOD, field: {"x": deep}}))
        for bad_replay in (0, 1, "false", [], None):
            self.assertBad(check({**GOOD, "replay": bad_replay}))
        self.assertTrue(check({**GOOD, "replay": False})["valid"])
        # Path-alias event_id / bell_sha never pass, even if the bell
        # set itself contains the alias.
        for ev in ("../e", "a/b", "a\\b", "..", ".", "a..b", " e",
                   "e ", "e f", "/e", "e/"):
            self.assertBad(check({**GOOD, "event_id": ev}, ev=ev))
        for bell in ("../abc", "abc/../abc", "a/b", "a\\b", " abc",
                     "abc ", "ab c", "ghij", ""):
            self.assertBad(check({**GOOD, "bell_sha": bell},
                                 bs={bell, "abc"}))
        self.assertBad(check(seen={("../e", "platform", "x y z",
                                    "abc")}))
        self.assertBad(check(seen={("e", "platform", "x y z",
                                    "../abc")}))
        self.assertBad(check(seen={("e", "bogus-role", "x y z",
                                    "abc")}))
        # Valid shapes still pass.
        self.assertTrue(check()["valid"])
        self.assertTrue(check(
            {**GOOD, "event_id": "presentation-fix-pr256-g1-g2-20261226-1945",
             "bell_sha": "e99ebd2fe6d9e5acddc552a02b10b02d2d6eabe2"},
            ev="presentation-fix-pr256-g1-g2-20261226-1945",
            bs={"e99ebd2fe6d9e5acddc552a02b10b02d2d6eabe2"})["valid"])


if __name__ == "__main__":
    unittest.main()
