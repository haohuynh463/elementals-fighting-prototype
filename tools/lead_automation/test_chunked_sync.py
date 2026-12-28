#!/usr/bin/env python3
import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chunked_sync as cs


def pieces(data, manifest):
    return {c["index"]: data[c["offset"]:c["offset"] + c["length"]]
            for c in manifest["chunks"]}


class ChunkedSyncTests(unittest.TestCase):
    def test_roundtrip_large_over_133k(self):
        data = (b"lead-automation-exact-bytes\n" * 6000)[:140000]
        self.assertGreater(len(data), 133354)
        manifest = cs.make_manifest(data, chunk_size=16384)
        shuffled = list(pieces(data, manifest).items())[::-1]
        self.assertEqual(cs.assemble(manifest, shuffled), data)

    def test_missing_chunk_fail_closed(self):
        data = b"x" * 5000
        manifest = cs.make_manifest(data, chunk_size=1000)
        got = pieces(data, manifest)
        del got[2]
        with self.assertRaises(cs.ChunkedSyncError):
            cs.assemble(manifest, got)

    def test_duplicate_chunk_fail_closed(self):
        data = b"x" * 3000
        manifest = cs.make_manifest(data, chunk_size=1000)
        items = list(pieces(data, manifest).items())
        items.append(items[0])
        with self.assertRaises(cs.ChunkedSyncError):
            cs.assemble(manifest, items)

    def test_corrupt_chunk_hash_fail_closed(self):
        data = b"y" * 3000
        manifest = cs.make_manifest(data, chunk_size=1000)
        got = pieces(data, manifest)
        got[1] = b"z" * 1000
        with self.assertRaises(cs.ChunkedSyncError):
            cs.assemble(manifest, got)

    def test_wrong_length_and_extra_chunk(self):
        data = b"y" * 2000
        manifest = cs.make_manifest(data, chunk_size=1000)
        got = pieces(data, manifest)
        got[0] = b"y" * 999
        with self.assertRaises(cs.ChunkedSyncError):
            cs.assemble(manifest, got)
        got = pieces(data, manifest)
        got[9] = b"y" * 1000
        with self.assertRaises(cs.ChunkedSyncError):
            cs.assemble(manifest, got)

    def test_preview_rejected(self):
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview({"successful": True,
                               "data_preview": {"content": "abc..."}})
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview({"content": {"content": "A" * 100 + "..."}})
        cs.reject_preview({"content": {"size": 133354}})  # no raise

    def test_preview_cyclic_fail_closed(self):
        cyclic_dict = {}
        cyclic_dict["self"] = cyclic_dict
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(cyclic_dict)
        cyclic_list = []
        cyclic_list.append(cyclic_list)
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(cyclic_list)
        left, right = {}, []
        left["right"] = right
        right.append(left)  # mutual cycle
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(left)
        # Cyclic manifest through assemble: same fail-closed error.
        manifest = cs.make_manifest(b"x" * 10, chunk_size=10)
        manifest["note"] = manifest
        with self.assertRaises(cs.ChunkedSyncError):
            cs.assemble(manifest, {0: b"x" * 10})

    def test_preview_deep_and_wide_fail_closed(self):
        deep = current = []
        for _ in range(5000):
            nxt = []
            current.append(nxt)
            current = nxt
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(deep)
        deep_dict = current = {}
        for _ in range(5000):
            nxt = {}
            current["n"] = nxt
            current = nxt
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(deep_dict)
        manifest = cs.make_manifest(b"x" * 10, chunk_size=10)
        manifest["note"] = deep
        with self.assertRaises(cs.ChunkedSyncError):
            cs.assemble(manifest, {0: b"x" * 10})
        wide = list(range(cs.MAX_PREVIEW_NODES + 1))
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(wide)

    def test_preview_marker_deep_and_valid_nested(self):
        nested = {"a": [{"b": ({"data_preview": "x"},)}]}
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(nested)
        truncated = {"a": ["x" * 100 + "..."]}
        with self.assertRaises(cs.ChunkedSyncError):
            cs.reject_preview(truncated)
        # Valid nested within bounds, incl. shared acyclic substructure.
        shared = {"size": 133354}
        cs.reject_preview({"a": [shared, {"b": shared}], "c": (1, "ok")})
        at_bound = current = []
        for _ in range(cs.MAX_PREVIEW_DEPTH - 1):
            nxt = []
            current.append(nxt)
            current = nxt
        cs.reject_preview(at_bound)  # no raise

    def test_verify_exact(self):
        data = b"exact"
        digest = hashlib.sha256(data).hexdigest()
        self.assertEqual(cs.verify_exact(data, 5, digest), data)
        with self.assertRaises(cs.ChunkedSyncError):
            cs.verify_exact(data, 6, digest)
        with self.assertRaises(cs.ChunkedSyncError):
            cs.verify_exact(data, 5, "0" * 64)
        with self.assertRaises(cs.ChunkedSyncError):
            cs.verify_exact(data, True, digest)

    def test_session_resume_and_retry_bound(self):
        data = b"r" * 3000
        manifest = cs.make_manifest(data, chunk_size=1000)
        session = cs.SyncSession(manifest, max_retries=2)
        got = pieces(data, manifest)
        self.assertEqual(session.record(0, got[0]), [1, 2])
        for _ in range(3):
            with self.assertRaises(cs.ChunkedSyncError):
                session.record(1, b"bad" * 334)
        with self.assertRaises(cs.ChunkedSyncError):
            session.record(1, got[1])  # retry bound exceeded
        with self.assertRaises(cs.ChunkedSyncError):
            session.finish()

    def test_session_finish(self):
        data = b"s" * 2500
        manifest = cs.make_manifest(data, chunk_size=1000)
        session = cs.SyncSession(manifest)
        for index, piece in pieces(data, manifest).items():
            session.record(index, piece)
        self.assertEqual(session.finish(), data)
        self.assertIn('"received": [0, 1, 2]', session.state_json())

    def test_plan_bound(self):
        with self.assertRaises(cs.ChunkedSyncError):
            cs.plan_chunks(10_000_000, chunk_size=100)
        self.assertEqual(cs.plan_chunks(0), [])

    def test_recovery_2247_2248(self):
        self.assertEqual(cs.recovery_next_seq(2247, 2248, True), 2249)
        self.assertEqual(cs.recovery_next_seq(2249, 2249, False), 2250)
        with self.assertRaises(cs.ChunkedSyncError):
            cs.recovery_next_seq(2247, 2248, False)  # unproven gap
        with self.assertRaises(cs.ChunkedSyncError):
            cs.recovery_next_seq(2247, 2250, True)  # gap > 1
        with self.assertRaises(cs.ChunkedSyncError):
            cs.recovery_next_seq(2248, 2247, True)  # checkpoint behind
        with self.assertRaises(cs.ChunkedSyncError):
            cs.recovery_next_seq(True, 2248, True)  # bool is not int

    def test_coordinator_contract(self):
        good = {name: (lambda: None)
                for name in cs.REQUIRED_COORDINATOR_CALLABLES}
        self.assertEqual(cs.validate_coordinator_contract(good),
                         list(cs.REQUIRED_COORDINATOR_CALLABLES))
        with self.assertRaises(cs.ChunkedSyncError):
            cs.validate_coordinator_contract({"assign": lambda: None})
        with self.assertRaises(cs.ChunkedSyncError):
            cs.validate_coordinator_contract(
                {**good, "emit_token": "f"})


if __name__ == "__main__":
    unittest.main()
