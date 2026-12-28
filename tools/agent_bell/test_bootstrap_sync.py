#!/usr/bin/env python3
"""Fault-injection tests for bootstrap_sync (#141 heartbeat-bypass sync)."""

import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bootstrap_sync as bs  # noqa: E402

HELPER = b"# canonical agent_bell v1.4.4\n"
WATCHDOG = b"# canonical watchdog\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_fetch(files, manifest_files=None, fail=(), corrupt=()):
    manifest = {"version": "1.4.4", "files": manifest_files or [
        {"repo_path": "tools/agent_bell/agent_bell.py",
         "local_name": "agent_bell.py", "sha256": sha(HELPER)},
        {"repo_path": "tools/lead_automation/watchdog.py",
         "local_name": "watchdog.py", "sha256": sha(WATCHDOG),
         "lead_only": True},
    ]}

    def fetch(path):
        if path in fail:
            raise OSError("simulated fetch failure")
        if path == bs.MANIFEST_REPO_PATH:
            return json.dumps(manifest).encode()
        data = files[path]
        return data + b"corrupt" if path in corrupt else data

    return fetch


FILES = {"tools/agent_bell/agent_bell.py": HELPER,
         "tools/lead_automation/watchdog.py": WATCHDOG}


class BootstrapSyncTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, name, data):
        with open(os.path.join(self.dir, name), "wb") as fh:
            fh.write(data)

    def read(self, name):
        with open(os.path.join(self.dir, name), "rb") as fh:
            return fh.read()

    def test_match_is_verified_no_write(self):
        self.write("agent_bell.py", HELPER)
        report = bs.sync(self.dir, "platform", fetch=make_fetch(FILES))
        self.assertEqual(report["result"], "verified")
        self.assertEqual(report["card_count"], 1)
        self.assertEqual(sorted(os.listdir(self.dir)),
                         [bs.AUDIT_NAME, bs.STATE_NAME, "agent_bell.py"])

    def test_mismatch_syncs_with_backup(self):
        self.write("agent_bell.py", b"# stale v1.4.1\n")
        report = bs.sync(self.dir, "qa", fetch=make_fetch(FILES))
        self.assertEqual(report["result"], "synced")
        self.assertEqual(self.read("agent_bell.py"), HELPER)
        backups = [n for n in os.listdir(self.dir) if ".bak-" in n]
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.read(backups[0]), b"# stale v1.4.1\n")

    def test_missing_file_is_installed(self):
        report = bs.sync(self.dir, "content", fetch=make_fetch(FILES))
        self.assertEqual(report["result"], "synced")
        self.assertEqual(self.read("agent_bell.py"), HELPER)

    def test_check_only_mismatch_blocks_and_writes_nothing(self):
        self.write("agent_bell.py", b"# stale\n")
        with self.assertRaises(bs.BootstrapBlocked):
            bs.sync(self.dir, "gameplay", fetch=make_fetch(FILES),
                    check_only=True)
        self.assertEqual(self.read("agent_bell.py"), b"# stale\n")

    def test_corrupt_download_refused_no_overwrite(self):
        self.write("agent_bell.py", b"# stale but intact\n")
        fetch = make_fetch(FILES, corrupt={"tools/agent_bell/agent_bell.py"})
        with self.assertRaises(bs.BootstrapBlocked):
            bs.sync(self.dir, "presentation", fetch=fetch)
        self.assertEqual(self.read("agent_bell.py"), b"# stale but intact\n")

    def test_fetch_failure_blocks_no_partial_write(self):
        # Lead syncs helper+watchdog; watchdog fetch fails after the helper
        # download verified -> two-phase rule: helper must NOT be written.
        self.write("agent_bell.py", b"# stale\n")
        self.write("watchdog.py", b"# stale watchdog\n")
        fetch = make_fetch(FILES, fail={"tools/lead_automation/watchdog.py"})
        with self.assertRaises(bs.BootstrapBlocked):
            bs.sync(self.dir, "lead", fetch=fetch)
        self.assertEqual(self.read("agent_bell.py"), b"# stale\n")
        self.assertEqual(self.read("watchdog.py"), b"# stale watchdog\n")

    def test_lead_includes_watchdog_worker_does_not(self):
        report = bs.sync(self.dir, "lead", fetch=make_fetch(FILES))
        self.assertEqual({f["local_name"] for f in report["files"]},
                         {"agent_bell.py", "watchdog.py"})
        other = tempfile.mkdtemp()
        report = bs.sync(other, "platform", fetch=make_fetch(FILES))
        self.assertEqual({f["local_name"] for f in report["files"]},
                         {"agent_bell.py"})

    def test_manifest_fetch_failure_blocks(self):
        fetch = make_fetch(FILES, fail={bs.MANIFEST_REPO_PATH})
        with self.assertRaises(bs.BootstrapBlocked):
            bs.sync(self.dir, "platform", fetch=fetch)

    def test_unknown_role_blocks(self):
        with self.assertRaises(bs.BootstrapBlocked):
            bs.sync(self.dir, "nobody", fetch=make_fetch(FILES))

    def test_flex_role_is_valid_worker_without_watchdog(self):
        # Flex (Worker Da Nhiem, Issue #315) is a worker role: it syncs
        # the helper like the other workers and never gets the
        # lead_only watchdog.
        self.assertIn("flex", bs.ROLES)
        report = bs.sync(self.dir, "flex", fetch=make_fetch(FILES))
        self.assertEqual(report["result"], "synced")
        self.assertEqual({f["local_name"] for f in report["files"]},
                         {"agent_bell.py"})
        self.assertEqual(self.read("agent_bell.py"), HELPER)

    def test_existing_roles_unchanged(self):
        self.assertEqual(
            bs.ROLES,
            ("gameplay", "presentation", "platform", "qa", "content",
             "lead", "flex"))


def counting_fetch(files, **kw):
    inner = make_fetch(files, **kw)
    calls = []

    def fetch(path):
        calls.append(path)
        return inner(path)

    fetch.calls = calls
    return fetch


class ApprovalCardGuardTest(unittest.TestCase):
    """A1-A3 fault injection: parallel dedupe, already-verified
    refusal, one-card budget (Issue #141 approval-card guard)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, name, data):
        with open(os.path.join(self.dir, name), "wb") as fh:
            fh.write(data)

    def read(self, name):
        with open(os.path.join(self.dir, name), "rb") as fh:
            return fh.read()

    def audit_events(self):
        with open(os.path.join(self.dir, bs.AUDIT_NAME),
                  encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def test_parallel_run_deduped_no_fetch_no_card(self):
        # A1: a fresh lock = parallel run owns the sync; the second
        # run must exit deterministically before any fetch/write.
        self.write(bs.LOCK_NAME, b'{"token": "other-run"}')
        fetch = counting_fetch(FILES)
        with self.assertRaises(bs.BootstrapBlocked) as ctx:
            bs.sync(self.dir, "presentation", fetch=fetch)
        self.assertIn("duplicate_run_in_progress", str(ctx.exception))
        self.assertEqual(fetch.calls, [])
        self.assertFalse(os.path.exists(
            os.path.join(self.dir, "agent_bell.py")))
        events = self.audit_events()
        self.assertEqual(events[-1]["event"], "duplicate_run_refused")
        self.assertEqual(events[-1]["card_count"], 0)

    def test_stale_lock_reclaimed(self):
        self.write(bs.LOCK_NAME, b'{"token": "dead-run"}')
        old = os.path.getmtime(os.path.join(self.dir, bs.LOCK_NAME))
        stale = old - bs.LOCK_TTL_SECONDS - 60
        os.utime(os.path.join(self.dir, bs.LOCK_NAME), (stale, stale))
        report = bs.sync(self.dir, "presentation",
                         fetch=make_fetch(FILES))
        self.assertEqual(report["result"], "synced")
        self.assertFalse(os.path.exists(
            os.path.join(self.dir, bs.LOCK_NAME)))

    def test_already_verified_refuses_repeat_check_and_apply(self):
        # A2: deployed v1.4.4 checksum matches recorded canonical
        # state -> repeat check-only AND apply refused at source with
        # local evidence, zero fetch (no privileged re-run, no card).
        first = bs.sync(self.dir, "presentation",
                        fetch=make_fetch(FILES))
        self.assertEqual(first["result"], "synced")
        self.assertEqual(first["version"], "1.4.4")
        for check_only in (True, False):
            fetch = counting_fetch(FILES)
            report = bs.sync(self.dir, "presentation", fetch=fetch,
                             check_only=check_only)
            self.assertEqual(report["result"], "already_verified")
            self.assertEqual(report["version"], "1.4.4")
            self.assertEqual(report["card_count"], 1)
            self.assertEqual(fetch.calls, [])
            self.assertEqual(report["files"][0]["local_sha256_before"],
                             sha(HELPER))
        events = [e["event"] for e in self.audit_events()]
        self.assertEqual(events.count("already_verified_refused_rerun"), 2)
        self.assertEqual(events.count("card_consumed"), 1)

    def test_second_card_in_batch_blocked(self):
        # A3: --force re-run would need a second card -> BLOCKED,
        # audit records card_count, nothing fetched.
        bs.sync(self.dir, "presentation", fetch=make_fetch(FILES))
        fetch = counting_fetch(FILES)
        with self.assertRaises(bs.BootstrapBlocked) as ctx:
            bs.sync(self.dir, "presentation", fetch=fetch, force=True)
        self.assertIn("card_budget_exceeded", str(ctx.exception))
        self.assertIn("card_count=1", str(ctx.exception))
        self.assertEqual(fetch.calls, [])
        events = self.audit_events()
        self.assertEqual(events[-1]["event"], "card_budget_exceeded")
        self.assertEqual(events[-1]["card_count"], 1)

    def test_drifted_deployed_file_needs_new_batch(self):
        # Local bytes drift after verified state: not refused as
        # already_verified, but repair is a second card in the batch
        # -> BLOCKED until a Lead-assigned new batch is announced.
        bs.sync(self.dir, "presentation", fetch=make_fetch(FILES))
        self.write("agent_bell.py", b"# tampered\n")
        fetch = counting_fetch(FILES)
        with self.assertRaises(bs.BootstrapBlocked) as ctx:
            bs.sync(self.dir, "presentation", fetch=fetch)
        self.assertIn("card_budget_exceeded", str(ctx.exception))
        self.assertEqual(fetch.calls, [])
        self.assertEqual(self.read("agent_bell.py"), b"# tampered\n")
        report = bs.sync(self.dir, "presentation",
                         fetch=make_fetch(FILES),
                         force=True, new_batch=True)
        self.assertEqual(report["result"], "synced")
        self.assertEqual(report["card_count"], 1)
        self.assertEqual(self.read("agent_bell.py"), HELPER)

    def test_failed_attempt_consumes_the_one_card(self):
        # A blocked first attempt must not be retried into card #2.
        fetch = make_fetch(FILES, fail={bs.MANIFEST_REPO_PATH})
        with self.assertRaises(bs.BootstrapBlocked):
            bs.sync(self.dir, "presentation", fetch=fetch)
        fetch2 = counting_fetch(FILES)
        with self.assertRaises(bs.BootstrapBlocked) as ctx:
            bs.sync(self.dir, "presentation", fetch=fetch2)
        self.assertIn("card_budget_exceeded", str(ctx.exception))
        self.assertEqual(fetch2.calls, [])
        events = [e["event"] for e in self.audit_events()]
        self.assertEqual(events.count("card_consumed"), 1)

class DryRunTest(unittest.TestCase):
    """Exact-bytes deployed-sync dry-run (event 20261226-0725).

    Fault injection: 1-byte drift, missing deployed file, stale
    manifest checksum and missing canonical file must all fail
    closed with zero writes (no lock/state/audit, no overwrite).
    """

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.deployed = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "tools/agent_bell"))
        os.makedirs(os.path.join(self.root, "tools/lead_automation"))
        self._write(self.root, "tools/agent_bell/agent_bell.py", HELPER)
        self._write(self.root, "tools/lead_automation/watchdog.py",
                    WATCHDOG)
        self.manifest = {
            "main_sha": "752928cd6e239acf6878cff06bc1e93666429ebd",
            "event_id": "presentation-deployed-sync-checksum-20261226-0725",
            "entries": [
                {"repo_path": "tools/agent_bell/agent_bell.py",
                 "local_name": "agent_bell.py", "sha256": sha(HELPER),
                 "bytes": len(HELPER), "group": "helper",
                 "roles": ["presentation", "lead"]},
                {"repo_path": "tools/lead_automation/watchdog.py",
                 "local_name": "watchdog.py", "sha256": sha(WATCHDOG),
                 "bytes": len(WATCHDOG), "group": "watchdog",
                 "roles": ["lead"]},
            ]}

    def _write(self, base, name, data):
        path = os.path.join(base, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)

    def _assert_no_writes(self):
        for name in (bs.LOCK_NAME, bs.STATE_NAME, bs.AUDIT_NAME):
            self.assertFalse(
                os.path.exists(os.path.join(self.deployed, name)), name)

    def test_dry_run_match_verified_no_write_no_card(self):
        self._write(self.deployed, "agent_bell.py", HELPER)
        report = bs.dry_run(self.manifest, self.root,
                            {"presentation": self.deployed})
        self.assertEqual(report["result"], "verified")
        self.assertEqual(report["writes"], 0)
        self.assertEqual(report["network_requests"], 0)
        self.assertEqual(report["card_count"], 0)
        self.assertEqual(
            report["roles"]["presentation"]["files"][0]["status"],
            "match")
        self._assert_no_writes()

    def test_dry_run_one_byte_drift_reported_not_overwritten(self):
        drifted = HELPER[:-2] + b"X\n"
        self._write(self.deployed, "agent_bell.py", drifted)
        report = bs.dry_run(self.manifest, self.root,
                            {"presentation": self.deployed})
        self.assertEqual(report["result"], "drift")
        item = report["roles"]["presentation"]["files"][0]
        self.assertEqual(item["status"], "drift")
        self.assertEqual(item["deployed_sha256"], sha(drifted))
        with open(os.path.join(self.deployed, "agent_bell.py"),
                  "rb") as fh:
            self.assertEqual(fh.read(), drifted)
        self._assert_no_writes()

    def test_dry_run_missing_deployed_file(self):
        report = bs.dry_run(self.manifest, self.root,
                            {"presentation": self.deployed})
        self.assertEqual(report["result"], "drift")
        self.assertEqual(
            report["roles"]["presentation"]["files"][0]["status"],
            "missing")
        self._assert_no_writes()

    def test_dry_run_stale_manifest_checksum_fails_closed(self):
        self._write(self.deployed, "agent_bell.py", HELPER)
        stale = json.loads(json.dumps(self.manifest))
        stale["entries"][0]["sha256"] = sha(b"# old canonical\n")
        with self.assertRaises(bs.BootstrapBlocked) as ctx:
            bs.dry_run(stale, self.root,
                       {"presentation": self.deployed})
        self.assertIn("manifest_checksum_mismatch", str(ctx.exception))
        self._assert_no_writes()

    def test_dry_run_missing_canonical_fails_closed(self):
        os.unlink(os.path.join(
            self.root, "tools/lead_automation/watchdog.py"))
        with self.assertRaises(bs.BootstrapBlocked) as ctx:
            bs.dry_run(self.manifest, self.root,
                       {"lead": self.deployed})
        self.assertIn("canonical_missing", str(ctx.exception))
        self._assert_no_writes()

    def test_dry_run_not_accessible_role_never_verified(self):
        report = bs.dry_run(
            self.manifest, self.root,
            {"qa": os.path.join(self.deployed, "no-such-dir")})
        self.assertEqual(report["result"], "drift")
        self.assertEqual(report["roles"]["qa"]["status"],
                         "not_accessible")

    def test_canonical_manifest_hashes_match_repo_bytes(self):
        # A stale CANONICAL_MANIFEST (e.g. bootstrap_sync changed but
        # its sha256 not refreshed) must fail here, not at sync time
        # on every role's machine.
        here = os.path.dirname(os.path.abspath(__file__))
        repo_root = os.path.dirname(os.path.dirname(here))
        with open(os.path.join(here, "CANONICAL_MANIFEST.json"),
                  encoding="utf-8") as fh:
            manifest = json.load(fh)
        for entry in manifest["files"]:
            with open(os.path.join(repo_root, entry["repo_path"]),
                      "rb") as fh:
                self.assertEqual(sha(fh.read()), entry["sha256"],
                                 entry["repo_path"])


if __name__ == "__main__":
    unittest.main()
