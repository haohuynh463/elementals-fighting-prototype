#!/usr/bin/env python3
"""Fault-injection tests for visual_gate_validator (Issue #141).

Run: python3 tools/agents/visual_gate/test_visual_gate_validator.py
"""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from visual_gate_validator import (  # noqa: E402
    IDENTITY_LOCK_REFS,
    parse_profile_text,
    validate_profile,
)

FIXTURE = HERE / "fixtures" / "valid_5chars.json"
VALIDATOR = HERE / "visual_gate_validator.py"


def load_valid():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class VisualGateValidatorTest(unittest.TestCase):
    def assert_rejected(self, profile, needle):
        errors = validate_profile(profile)
        self.assertTrue(errors, "expected rejection, got no errors")
        self.assertTrue(
            any(needle in e for e in errors),
            f"expected an error containing {needle!r}, got {errors!r}",
        )

    def test_valid_fixture_passes(self):
        self.assertEqual(validate_profile(load_valid()), [])

    def test_measurement_within_tolerance_passes(self):
        profile = load_valid()
        profile["characters"][0]["measurements"]["height_px"] += 2
        self.assertEqual(validate_profile(profile), [])

    def test_missing_character_rejected(self):
        profile = load_valid()
        profile["characters"] = profile["characters"][:4]
        self.assert_rejected(profile, "missing character 'Doro'")

    def test_extra_character_rejected(self):
        profile = load_valid()
        extra = copy.deepcopy(profile["characters"][0])
        extra["name"] = "Extra"
        profile["characters"].append(extra)
        self.assert_rejected(profile, "unknown character 'Extra'")

    def test_duplicate_character_rejected(self):
        profile = load_valid()
        profile["characters"][4] = copy.deepcopy(profile["characters"][0])
        self.assert_rejected(profile, "duplicate character")

    def test_missing_identity_ref_rejected(self):
        profile = load_valid()
        profile["characters"][1]["identity_lock_ref"] = "  "
        self.assert_rejected(profile, "identity_lock_ref")

    def test_wrong_character_identity_ref_rejected(self):
        # QA FAIL PR #250 F2: Rion pointing at Doro's identity-lock.
        profile = load_valid()
        profile["characters"][0]["identity_lock_ref"] = (
            "docs/animation/design-sheet-prep-5chars.md#doro"
        )
        self.assert_rejected(profile, "identity_lock_ref")

    def test_every_wrong_character_identity_ref_rejected(self):
        names = list(IDENTITY_LOCK_REFS)
        for i, name in enumerate(names):
            with self.subTest(character=name):
                profile = load_valid()
                other = names[(i + 1) % len(names)]
                profile["characters"][i]["identity_lock_ref"] = (
                    IDENTITY_LOCK_REFS[other]
                )
                self.assert_rejected(profile, "identity_lock_ref")

    def test_all_five_correct_identity_refs_pass(self):
        profile = load_valid()
        for char in profile["characters"]:
            self.assertEqual(
                char["identity_lock_ref"], IDENTITY_LOCK_REFS[char["name"]]
            )
        self.assertEqual(validate_profile(profile), [])

    def test_non_canonical_identity_ref_rejected(self):
        for bad_ref in (
            "docs/animation/design-sheet-prep-5chars.md#Rion",
            "docs/animation/design-sheet-prep-5chars.md",
            "docs/animation/design-sheet-prep-5chars.md#rion-extra",
            "identity-lock rion",
        ):
            with self.subTest(ref=bad_ref):
                profile = load_valid()
                profile["characters"][0]["identity_lock_ref"] = bad_ref
                self.assert_rejected(profile, "identity_lock_ref")

    def test_canvas_drift_rejected(self):
        profile = load_valid()
        profile["characters"][0]["canvas"]["width"] = 255
        self.assert_rejected(profile, "canvas.width")

    def test_pivot_drift_rejected(self):
        profile = load_valid()
        profile["characters"][2]["pivot"] = {"x": 127, "y": 240}
        self.assert_rejected(profile, "pivot.x")

    def test_baseline_drift_rejected(self):
        profile = load_valid()
        profile["characters"][3]["baseline_y"] = 239
        self.assert_rejected(profile, "baseline_y")

    def test_missing_view_rejected(self):
        profile = load_valid()
        profile["characters"][0]["views"].remove("back")
        self.assert_rejected(profile, "missing view 'back'")

    def test_duplicate_view_rejected(self):
        profile = load_valid()
        profile["characters"][0]["views"][5] = "front"
        self.assert_rejected(profile, "duplicate view")

    def test_unknown_view_rejected(self):
        profile = load_valid()
        profile["characters"][0]["views"][5] = "top"
        self.assert_rejected(profile, "unknown view 'top'")

    def test_view_order_rejected(self):
        profile = load_valid()
        views = profile["characters"][0]["views"]
        views[0], views[5] = views[5], views[0]
        self.assert_rejected(profile, "order must be")

    def test_hand_state_missing_rejected(self):
        profile = load_valid()
        profile["characters"][1]["hands"]["weapon_grip"] = False
        self.assert_rejected(profile, "hands.weapon_grip")

    def test_feet_not_grounded_rejected(self):
        profile = load_valid()
        profile["characters"][4]["feet_grounded"] = False
        self.assert_rejected(profile, "feet_grounded")

    def test_bad_hex_rejected(self):
        profile = load_valid()
        profile["characters"][0]["palette_hex"][0] = "7A1E22"
        self.assert_rejected(profile, "invalid hex")

    def test_short_hex_rejected(self):
        profile = load_valid()
        profile["characters"][0]["palette_hex"][0] = "#7A1E2"
        self.assert_rejected(profile, "invalid hex")

    def test_duplicate_hex_rejected(self):
        profile = load_valid()
        palette = profile["characters"][0]["palette_hex"]
        palette.append(palette[0].lower())
        self.assert_rejected(profile, "duplicate hex")

    def test_empty_palette_rejected(self):
        profile = load_valid()
        profile["characters"][0]["palette_hex"] = []
        self.assert_rejected(profile, "palette_hex")

    def test_measurement_drift_rejected(self):
        profile = load_valid()
        profile["characters"][0]["measurements"]["height_px"] += 3
        self.assert_rejected(profile, "drifts from identity-lock")

    def test_measurement_bool_rejected(self):
        profile = load_valid()
        profile["characters"][0]["measurements"]["height_px"] = True
        self.assert_rejected(profile, "positive int")

    def test_measurement_missing_rejected(self):
        profile = load_valid()
        del profile["characters"][0]["measurements"]["leg_length_px"]
        self.assert_rejected(profile, "missing field 'leg_length_px'")

    def test_checklist_third_arm_rejected(self):
        profile = load_valid()
        profile["characters"][2]["checklist"]["arms_count"] = 3
        self.assert_rejected(profile, "checklist.arms_count")

    def test_checklist_fingers_rejected(self):
        profile = load_valid()
        profile["characters"][2]["checklist"]["fingers_per_hand"] = 4
        self.assert_rejected(profile, "checklist.fingers_per_hand")

    def test_checklist_joints_unchecked_rejected(self):
        profile = load_valid()
        profile["characters"][2]["checklist"]["joints_checked"] = False
        self.assert_rejected(profile, "checklist.joints_checked")

    def test_unknown_top_field_rejected(self):
        profile = load_valid()
        profile["official_percent"] = 100
        self.assert_rejected(profile, "unknown field 'official_percent'")

    def test_unknown_character_field_rejected(self):
        profile = load_valid()
        profile["characters"][0]["flipped"] = True
        self.assert_rejected(profile, "unknown field 'flipped'")

    def test_wrong_schema_version_rejected(self):
        profile = load_valid()
        profile["schema_version"] = 2
        self.assert_rejected(profile, "schema_version")

    def test_non_object_profile_rejected(self):
        self.assert_rejected([], "must be a JSON object")

    def run_cli(self, path):
        return subprocess.run(
            [sys.executable, str(VALIDATOR), str(path)],
            capture_output=True,
            text=True,
        )

    def test_cli_valid_exit_0(self):
        result = self.run_cli(FIXTURE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["ok"])

    def test_cli_corrupt_json_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            result = self.run_cli(bad)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["ok"])

    def run_cli_text(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            path.write_text(text, encoding="utf-8")
            return self.run_cli(path)

    def assert_cli_duplicate_key_rejected(self, text, key):
        result = self.run_cli_text(text)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertTrue(
            any("duplicate JSON key" in e and key in e for e in payload["errors"]),
            payload,
        )
        self.assertNotIn("Traceback", result.stderr)

    def test_cli_duplicate_top_level_key_rejected(self):
        # QA FAIL PR #250 F1: last-wins schema_version must not pass.
        text = FIXTURE.read_text(encoding="utf-8").replace(
            '"schema_version": 1,',
            '"schema_version": 999, "schema_version": 1,',
            1,
        )
        self.assert_cli_duplicate_key_rejected(text, "schema_version")

    def test_cli_duplicate_nested_canvas_key_rejected(self):
        text = FIXTURE.read_text(encoding="utf-8").replace(
            '"width": 256,',
            '"width": 999, "width": 256,',
            1,
        )
        self.assert_cli_duplicate_key_rejected(text, "width")

    def test_cli_duplicate_character_key_rejected(self):
        text = FIXTURE.read_text(encoding="utf-8").replace(
            '"name": "Rion",',
            '"name": "Doro", "name": "Rion",',
            1,
        )
        self.assert_cli_duplicate_key_rejected(text, "name")

    def test_parse_profile_text_rejects_duplicate_key_any_level(self):
        with self.assertRaises(ValueError):
            parse_profile_text('{"a": {"b": 1, "b": 2}}')

    def test_cli_missing_file_exit_nonzero(self):
        result = self.run_cli(HERE / "fixtures" / "does-not-exist.json")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
