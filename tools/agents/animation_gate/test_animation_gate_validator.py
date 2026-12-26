#!/usr/bin/env python3
"""Fault-injection tests for animation_gate_validator (Issue #141).

Run: python3 -m unittest tools/agents/animation_gate/test_animation_gate_validator.py
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import animation_gate_validator as agv  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "valid_animation_manifest.json")
VALIDATOR = os.path.join(HERE, "animation_gate_validator.py")


def valid_manifest():
    with open(FIXTURE, "r", encoding="utf-8") as handle:
        return json.load(handle)


def codes(manifest):
    return [error["code"] for error in agv.validate(manifest)]


class ValidManifestTest(unittest.TestCase):
    def test_fixture_is_valid(self):
        self.assertEqual(agv.validate(valid_manifest()), [])

    def test_cli_fixture_exit_zero(self):
        proc = subprocess.run([sys.executable, VALIDATOR, FIXTURE],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"ok": True, "errors": []})

    def test_fractional_fps_without_profile_ok(self):
        manifest = valid_manifest()
        manifest["animations"][1]["fps"] = 7.5
        self.assertEqual(agv.validate(manifest), [])


class SchemaFaultTest(unittest.TestCase):
    def mutate(self, fn):
        manifest = valid_manifest()
        fn(manifest)
        return manifest

    def test_top_level_not_object(self):
        self.assertIn("wrong_type", codes([]))

    def test_unknown_top_field(self):
        manifest = self.mutate(lambda m: m.update(extra=1))
        self.assertIn("unknown_field", codes(manifest))

    def test_missing_animations(self):
        manifest = self.mutate(lambda m: m.pop("animations"))
        self.assertIn("missing_field", codes(manifest))

    def test_schema_version_wrong(self):
        manifest = self.mutate(lambda m: m.update(schema_version=2))
        self.assertIn("wrong_value", codes(manifest))

    def test_schema_version_bool_rejected(self):
        manifest = self.mutate(lambda m: m.update(schema_version=True))
        self.assertIn("wrong_value", codes(manifest))

    def test_animations_empty(self):
        manifest = self.mutate(lambda m: m.update(animations=[]))
        self.assertIn("wrong_value", codes(manifest))

    def test_unknown_animation_field(self):
        manifest = self.mutate(
            lambda m: m["animations"][0].update(notes="x"))
        self.assertIn("unknown_field", codes(manifest))

    def test_missing_animation_field(self):
        manifest = self.mutate(lambda m: m["animations"][0].pop("fps"))
        self.assertIn("missing_field", codes(manifest))

    def test_unknown_character(self):
        manifest = self.mutate(
            lambda m: m["animations"][0].update(character="RedMetal"))
        self.assertIn("wrong_value", codes(manifest))

    def test_unknown_state(self):
        manifest = self.mutate(
            lambda m: m["animations"][0].update(state="run"))
        self.assertIn("wrong_value", codes(manifest))

    def test_duplicate_character_state_pair(self):
        def dup(m):
            m["animations"].append(copy.deepcopy(m["animations"][0]))
        self.assertIn("duplicate_animation", codes(self.mutate(dup)))


class FpsFaultTest(unittest.TestCase):
    def with_fps(self, fps, profile="red_metal"):
        manifest = valid_manifest()
        anim = manifest["animations"][0]
        anim["fps"] = fps
        if profile is None:
            anim.pop("spec_profile", None)
        else:
            anim["spec_profile"] = profile
        return manifest

    def test_red_metal_fps_must_be_12(self):
        self.assertIn("wrong_value", codes(self.with_fps(10)))

    def test_fps_zero_rejected(self):
        self.assertIn("wrong_value", codes(self.with_fps(0, profile=None)))

    def test_fps_negative_rejected(self):
        self.assertIn("wrong_value", codes(self.with_fps(-12, profile=None)))

    def test_fps_bool_rejected(self):
        self.assertIn("wrong_type", codes(self.with_fps(True, profile=None)))

    def test_fps_string_rejected(self):
        self.assertIn("wrong_type", codes(self.with_fps("12")))

    def test_fps_huge_int_10pow400_rejected_not_crash(self):
        # QA FAIL PR #252 exact-head 89d450a2: fps=10**400 crashed
        # _is_number with OverflowError (math.isfinite on huge int).
        self.assertIn("wrong_type", codes(self.with_fps(10 ** 400)))
        self.assertIn("wrong_type",
                      codes(self.with_fps(10 ** 400, profile=None)))

    def test_fps_huge_negative_int_rejected_not_crash(self):
        self.assertIn("wrong_type",
                      codes(self.with_fps(-(10 ** 400), profile=None)))

    def test_fps_nan_and_infinity_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            self.assertIn("wrong_type",
                          codes(self.with_fps(bad, profile=None)))

    def test_unknown_spec_profile_rejected(self):
        self.assertIn("wrong_value",
                      codes(self.with_fps(12, profile="blue_metal")))

    def test_spec_profile_list_rejected_not_crash(self):
        # QA F1 (PR #252): unhashable profile must fail closed.
        self.assertIn("wrong_value",
                      codes(self.with_fps(12, profile=["red_metal"])))

    def test_spec_profile_dict_rejected_not_crash(self):
        self.assertIn("wrong_value",
                      codes(self.with_fps(12, profile={"p": "red_metal"})))

    def test_spec_profile_null_rejected(self):
        manifest = valid_manifest()
        manifest["animations"][0]["spec_profile"] = None
        self.assertIn("wrong_value", codes(manifest))

    def test_spec_profile_number_rejected(self):
        self.assertIn("wrong_value",
                      codes(self.with_fps(12, profile=12)))


class GeometryFaultTest(unittest.TestCase):
    def mutate_anim(self, fn):
        manifest = valid_manifest()
        fn(manifest["animations"][0])
        return manifest

    def test_canvas_width_wrong(self):
        manifest = self.mutate_anim(
            lambda a: a["canvas"].update(width=128))
        self.assertIn("wrong_value", codes(manifest))

    def test_canvas_bool_rejected(self):
        manifest = self.mutate_anim(
            lambda a: a["canvas"].update(width=True))
        self.assertIn("wrong_type", codes(manifest))

    def test_canvas_unknown_field(self):
        manifest = self.mutate_anim(lambda a: a["canvas"].update(depth=1))
        self.assertIn("unknown_field", codes(manifest))

    def test_pivot_wrong(self):
        manifest = self.mutate_anim(lambda a: a["pivot"].update(y=128))
        self.assertIn("wrong_value", codes(manifest))

    def test_pivot_float_rejected(self):
        manifest = self.mutate_anim(lambda a: a["pivot"].update(x=128.0))
        self.assertIn("wrong_type", codes(manifest))

    def test_baseline_wrong(self):
        manifest = self.mutate_anim(lambda a: a.update(baseline_y=0))
        self.assertIn("wrong_value", codes(manifest))

    def test_baseline_bool_rejected(self):
        manifest = self.mutate_anim(lambda a: a.update(baseline_y=True))
        self.assertIn("wrong_type", codes(manifest))

    def test_identity_lock_ref_empty(self):
        manifest = self.mutate_anim(lambda a: a.update(identity_lock_ref="  "))
        self.assertIn("wrong_value", codes(manifest))

    def test_identity_lock_ref_wrong_type(self):
        manifest = self.mutate_anim(lambda a: a.update(identity_lock_ref=7))
        self.assertIn("wrong_type", codes(manifest))


class FrameFaultTest(unittest.TestCase):
    def mutate_frame(self, fn):
        manifest = valid_manifest()
        fn(manifest["animations"][0]["frames"][0])
        return manifest

    def test_frames_empty(self):
        manifest = valid_manifest()
        manifest["animations"][0]["frames"] = []
        self.assertIn("wrong_value", codes(manifest))

    def test_frames_not_list(self):
        manifest = valid_manifest()
        manifest["animations"][0]["frames"] = "frame_01.png"
        self.assertIn("wrong_value", codes(manifest))

    def test_frame_unknown_field(self):
        manifest = self.mutate_frame(lambda f: f.update(duration_ms=80))
        self.assertIn("unknown_field", codes(manifest))

    def test_frame_missing_feet_grounded(self):
        manifest = self.mutate_frame(lambda f: f.pop("feet_grounded"))
        self.assertIn("missing_field", codes(manifest))

    def test_hand_drawn_false_rejected(self):
        manifest = self.mutate_frame(lambda f: f.update(hand_drawn=False))
        self.assertIn("wrong_value", codes(manifest))

    def test_tween_true_rejected(self):
        manifest = self.mutate_frame(lambda f: f.update(tween=True))
        self.assertIn("wrong_value", codes(manifest))

    def test_transform_deform_true_rejected(self):
        manifest = self.mutate_frame(
            lambda f: f.update(transform_deform=True))
        self.assertIn("wrong_value", codes(manifest))

    def test_declaration_number_rejected(self):
        manifest = self.mutate_frame(lambda f: f.update(hand_drawn=1))
        self.assertIn("wrong_type", codes(manifest))

    def test_feet_grounded_string_rejected(self):
        manifest = self.mutate_frame(lambda f: f.update(feet_grounded="yes"))
        self.assertIn("wrong_type", codes(manifest))

    def test_path_traversal_rejected(self):
        manifest = self.mutate_frame(
            lambda f: f.update(path="../secret/frame_01.png"))
        self.assertIn("invalid_path", codes(manifest))

    def test_path_absolute_rejected(self):
        manifest = self.mutate_frame(
            lambda f: f.update(path="/tmp/frame_01.png"))
        self.assertIn("invalid_path", codes(manifest))

    def test_path_backslash_rejected(self):
        manifest = self.mutate_frame(
            lambda f: f.update(path="frames\\rion\\frame_01.png"))
        self.assertIn("invalid_path", codes(manifest))

    def test_path_not_png_rejected(self):
        manifest = self.mutate_frame(
            lambda f: f.update(path="frames/rion/idle/frame_01.jpg"))
        self.assertIn("invalid_path", codes(manifest))

    def test_duplicate_frame_path_rejected(self):
        manifest = valid_manifest()
        frames = manifest["animations"][0]["frames"]
        frames[1]["path"] = frames[0]["path"]
        self.assertIn("duplicate_frame_path", codes(manifest))


class CliFaultTest(unittest.TestCase):
    def run_cli(self, text):
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False) as handle:
            handle.write(text)
            path = handle.name
        try:
            return subprocess.run([sys.executable, VALIDATOR, path],
                                  capture_output=True, text=True)
        finally:
            os.unlink(path)

    def test_corrupt_json_exit_nonzero_with_json_reason(self):
        proc = self.run_cli("{not json")
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "invalid_json")

    def test_duplicate_json_key_rejected(self):
        proc = self.run_cli(
            '{"schema_version": 1, "schema_version": 1, "animations": []}')
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["errors"][0]["code"],
                         "invalid_json")

    def test_nan_constant_rejected(self):
        proc = self.run_cli('{"schema_version": 1, "animations": NaN}')
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["errors"][0]["code"],
                         "invalid_json")

    def test_missing_file_exit_nonzero_with_json_reason(self):
        proc = subprocess.run(
            [sys.executable, VALIDATOR, "/tmp/no-such-manifest-141.json"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["errors"][0]["code"],
                         "unreadable_file")

    def test_invalid_utf8_exit_two_with_json_reason(self):
        # QA F2 (PR #252): invalid UTF-8 must exit 2 with JSON, no traceback.
        with tempfile.NamedTemporaryFile(
                "wb", suffix=".json", delete=False) as handle:
            handle.write(b'{"schema_version": 1, "animations": "\xff\xfe"}')
            path = handle.name
        try:
            proc = subprocess.run([sys.executable, VALIDATOR, path],
                                  capture_output=True, text=True)
        finally:
            os.unlink(path)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stderr, "")
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["errors"][0]["code"], "invalid_json")

    def test_spec_profile_list_cli_exit_two_with_json_reason(self):
        manifest = valid_manifest()
        manifest["animations"][0]["spec_profile"] = ["red_metal"]
        proc = self.run_cli(json.dumps(manifest))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stderr, "")
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("wrong_value",
                      [e["code"] for e in payload["errors"]])

    def test_fps_huge_int_10pow400_cli_exit_two_with_json_reason(self):
        # QA FAIL PR #252: literal 1 followed by 400 zeros as fps must
        # exit 2 with JSON, never OverflowError traceback exit 1.
        manifest = valid_manifest()
        manifest["animations"][0]["fps"] = 10 ** 400
        proc = self.run_cli(json.dumps(manifest))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stderr, "")
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("wrong_type",
                      [e["code"] for e in payload["errors"]])

    def test_invalid_manifest_exit_nonzero(self):
        proc = self.run_cli('{"schema_version": 1, "animations": []}')
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
