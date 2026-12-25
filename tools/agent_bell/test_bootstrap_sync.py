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

HELPER = b"# canonical agent_bell v1.4.2\n"
WATCHDOG = b"# canonical watchdog\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_fetch(files, manifest_files=None, fail=(), corrupt=()):
    manifest = {"version": "1.4.2", "files": manifest_files or [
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
        self.assertEqual(os.listdir(self.dir), ["agent_bell.py"])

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


if __name__ == "__main__":
    unittest.main()
