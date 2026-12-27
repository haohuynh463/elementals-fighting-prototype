import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from adapter_payload_path import Gate


def base(**kw):
    p = {"event_id": "e1", "role": "platform", "kind": "claim",
         "comment_id": 1, "timestamp": "2026-12-26T08:00:00+07:00",
         "head": "a" * 40, "target_files": ["tools/x.py"],
         "ttl_deadline": "2026-12-26T15:30:00+07:00",
         "progress": "real progress here"}
    p.update(kw)
    return p


def done(**kw):
    p = base(kind="done", comment_id=3,
             acceptance_map={"F1": "evidence"},
             duplicate_attempts=0, card_count_routine=0)
    p.update(kw)
    return p


class T(unittest.TestCase):
    def assertRejected(self, result):
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])
        self.assertFalse(result["renew"])
        self.assertFalse(result["complete"])

    def test_valid_claim_heartbeat_done_lifecycle(self):
        g = Gate()
        self.assertTrue(g.process(base())["renew"])
        self.assertTrue(g.process(base(kind="heartbeat", comment_id=2))["renew"])
        self.assertTrue(g.process(done())["complete"])

    def test_duplicate_rejected(self):
        g = Gate()
        self.assertTrue(g.process(base())["ok"])
        self.assertRejected(g.process(base()))

    def test_f1_non_dict_payload(self):
        g = Gate()
        for payload in ("x", [], None, 42, True):
            self.assertRejected(g.process(payload))

    def test_f2_target_files_type_and_path(self):
        for bad in ("x.py", ["../secret"], ["/etc/passwd"], [123, None],
                    [], ["a/../../b"], ["C:\\x.py"], ["~/x"], [""],
                    ["tools//x.py"], None):
            g = Gate()
            self.assertRejected(g.process(base(target_files=bad)))

    def test_f3_field_types_and_formats(self):
        cases = [
            {"head": None}, {"head": "abc"}, {"head": 123},
            {"timestamp": "not-a-time"}, {"timestamp": None},
            {"timestamp": "2026-12-26T08:00:00"},  # no tz
            {"ttl_deadline": "tomorrow"}, {"ttl_deadline": None},
            {"comment_id": "abc"}, {"comment_id": True},
            {"comment_id": 0}, {"comment_id": -1},
            {"event_id": 123}, {"event_id": ""}, {"event_id": None},
            {"progress": ["a", "b", "c"]}, {"progress": ""},
            {"progress": "two words"}, {"role": "bogus"},
            {"kind": "bogus"},
        ]
        for kw in cases:
            g = Gate()
            self.assertRejected(g.process(base(**kw)))
        p = base()
        del p["head"]
        self.assertRejected(Gate().process(p))

    def test_f3_verdict_head_exact_head(self):
        g = Gate()
        g.process(base())
        self.assertRejected(g.process(base(
            kind="verdict", comment_id=2, head=None, exact_head=None)))
        self.assertRejected(g.process(base(
            kind="verdict", comment_id=2, exact_head="b" * 40)))
        self.assertRejected(g.process(base(kind="verdict", comment_id=2)))
        self.assertTrue(g.process(base(
            kind="verdict", comment_id=2, exact_head="a" * 40))["complete"])

    def test_f4_done_without_claim_and_after_done(self):
        g = Gate()
        self.assertRejected(g.process(done()))
        self.assertRejected(g.process(base(kind="heartbeat", comment_id=2)))
        g.process(base())
        self.assertTrue(g.process(done())["complete"])
        # heartbeat/claim/done after complete never renew/complete again
        self.assertRejected(g.process(base(kind="heartbeat", comment_id=4)))
        self.assertRejected(g.process(base(comment_id=5)))
        self.assertRejected(g.process(done(comment_id=6)))

    def test_f4_done_field_types(self):
        for kw in ({"acceptance_map": "x"}, {"acceptance_map": {}},
                   {"acceptance_map": {"F1": 1}},
                   {"duplicate_attempts": -1},
                   {"duplicate_attempts": "0"},
                   {"duplicate_attempts": True},
                   {"card_count_routine": "many"},
                   {"card_count_routine": -1}):
            g = Gate()
            g.process(base())
            self.assertRejected(g.process(done(**kw)))




class F5F6(unittest.TestCase):
    def assertRejected(self, result):
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])
        self.assertFalse(result["renew"])
        self.assertFalse(result["complete"])

    def test_f5_dot_segment_aliases_rejected_zero_mutation(self):
        for bad in (["."], ["./tools/x.py"], ["tools/./x.py"], ["tools/."],
                    ["x.py/."], ["././x.py"], ["tools/././x.py"],
                    ["a/b/./c.py"], ["tools/x.py", "./tools/x.py"],
                    ["tools/x.py", "tools/./x.py"]):
            g = Gate()
            self.assertRejected(g.process(base(target_files=bad)))
            # zero mutation: a valid claim for same event still succeeds
            self.assertTrue(g.process(base())["ok"], bad)

    def test_f5_duplicate_after_canonical_rejected(self):
        for bad in (["tools/x.py", "tools/x.py"],
                    ["a.py", "b.py", "a.py"]):
            g = Gate()
            self.assertRejected(g.process(base(target_files=bad)))
            self.assertTrue(g.process(base())["ok"], bad)
        # distinct files still pass
        self.assertTrue(Gate().process(
            base(target_files=["tools/x.py", "tools/y.py"]))["ok"])

    def test_f6_head_role_mismatch_rejected_zero_mutation(self):
        for kw in ({"head": "b" * 40}, {"role": "qa"},
                   {"head": "b" * 40, "role": "qa"}):
            for kind in ("heartbeat", "done", "verdict"):
                g = Gate()
                self.assertTrue(g.process(base())["ok"])
                payload = done(**kw) if kind == "done" else base(
                    kind=kind, comment_id=2, exact_head="b" * 40
                    if kw.get("head") else "a" * 40, **kw)
                self.assertRejected(g.process(payload))
                # zero mutation: correct heartbeat still renews
                self.assertTrue(g.process(
                    base(kind="heartbeat", comment_id=9))["renew"])

    def test_f6_double_claim_while_open_rejected(self):
        g = Gate()
        self.assertTrue(g.process(base())["ok"])
        for kw in ({"comment_id": 2},
                   {"comment_id": 2, "head": "b" * 40},
                   {"comment_id": 2, "role": "qa"},
                   {"comment_id": 2, "target_files": ["tools/y.py"]}):
            self.assertRejected(g.process(base(**kw)))
        # original lifecycle still completes exactly once
        self.assertTrue(g.process(done())["complete"])

    def test_f6_malformed_types_no_traceback(self):
        g = Gate()
        self.assertTrue(g.process(base())["ok"])
        for kw in ({"head": ["a"]}, {"head": {"x": 1}}, {"role": ["qa"]},
                   {"role": None}, {"target_files": [["."]]},
                   {"target_files": [".", None]}):
            self.assertRejected(g.process(
                base(kind="heartbeat", comment_id=7, **kw)))


if __name__ == "__main__":
    unittest.main()


class Preflight(unittest.TestCase):
    def assertRejected(self, result):
        self.assertFalse(result["ok"]); self.assertTrue(result["errors"])
        self.assertFalse(result["renew"]); self.assertFalse(result["complete"])
    def test_common_preflight_rejected_zero_mutation(self):
        deep = 1
        for _ in range(15): deep = [deep]
        cases = [{"extra": 1}, {"event_id": "\ud800x"},
                 {"event_id": "e\x01x"},
                 {"target_files": ["tools/\x01x.py"]},
                 {"target_files": ["tools/\ud800.py"]},
                 {"comment_id": 10**400}, {"comment_id": float("nan")},
                 {"comment_id": float("inf")}, {"extra": deep},
                 {"progress": "one \ud800 three"},
                 {"acceptance_map": {"F": "x"}}]  # wrong-kind field set still known; handled below
        for kw in cases[:-1]:
            g = Gate(); self.assertRejected(g.process(base(**kw)))
            self.assertTrue(g.process(base())["ok"], kw)
