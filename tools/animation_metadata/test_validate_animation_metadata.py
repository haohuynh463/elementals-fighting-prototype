#!/usr/bin/env python3
"""Fault-injection tests for validate_animation_metadata (Issue #141).

Run: python3 -m unittest discover -s tools/animation_metadata -v
"""

import copy
import json
import pathlib
import unittest

from validate_animation_metadata import (
    EVENT_TYPES, active_hitboxes_at, validate_animation_metadata)

HERE = pathlib.Path(__file__).resolve().parent


def load_fixture(name):
    with open(HERE / "fixtures" / name, encoding="utf-8") as fh:
        return json.load(fh)


class FixtureTest(unittest.TestCase):
    def test_idle_fixture_passes(self):
        self.assertEqual(
            validate_animation_metadata(load_fixture("red_metal_idle.json")),
            [])

    def test_attack01_fixture_passes(self):
        self.assertEqual(
            validate_animation_metadata(
                load_fixture("red_metal_attack01.json")), [])

    def test_schema_event_enum_matches_validator(self):
        with open(HERE / "animation_metadata.schema.json",
                  encoding="utf-8") as fh:
            schema = json.load(fh)
        enum = (schema["properties"]["events"]["items"]
                ["properties"]["type"]["enum"])
        self.assertEqual(tuple(enum), EVENT_TYPES)
        self.assertEqual(
            schema["properties"]["canvas"]["properties"]["width"]["const"],
            256)
        self.assertEqual(
            schema["$defs"]["fixed_pivot"]["properties"]["x"]["const"], 128)
        self.assertEqual(
            schema["$defs"]["fixed_pivot"]["properties"]["y"]["const"], 240)


class FaultInjectionTest(unittest.TestCase):
    """Each case mutates the passing Attack01 fixture one way."""

    def setUp(self):
        self.data = load_fixture("red_metal_attack01.json")

    def errors(self, mutate):
        data = copy.deepcopy(self.data)
        mutate(data)
        return validate_animation_metadata(data)

    def assert_rejected(self, mutate, needle):
        errors = self.errors(mutate)
        self.assertTrue(
            any(needle in e for e in errors),
            f"expected {needle!r} in {errors}")

    def test_global_pivot_drift_rejected(self):
        self.assert_rejected(
            lambda d: d["pivot"].update(x=120), "pivot_drift")

    def test_per_frame_pivot_drift_rejected(self):
        self.assert_rejected(
            lambda d: d["frames"][2]["pivot"].update(y=232),
            "frames[2]_pivot_drift")

    def test_bounding_box_centering_rejected(self):
        self.assert_rejected(
            lambda d: d["frames"][0].update(
                alignment="bounding_box_center"),
            "alignment_not_fixed_pivot")
        self.assert_rejected(
            lambda d: d["frames"][0].update(center_on_bounding_box=True),
            "center_on_bounding_box_forbidden")

    def test_canvas_and_baseline_rejected(self):
        self.assert_rejected(
            lambda d: d["canvas"].update(width=128), "canvas_not_256x256")
        self.assert_rejected(
            lambda d: d.update(baseline_y=256), "baseline_drift")

    def test_frame_order_duplicate_and_gap_rejected(self):
        self.assert_rejected(
            lambda d: d.update(frame_order=[0, 1, 2, 3, 4, 5, 5]),
            "frame_order_not_permutation")
        self.assert_rejected(
            lambda d: d.update(frame_order=[0, 1, 2, 3]),
            "frame_order_length")

    def test_duplicate_frame_index_rejected(self):
        self.assert_rejected(
            lambda d: d["frames"][6].update(index=5), "duplicate_index")

    def test_event_frame_boundaries(self):
        # Last frame is in range; one past it and -1 are not.
        ok = self.errors(lambda d: d["events"].append(
            {"type": "land", "frame": 6}))
        self.assertEqual(ok, [])
        self.assert_rejected(
            lambda d: d["events"].append({"type": "land", "frame": 7}),
            "frame_out_of_range:7")
        self.assert_rejected(
            lambda d: d["events"].append({"type": "land", "frame": -1}),
            "frame_out_of_range:-1")

    def test_missing_hit_frame_rejected(self):
        self.assert_rejected(
            lambda d: d.pop("hit_frames"), "attack_missing_hit_frame")
        self.assert_rejected(
            lambda d: d.update(hit_frames=[]), "attack_missing_hit_frame")
        self.assert_rejected(
            lambda d: d.update(hit_frames=[2]),
            "hitbox_enable_frame_not_hit_frame:3")

    def test_enable_without_disable_or_cancel_safe_rejected(self):
        def mutate(d):
            d["events"] = [e for e in d["events"]
                           if e["type"] != "hitbox_disable"]
            for e in d["events"]:
                e.pop("cancel_safe", None)
        self.assert_rejected(
            mutate, "hitbox_enable_without_disable_or_cancel_safe")

    def test_enable_cancel_safe_without_disable_passes(self):
        def mutate(d):
            d["events"] = [e for e in d["events"]
                           if e["type"] != "hitbox_disable"]
        self.assertEqual(self.errors(mutate), [])

    def test_disable_without_enable_and_double_enable_rejected(self):
        self.assert_rejected(
            lambda d: d["events"].append(
                {"type": "hitbox_disable", "frame": 5,
                 "hitbox_id": "fist"}),
            "hitbox_disable_without_enable")
        self.assert_rejected(
            lambda d: d["events"].append(
                {"type": "hitbox_enable", "frame": 3,
                 "hitbox_id": "fist"}),
            "hitbox_double_enable")

    def test_unknown_event_and_unknown_field_rejected(self):
        self.assert_rejected(
            lambda d: d["events"].append(
                {"type": "explode", "frame": 3}), "unknown_event_type")
        self.assert_rejected(
            lambda d: d.update(skill_damage=999), "unknown_field")

    def test_left_facing_and_no_flip_rejected(self):
        self.assert_rejected(
            lambda d: d.update(facing="left"), "facing_not_right_only")
        self.assert_rejected(
            lambda d: d.update(flip_h_for_left=False),
            "flip_h_for_left_not_true")

    def test_box_must_be_separate_from_sprite(self):
        self.assert_rejected(
            lambda d: d["hitboxes"][0].update(separate_from_sprite=False),
            "not_separate_from_sprite")

    def test_spawn_references_must_exist(self):
        self.assert_rejected(
            lambda d: d["events"].append(
                {"type": "projectile_spawn", "frame": 3,
                 "projectile_id": "missing"}),
            "unknown_projectile_id")
        self.assert_rejected(
            lambda d: d["events"].append(
                {"type": "vfx_spawn", "frame": 3, "vfx_id": "missing"}),
            "unknown_vfx_id")

    def test_fps_and_animation_complete_frame(self):
        self.assert_rejected(lambda d: d.update(fps=0), "fps_invalid")
        self.assert_rejected(
            lambda d: d["events"][-1].update(frame=5),
            "animation_complete_not_last_frame")

    def test_non_attack_with_hitbox_enable_rejected(self):
        idle = load_fixture("red_metal_idle.json")
        idle["hitboxes"] = [{"id": "fist", "separate_from_sprite": True}]
        idle["events"].append(
            {"type": "hitbox_enable", "frame": 1, "hitbox_id": "fist",
             "cancel_safe": True})
        errors = validate_animation_metadata(idle)
        self.assertTrue(
            any("non_attack_has_hitbox_enable" in e for e in errors),
            errors)


class CancelSafetyTest(unittest.TestCase):
    def setUp(self):
        self.data = load_fixture("red_metal_attack01.json")

    def test_hitbox_active_only_on_active_frames(self):
        self.assertEqual(active_hitboxes_at(self.data, 2), set())
        self.assertEqual(active_hitboxes_at(self.data, 3), {"fist"})
        self.assertEqual(active_hitboxes_at(self.data, 4), set())

    def test_cancel_clears_hitbox_before_disable(self):
        # Interrupted on the hit frame itself: nothing stays active.
        self.assertEqual(
            active_hitboxes_at(self.data, 3, cancelled_at=3), set())
        self.assertEqual(
            active_hitboxes_at(self.data, 6, cancelled_at=3), set())
        # Cancel after the active window changes nothing already shown.
        self.assertEqual(
            active_hitboxes_at(self.data, 3, cancelled_at=5), {"fist"})


if __name__ == "__main__":
    unittest.main()
