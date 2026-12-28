import json, os, sys, tempfile, threading, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coordinator import Coordinator, CoordinatorError
import chunked_sync

class T(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "registry.json")
        self.c = Coordinator(self.path)
    def assign(self, ev="ev-1", role="flex", issue=315, pub=2247, **kw):
        return self.c.assign(event_id=ev, role=role, issue=issue,
                             published_seq=pub, **kw)
    def test_contract(self):
        self.assertEqual(chunked_sync.validate_coordinator_contract(self.c),
                         list(chunked_sync.REQUIRED_COORDINATOR_CALLABLES))
    def test_assign_publish_token(self):
        r = self.assign(); self.assertEqual(r["seq"], 2248)
        t = self.c.emit_token(role="flex", event_id="ev-1")
        self.assertEqual(t["token"], 2248)
        self.assertTrue(self.c.emit_token(role="flex", event_id="ev-1")["idempotent"])
        p = self.c.publish_status(event_id="ev-1")
        self.assertEqual(p["seq"], 2248)
        self.assertTrue(self.c.publish_status(event_id="ev-1")["idempotent"])
        self.assertEqual(self.c.registry_checkpoint()["published_seq"], 2248)
    def test_crash_reserve_recovery_2247_2248(self):
        self.assign()  # reserve 2248, crash before publish
        c2 = Coordinator(self.path)  # restart
        r = c2.assign(event_id="ev-2", role="platform", issue=315, published_seq=2247)
        self.assertEqual(r["seq"], 2249); self.assertEqual(r["recovered_gap"], [2248])
        r2 = c2.assign(event_id="ev-3", role="qa", issue=315, published_seq=2247)
        self.assertEqual(r2["seq"], 2250)
    def test_idempotent_and_conflict(self):
        self.assign(); self.assertTrue(self.assign()["idempotent"])
        with self.assertRaises(CoordinatorError): self.assign(role="qa")
    def test_legacy_inbox_zero_write(self):
        for issue in (141, 259):
            with self.assertRaises(CoordinatorError): self.assign(issue=issue)
        self.assertFalse(os.path.exists(self.path))
    def test_corrupt_fail_closed(self):
        self.assign()
        raw = open(self.path, "rb").read()
        for bad in (raw[:20], b"{}", b'{"state":{},"state":{},"sha256":"x"}',
                    raw.replace(b"2248", b"2249")):
            open(self.path, "wb").write(bad)
            with self.assertRaises(CoordinatorError):
                Coordinator(self.path).registry_checkpoint()
            self.assertEqual(open(self.path, "rb").read(), bad)
    def test_unproven_gap(self):
        import coordinator as m
        state = m._empty_state(); state["checkpoint_seq"] = 2248
        state["published_seq"] = 2247
        doc = {"state": state, "sha256": m._checksum(state)}
        open(self.path, "wb").write(m._canonical(doc))
        with self.assertRaises(CoordinatorError):
            self.c.assign(event_id="ev-x", role="qa", issue=315, published_seq=2247)
    def test_strict_types(self):
        for kw in (dict(pub=True), dict(pub=2247.0), dict(pub="2247"),
                   dict(issue=True), dict(role="nope"), dict(ev="bad id")):
            with self.assertRaises(CoordinatorError): self.assign(**kw)
    def test_concurrent_one_seq_each(self):
        results = []
        def work(i):
            results.append(Coordinator(self.path).assign(
                event_id=f"ev-{i}", role="platform", issue=315, published_seq=0)["seq"])
        ts = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(sorted(results), list(range(1, 9)))
    def test_rotate_stale(self):
        r = self.c.rotate_inbox(successor_issue=400, generation=2)
        self.assertEqual(r["issue"], 400)
        self.assertTrue(self.c.rotate_inbox(successor_issue=400, generation=2)["idempotent"])
        with self.assertRaises(CoordinatorError):
            self.c.rotate_inbox(successor_issue=401, generation=2)
        with self.assertRaises(CoordinatorError):
            self.c.rotate_inbox(successor_issue=402, generation=1)
        with self.assertRaises(CoordinatorError):
            self.assign(inbox_generation=1)
    def test_token_unassigned(self):
        with self.assertRaises(CoordinatorError):
            self.c.emit_token(role="flex", event_id="nope")
    def test_atomic_no_tmp_left(self):
        self.assign()
        self.assertEqual([f for f in os.listdir(self.dir) if f.endswith(".tmp")], [])

if __name__ == "__main__":
    unittest.main()
