#!/usr/bin/env python3
"""Fault-injection tests for validate_deployed_coverage (Issue #141).

Run: python3 tools/agents/deployed_coverage/test_validate_deployed_coverage.py
"""

import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from validate_deployed_coverage import REQUIRED_TOOLS, main, validate_manifest

MAIN_SHA = "ebe2e3b54aeac8e651d1cc7cd6b73a75881ea647"


def valid_manifest():
    return {
        "schema_version": 1,
        "main_sha": MAIN_SHA,
        "tools": [
            {
                "name": name,
                "canonical_path": f"tools/agents/{name}/tool.py",
                "deployed_path": f"~/workspace/deployed/{name}/tool.py",
                "sha256": hashlib.sha256(name.encode()).hexdigest(),
                "status": "covered",
            }
            for name in REQUIRED_TOOLS
        ],
    }


class ValidateManifestTest(unittest.TestCase):
    def errors(self, manifest, **kwargs):
        return validate_manifest(manifest, MAIN_SHA, **kwargs)

    def test_valid_fixture_passes(self):
        self.assertEqual(self.errors(valid_manifest()), [])

    def test_missing_tool_fails(self):
        m = valid_manifest()
        m["tools"] = [t for t in m["tools"] if t["name"] != "watchdog"]
        self.assertIn("missing_tool:watchdog", self.errors(m))

    def test_not_covered_status_fails(self):
        m = valid_manifest()
        m["tools"][2]["status"] = "not_covered"
        self.assertTrue(any(e.startswith("not_covered:watchdog") for e in self.errors(m)))

    def test_duplicate_tool_fails(self):
        m = valid_manifest()
        m["tools"].append(copy.deepcopy(m["tools"][0]))
        self.assertIn("duplicate_tool:agent_bell", self.errors(m))

    def test_unknown_extra_tool_fails(self):
        m = valid_manifest()
        extra = copy.deepcopy(m["tools"][0])
        extra["name"] = "mystery_tool"
        m["tools"].append(extra)
        self.assertIn("unknown_tool:mystery_tool", self.errors(m))

    def test_bad_sha256_format_fails(self):
        for bad in ("xyz", "a" * 63, "g" * 64, 123, True, None):
            m = valid_manifest()
            m["tools"][0]["sha256"] = bad
            self.assertIn("invalid_sha256:agent_bell", self.errors(m), repr(bad))

    def test_checksum_mismatch_against_expected_fails(self):
        m = valid_manifest()
        expected = {"agent_bell": "0" * 64}
        self.assertIn(
            "checksum_mismatch:agent_bell", self.errors(m, expected=expected)
        )

    def test_expected_match_passes_and_unknown_expected_fails(self):
        m = valid_manifest()
        good = {"agent_bell": m["tools"][0]["sha256"]}
        self.assertEqual(self.errors(m, expected=good), [])
        self.assertIn(
            "unknown_expected_tool:nope",
            self.errors(m, expected={"nope": "a" * 64}),
        )

    def test_main_stale_fails(self):
        m = valid_manifest()
        m["main_sha"] = "a" * 40
        self.assertIn("main_stale", self.errors(m))

    def test_invalid_main_sha_fails(self):
        m = valid_manifest()
        m["main_sha"] = "not-a-sha"
        self.assertIn("invalid_main_sha", self.errors(m))

    def test_missing_and_unknown_keys_fail(self):
        m = valid_manifest()
        del m["tools"][0]["deployed_path"]
        m["tools"][1]["surprise"] = 1
        m["extra_top"] = True
        del m["schema_version"]
        errs = self.errors(m)
        self.assertIn("missing_tool_key:agent_bell:deployed_path", errs)
        self.assertIn("unknown_tool_key:lead_automation:surprise", errs)
        self.assertIn("unknown_top_level_key:extra_top", errs)
        self.assertIn("missing_top_level_key:schema_version", errs)

    def test_bool_as_int_schema_version_fails(self):
        for bad in (True, 1.0, "1"):
            m = valid_manifest()
            m["schema_version"] = bad
            self.assertIn("invalid_schema_version", self.errors(m), repr(bad))
        m = valid_manifest()
        m["schema_version"] = 2
        self.assertIn("unsupported_schema_version:2", self.errors(m))

    def test_canonical_path_traversal_fails(self):
        for bad in ("../etc/passwd", "/abs/path.py", "tools//x.py", "tools\\x.py", ""):
            m = valid_manifest()
            m["tools"][0]["canonical_path"] = bad
            self.assertIn(
                "invalid_canonical_path:agent_bell", self.errors(m), repr(bad)
            )

    def test_non_object_and_non_list_fail(self):
        self.assertEqual(self.errors([1, 2]), ["manifest_not_object"])
        m = valid_manifest()
        m["tools"] = {"agent_bell": {}}
        self.assertIn("tools_not_list", self.errors(m))

    def test_check_deployed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = valid_manifest()
            for entry in m["tools"]:
                p = Path(tmp) / f"{entry['name']}.py"
                p.write_text(entry["name"], encoding="utf-8")
                entry["deployed_path"] = str(p)
                entry["sha256"] = hashlib.sha256(
                    entry["name"].encode()
                ).hexdigest()
            self.assertEqual(self.errors(m, check_deployed=True), [])
            Path(m["tools"][0]["deployed_path"]).write_text("tampered")
            self.assertIn(
                "deployed_checksum_mismatch:agent_bell",
                self.errors(m, check_deployed=True),
            )
            m["tools"][1]["deployed_path"] = str(Path(tmp) / "gone.py")
            self.assertIn(
                "deployed_file_missing:lead_automation",
                self.errors(m, check_deployed=True),
            )


class CliTest(unittest.TestCase):
    def run_cli(self, manifest_text, main_sha=MAIN_SHA):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(manifest_text, encoding="utf-8")
            return main(["--manifest", str(path), "--main-sha", main_sha])

    def test_cli_valid_exit_0(self):
        self.assertEqual(self.run_cli(json.dumps(valid_manifest())), 0)

    def test_cli_validation_error_exit_1(self):
        m = valid_manifest()
        m["tools"] = []
        self.assertEqual(self.run_cli(json.dumps(m)), 1)

    def test_cli_corrupt_json_exit_2(self):
        self.assertEqual(self.run_cli("{not json"), 2)

    def test_cli_duplicate_keys_exit_2(self):
        self.assertEqual(
            self.run_cli('{"schema_version": 1, "schema_version": 1}'), 2
        )

    def test_cli_nan_constant_exit_2(self):
        self.assertEqual(self.run_cli('{"schema_version": NaN}'), 2)

    def test_cli_missing_file_exit_2(self):
        self.assertEqual(
            main(["--manifest", "/nonexistent/m.json", "--main-sha", MAIN_SHA]), 2
        )

    def test_cli_bad_main_sha_argument_exit_2(self):
        self.assertEqual(
            self.run_cli(json.dumps(valid_manifest()), main_sha="nope"), 2
        )


class FixF1F3Tests(unittest.TestCase):
    def errors(self,m,**k): return validate_manifest(m,MAIN_SHA,**k)
    def test_same_path_and_wrong_tool(self):
        m=valid_manifest()
        for e in m["tools"]: e["canonical_path"]="tools/agents/agent_bell/tool.py"
        self.assertTrue(self.errors(m))
        m=valid_manifest(); m["tools"][0]["canonical_path"]="tools/agents/watchdog/tool.py"
        self.assertTrue(self.errors(m))
    def test_strict_format(self):
        m=valid_manifest(); m["tools"][0]["sha256"]+="\n"; self.assertTrue(self.errors(m))
        m=valid_manifest(); m["main_sha"]+="\n"; self.assertTrue(self.errors(m))
        for bad in ("~/agent_bell.py","tools/agent_bell/%2e%2e/x.py","tools/agent_bell/a b.py"):
            m=valid_manifest(); m["tools"][0]["canonical_path"]=bad; self.assertTrue(self.errors(m),bad)
    def test_deep_json_exit2(self):
        deep="["*5000+"]"*5000
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"m.json"; p.write_text(deep)
            self.assertEqual(main(["--manifest",str(p),"--main-sha",MAIN_SHA]),2)

class FixPr253F1aF1bF3Tests(unittest.TestCase):
    """QA FAIL f9b50fe: F1a substring/fake/bare, F1b alias/symlink/
    hardlink false-clean, F3 residual DEL/zero-width."""

    def errors(self, m, **k):
        return validate_manifest(m, MAIN_SHA, **k)

    def test_f1a_substring_fake_and_bare_canonical_fail(self):
        # Substring directory segment is not the tool.
        m = valid_manifest()
        for e in m["tools"]:
            if e["name"] == "watchdog":
                e["canonical_path"] = "tools/agents/agent_bell/xwatchdogx/tool.py"
        self.assertIn("invalid_canonical_path:watchdog", self.errors(m))
        # fake/<tool>.txt for every tool, and deeper .txt variants.
        for name in REQUIRED_TOOLS:
            for bad in (f"fake/{name}.txt", f"tools/fake/{name}.txt",
                        f"tools/agents/{name}.txt"):
                m = valid_manifest()
                for e in m["tools"]:
                    if e["name"] == name:
                        e["canonical_path"] = bad
                self.assertIn(
                    f"invalid_canonical_path:{name}", self.errors(m), bad
                )
        # Bare tool name, two-segment path, near-miss segment, and a
        # different tool's directory with this tool's stem all fail.
        for bad in ("agent_bell", "tools/agent_bell.py",
                    "tools/agents/agent_bell2/tool.py",
                    "tools/agents/watchdog/agent_bell.py",
                    "tools/agents/agent_bell./tool.py"):
            m = valid_manifest()
            m["tools"][0]["canonical_path"] = bad
            self.assertIn(
                "invalid_canonical_path:agent_bell", self.errors(m), bad
            )

    def test_f1a_exact_segment_or_stem_passes(self):
        # Exact directory segment (fixture shape) and exact file stem
        # under tools/ are the two accepted lockings.
        self.assertEqual(self.errors(valid_manifest()), [])
        m = valid_manifest()
        for e in m["tools"]:
            e["canonical_path"] = f"tools/agents/{e['name']}.py"
        self.assertEqual(self.errors(m), [])

    def test_f3_del_and_format_chars_in_canonical_fail(self):
        for bad_char in ("\x7f", "\u200b", "\u200d", "\ufeff",
                         "\u00ad", "\u202e", "\x85", "\u2028"):
            m = valid_manifest()
            m["tools"][0]["canonical_path"] = (
                f"tools/agent_bell/{bad_char}tool.py"
            )
            self.assertIn(
                "invalid_canonical_path:agent_bell",
                self.errors(m),
                repr(bad_char),
            )

    def _manifest_all_deployed(self, paths, content=b"same-tool-bytes"):
        m = valid_manifest()
        digest = hashlib.sha256(content).hexdigest()
        for entry, path in zip(m["tools"], paths):
            entry["deployed_path"] = str(path)
            entry["sha256"] = digest
        return m

    def test_f1b_dot_and_dotdot_aliases_same_file_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "tool.py"
            real.write_bytes(b"same-tool-bytes")
            (Path(tmp) / "sub").mkdir()
            paths = [
                real,
                Path(tmp) / "." / "tool.py",
                Path(tmp) / "sub" / ".." / "tool.py",
            ] + [Path(tmp) / "." / "sub" / ".." / "tool.py"] * 5
            errs = self.errors(
                self._manifest_all_deployed(paths), check_deployed=True
            )
            self.assertTrue(
                any(e.startswith("duplicate_deployed_file:") for e in errs),
                errs,
            )

    def test_f1b_symlinks_same_file_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "tool.py"
            real.write_bytes(b"same-tool-bytes")
            paths = [real]
            try:
                for i in range(7):
                    link = Path(tmp) / f"link{i}.py"
                    link.symlink_to(real)
                    paths.append(link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            errs = self.errors(
                self._manifest_all_deployed(paths), check_deployed=True
            )
            self.assertTrue(
                any(e.startswith("duplicate_deployed_file:") for e in errs),
                errs,
            )

    def test_f1b_hardlinks_same_inode_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "tool.py"
            real.write_bytes(b"same-tool-bytes")
            paths = [real]
            try:
                for i in range(7):
                    link = Path(tmp) / f"hard{i}.py"
                    os.link(real, link)
                    paths.append(link)
            except OSError:
                self.skipTest("hardlinks unavailable")
            errs = self.errors(
                self._manifest_all_deployed(paths), check_deployed=True
            )
            self.assertTrue(
                any(e.startswith("duplicate_deployed_file:") for e in errs),
                errs,
            )

    def test_f1b_distinct_files_via_alias_dirs_still_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "sub").mkdir()
            m = valid_manifest()
            for entry in m["tools"]:
                real = Path(tmp) / f"{entry['name']}.py"
                real.write_text(entry["name"], encoding="utf-8")
                entry["deployed_path"] = str(
                    Path(tmp) / "sub" / ".." / f"{entry['name']}.py"
                )
                entry["sha256"] = hashlib.sha256(
                    entry["name"].encode()
                ).hexdigest()
            self.assertEqual(self.errors(m, check_deployed=True), [])


class ExpectedNonObject(unittest.TestCase):
    def test_expected_non_object(self):
        for bad in (123,True,"agent_bell",["agent_bell"],None):
            self.assertIn("expected_not_object",validate_manifest(valid_manifest(),MAIN_SHA,expected=bad))
if __name__ == "__main__":
    unittest.main(verbosity=2)
