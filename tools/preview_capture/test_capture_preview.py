#!/usr/bin/env python3
"""Unit tests for capture_preview.py (Issue #141). Stdlib only, no Godot.

Run: python3 tools/preview_capture/test_capture_preview.py
"""

import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import capture_preview as cp  # noqa: E402


def write_png(path: Path, width: int = 8, height: int = 6,
              rgb: tuple[int, int, int] = (200, 40, 40)) -> Path:
    """Minimal valid truecolor PNG, written with stdlib only."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return path


def hand_drawn_evidence(**kw):
    """Compliant near-match + newly_hand_drawn evidence fields."""
    fields = {
        "animation_phase": "active",
        "frame_source": "newly_hand_drawn",
        "gemini_reference": "gemini:near-match-action-pose",
        "near_match_status": "pass",
        "identity_reference_frame": "assets/identity/idle.png",
        "drawn_frame": "frames/x/frame00000000.png",
        "preview_type": "gif",
    }
    fields.update(kw)
    return fields


class ArgumentTest(unittest.TestCase):
    def test_defaults_red_metal_idle(self):
        args = cp.parse_args([])
        self.assertEqual(args.character, "red_metal")
        self.assertEqual(args.action, "idle")
        self.assertEqual(args.formats, ["frames", "gif", "contact-sheet"])

    def test_demo_args_after_separator(self):
        args = cp.parse_args(["--demo-arg", "a=1", "--", "--demo", "red_metal"])
        self.assertEqual(args.demo_args, ["a=1", "--demo", "red_metal"])

    def test_bad_format_rejected(self):
        with self.assertRaises(SystemExit):
            cp.parse_args(["--formats", "frames,avi"])

    def test_bad_resolution_rejected(self):
        with self.assertRaises(SystemExit):
            cp.parse_args(["--resolution", "big"])

    def test_segment_parse_and_timestamps(self):
        seg = cp.parse_segment("skill1-jet:30:75")
        timed = cp.segment_timestamps([seg], fps=30, frame_count=90)
        self.assertEqual(timed[0]["start_s"], 1.0)
        self.assertEqual(timed[0]["end_s"], 2.5)

    def test_segment_beyond_frames_rejected(self):
        with self.assertRaises(cp.CaptureError):
            cp.segment_timestamps([cp.parse_segment("x:0:99")], 30, 10)

    def test_bad_segment_rejected(self):
        for spec in ("nocolon", "x:5:5", "x:a:b", ":0:1"):
            with self.assertRaises(cp.CaptureError):
                cp.parse_segment(spec)


class GodotCommandTest(unittest.TestCase):
    def test_movie_maker_command_xvfb(self):
        cmd = cp.build_godot_command(
            "godot", Path("/proj"), Path("/out/frames"), scene="res://main.tscn",
            frames=90, fps=30, resolution="1280x720", display="xvfb",
            demo_args=["--demo", "red_metal"])
        self.assertEqual(cmd[:2], ["xvfb-run", "-a"])
        self.assertIn("--write-movie", cmd)
        self.assertEqual(cmd[cmd.index("--write-movie") + 1],
                         str(Path("/out/frames") / "frame.png"))
        self.assertEqual(cmd[cmd.index("--fixed-fps") + 1], "30")
        self.assertEqual(cmd[cmd.index("--quit-after") + 1], "90")
        self.assertEqual(cmd[-3:], ["--", "--demo", "red_metal"])
        self.assertNotIn("--headless", cmd)

    def test_headless_is_explicit_and_warned(self):
        cmd = cp.build_godot_command(
            "godot", Path("/proj"), Path("/out"), scene=None, frames=1, fps=30,
            resolution=None, display="headless", demo_args=[])
        self.assertIn("--headless", cmd)
        _, warnings = cp.resolve_display("headless")
        self.assertTrue(any("dummy renderer" in w for w in warnings))


class RosterMatrixTest(unittest.TestCase):
    def test_full_matrix_defaults_missing(self):
        matrix = cp.build_roster_matrix([])
        self.assertEqual(matrix["total"], 50)  # 5 characters x 10 actions
        self.assertEqual(matrix["counts"], {"present": 0, "missing": 50, "blocked": 0})
        names = {e["character_name"] for e in matrix["entries"]}
        self.assertEqual(names, {"Fire Knight", "Wind Hashashin",
                                 "Ground Monk", "Red Metal", "Rion"})

    def test_present_and_blocked_entries(self):
        matrix = cp.build_roster_matrix([
            {"character": "red_metal", "action": "skill1",
             "evidence_status": "present", "frames_dir": "frames/red",
             **hand_drawn_evidence(
                 identity_reference_frame="assets/red_metal/idle.png#abc",
                 drawn_frame="frames/red/frame00000000.png")},
            {"character": "fire_knight", "action": "ultimate",
             "evidence_status": "blocked", "reason": "demo mode not landed"},
        ])
        self.assertEqual(matrix["counts"]["present"], 1)
        self.assertEqual(matrix["counts"]["blocked"], 1)
        present = [e for e in matrix["entries"]
                   if e["evidence_status"] == "present"][0]
        self.assertNotIn("identity_ref_missing", present)

    def test_present_without_identity_refs_flagged(self):
        matrix = cp.build_roster_matrix([
            {"character": "ground_monk", "action": "idle",
             "evidence_status": "present", "frames_dir": "frames/gm"}])
        entry = [e for e in matrix["entries"]
                 if e["character"] == "ground_monk"
                 and e["action"] == "idle"][0]
        # No identity/drawn/near-match evidence: flagged AND downgraded,
        # never counted present.
        self.assertTrue(entry["identity_ref_missing"])
        self.assertEqual(entry["evidence_status"], "blocked")
        self.assertTrue(entry["evidence_gaps"])
        self.assertTrue(entry["blocker"])
        self.assertTrue(entry["next_milestone"])

    def test_invalid_entries_rejected(self):
        bad_batches = [
            [{"character": "mech_avatar", "action": "idle"}],
            [{"character": "red_metal", "action": "fly"}],
            [{"character": "red_metal", "action": "idle",
              "evidence_status": "done"}],
            [{"character": "red_metal", "action": "idle",
              "evidence_status": "present"}],
            [{"character": "red_metal", "action": "idle"},
             {"character": "red_metal", "action": "idle"}],
        ]
        for batch in bad_batches:
            with self.assertRaises(cp.CaptureError):
                cp.build_roster_matrix(batch)


class LayoutTest(unittest.TestCase):
    def test_contact_sheet_layout(self):
        layout = cp.contact_sheet_layout(13, columns=6, thumb_w=320, thumb_h=180)
        self.assertEqual(layout["rows"], 3)
        self.assertEqual(layout["sheet_width"], 1920)
        self.assertEqual(layout["cells"][12]["row"], 2)
        self.assertEqual(layout["cells"][12]["col"], 0)

    def test_identity_pair_same_scale(self):
        layout = cp.identity_pair_layout((64, 64), (128, 64), target_height=256)
        self.assertEqual(layout["status"], "ok")
        # One shared scale: the taller/equal heights scale identically, so
        # a proportion change in the new frame stays visible to QA.
        self.assertEqual(layout["source"]["scaled_height"],
                         layout["new"]["scaled_height"])
        self.assertEqual(layout["new"]["x"], layout["source"]["scaled_width"])

    def test_identity_pair_unknown_dims(self):
        self.assertEqual(cp.identity_pair_layout(None, (8, 8))["status"],
                         "unknown-dimensions")


class FrameProcessingTest(unittest.TestCase):
    def test_png_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = write_png(Path(tmp) / "frame00000000.png", 12, 7)
            self.assertEqual(cp.png_dimensions(frame), (12, 7))
            bogus = Path(tmp) / "bogus.png"
            bogus.write_bytes(b"not a png")
            self.assertIsNone(cp.png_dimensions(bogus))

    def test_from_frames_manifest_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames_dir = Path(tmp) / "frames"
            for i in range(6):
                write_png(frames_dir / f"frame{i:08d}.png", 16, 9,
                          (30 * i, 40, 40))
            out = Path(tmp) / "out"
            code = cp.main([
                "--from-frames", str(frames_dir), "--output-dir", str(out),
                "--character", "red_metal", "--action", "skill2",
                "--fps", "30", "--formats", "frames",
                "--segment", "beam-charge:0:3", "--segment", "beam-fire:3:6",
                "--head-sha", "040c1c4",
                "--source-identity-ref", "assets/red_metal/idle.png",
                "--new-frame-ref", "frame00000000.png",
                "--animation-phase", "active",
                "--frame-source", "newly_hand_drawn",
                "--gemini-reference", "gemini:red-metal-skill2-beam",
                "--near-match-status", "pass",
                "--preview-type", "gif",
            ])
            self.assertEqual(code, cp.EXIT_OK)
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["status"], "ok")
            self.assertEqual(manifest["frame_count"], 6)
            self.assertEqual(manifest["character_name"], "Red Metal")
            self.assertEqual(manifest["head_sha"], "040c1c4")
            self.assertIn("existing-frames-dir", manifest["source"])
            self.assertEqual(manifest["segments"][1]["start_s"], 0.1)
            self.assertEqual(manifest["frame_source"], "newly_hand_drawn")
            self.assertEqual(manifest["near_match_status"], "pass")
            self.assertEqual(manifest["gemini_reference"],
                             "gemini:red-metal-skill2-beam")
            self.assertEqual(manifest["identity_reference_frame"],
                             "assets/red_metal/idle.png")
            self.assertEqual(manifest["drawn_frame"], "frame00000000.png")
            self.assertIn("phase=active", manifest["frames"][0]["label"])
            self.assertIn("frame_source=newly_hand_drawn",
                          manifest["frames"][0]["label"])
            self.assertEqual(manifest["frames"][0]["width"], 16)
            self.assertEqual(len(manifest["frames"][0]["sha256"]), 64)

    def test_missing_godot_is_setup_error_with_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            project.mkdir()
            (project / "project.godot").write_text("; fixture\n")
            out = Path(tmp) / "out"
            code = cp.main([
                "--project", str(project), "--output-dir", str(out),
                "--godot", str(Path(tmp) / "no-such-godot"),
            ])
            self.assertEqual(code, cp.EXIT_SETUP)
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["status"], "error")
            self.assertIn("No preview fabricated", manifest["error"])

    def test_missing_project_is_setup_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = cp.main(["--project", tmp,
                            "--output-dir", str(Path(tmp) / "out")])
            self.assertEqual(code, cp.EXIT_SETUP)

    def test_empty_frames_dir_no_preview_claimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = cp.main(["--from-frames", tmp,
                            "--output-dir", str(Path(tmp) / "out")])
            self.assertEqual(code, cp.EXIT_NO_FRAMES)
            manifest = json.loads(
                (Path(tmp) / "out" / "manifest.json").read_text())
            self.assertEqual(manifest["status"], "error")

    def test_batch_manifest_missing_blocked_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames_dir = Path(tmp) / "red_skill1"
            for i in range(3):
                write_png(frames_dir / f"frame{i:08d}.png", 16, 9)
            batch = {"entries": [
                {"character": "red_metal", "action": "skill1",
                 "evidence_status": "present",
                 "frames_dir": str(frames_dir),
                 **hand_drawn_evidence(
                     identity_reference_frame="assets/red_metal/idle.png",
                     drawn_frame="frame00000000.png")},
                {"character": "wind_hashashin", "action": "ultimate",
                 "evidence_status": "blocked",
                 "reason": "demo mode not landed"},
            ]}
            batch_file = Path(tmp) / "batch.json"
            batch_file.write_text(json.dumps(batch))
            out = Path(tmp) / "out"
            code = cp.main(["--batch-file", str(batch_file),
                            "--output-dir", str(out),
                            "--formats", "frames"])
            self.assertEqual(code, cp.EXIT_OK)
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["matrix"]["counts"],
                             {"present": 1, "missing": 48, "blocked": 1})
            entry_manifest = json.loads(
                (out / "red_metal" / "skill1" / "manifest.json").read_text())
            self.assertEqual(entry_manifest["frame_count"], 3)


class ComboCountsTest(unittest.TestCase):
    def combo_entry(self, character, hits, status="present", **kw):
        return {"character": character, "action": "normal-combo",
                "evidence_status": status, "frames_dir": "frames/x",
                "combo_hits": hits, **hand_drawn_evidence(), **kw}

    def test_roster_totals(self):
        self.assertEqual(cp.COMBO_HIT_TOTALS, {
            "fire_knight": 3, "wind_hashashin": 4,
            "ground_monk": 3, "red_metal": 3, "rion": 4})

    def test_complete_combo_present(self):
        matrix = cp.build_roster_matrix([self.combo_entry(
            "wind_hashashin",
            [{"combo_hit_index": i, "evidence_status": "present"}
             for i in (1, 2, 3, 4)])])
        entry = [e for e in matrix["entries"]
                 if e["character"] == "wind_hashashin"
                 and e["action"] == "normal-combo"][0]
        self.assertEqual(entry["evidence_status"], "present")
        self.assertEqual(entry["combo_hit_total"], 4)
        self.assertTrue(entry["combo_complete"])
        self.assertEqual(entry["combo_hits_missing"], [])

    def test_missing_hit_downgrades_present_to_blocked(self):
        matrix = cp.build_roster_matrix([self.combo_entry(
            "fire_knight", [1, 2])])  # hit 3 (final) missing
        entry = [e for e in matrix["entries"]
                 if e["character"] == "fire_knight"
                 and e["action"] == "normal-combo"][0]
        self.assertEqual(entry["evidence_status"], "blocked")
        self.assertEqual(entry["combo_hits_missing"], [3])
        self.assertFalse(entry["combo_complete"])

    def test_extra_duplicate_and_wrong_total_rejected(self):
        for entry in (
            self.combo_entry("red_metal", [1, 2, 3, 4]),       # extra hit
            self.combo_entry("ground_monk", [1, 1, 2]),        # duplicate
            self.combo_entry("fire_knight", [1, 2, 3],
                             combo_hit_total=4),               # wrong total
            self.combo_entry("wind_hashashin", [0, 1, 2, 3]),  # index 0
        ):
            with self.assertRaises(cp.CaptureError):
                cp.build_roster_matrix([entry])

    def test_missing_combo_entry_carries_expected_total(self):
        matrix = cp.build_roster_matrix([
            {"character": "red_metal", "action": "normal-combo",
             "evidence_status": "blocked", "reason": "demo not landed"}])
        entry = [e for e in matrix["entries"]
                 if e["character"] == "red_metal"
                 and e["action"] == "normal-combo"][0]
        self.assertEqual(entry["evidence_status"], "blocked")
        self.assertEqual(entry["combo_hit_total"], 3)
        self.assertEqual(entry["combo_hits_missing"], [1, 2, 3])
        default = [e for e in matrix["entries"]
                   if e["character"] == "wind_hashashin"
                   and e["action"] == "normal-combo"][0]
        self.assertEqual(default["evidence_status"], "missing")
        self.assertEqual(default["combo_hit_total"], 4)


class PassiveMatrixTest(unittest.TestCase):
    def test_full_matrix_defaults_missing(self):
        matrix = cp.build_passive_matrix([])
        self.assertEqual(matrix["total"], 15)  # 5 characters x 3 phases
        self.assertEqual(matrix["counts"],
                         {"present": 0, "missing": 15, "blocked": 0})
        names = {e["passive_name"] for e in matrix["entries"]}
        self.assertEqual(names, {"Dấu lửa", "Nhịp gió",
                                 "Quán tính đá", "Nhiệt động cơ", "Quá Tải"})

    def test_present_with_hud_state_all_phases(self):
        entries = [{"character": "red_metal", "passive_phase": phase,
                    "evidence_status": "present", "frames_dir": "frames/rm",
                    "hud_state": f"heat:{phase}",
                    "passive_visual_state": "heat-vents:color",
                    **hand_drawn_evidence()}
                   for phase in cp.PASSIVE_PHASES]
        matrix = cp.build_passive_matrix(entries)
        self.assertEqual(matrix["counts"]["present"], 3)
        self.assertEqual(matrix["counts"]["missing"], 12)

    def test_present_without_hud_state_blocked(self):
        matrix = cp.build_passive_matrix([
            {"character": "fire_knight", "passive_phase": "active",
             "evidence_status": "present", "frames_dir": "frames/fk"}])
        entry = [e for e in matrix["entries"]
                 if e["character"] == "fire_knight"
                 and e["passive_phase"] == "active"][0]
        self.assertEqual(entry["evidence_status"], "blocked")
        self.assertTrue(entry["hud_state_missing"])

    def test_invalid_passive_entries_rejected(self):
        for entries in (
            [{"character": "red_metal", "passive_phase": "forever"}],
            [{"character": "mech_avatar", "passive_phase": "active"}],
            [{"character": "ground_monk", "passive_phase": "active",
              "passive_name": "Thân đá"}],  # superseded name rejected
            [{"character": "wind_hashashin", "passive_phase": "active",
              "evidence_status": "present", "hud_state": "rhythm:2"}],
            [{"character": "fire_knight", "passive_phase": "active"},
             {"character": "fire_knight", "passive_phase": "active"}],
        ):
            with self.assertRaises(cp.CaptureError):
                cp.build_passive_matrix(entries)

    def test_batch_manifest_combo_and_passives(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames_dir = Path(tmp) / "frames"
            for i in range(3):
                write_png(frames_dir / f"frame{i:08d}.png", 16, 9)
            batch = {
                "entries": [
                    {"character": "fire_knight", "action": "normal-combo",
                     "evidence_status": "present",
                     "frames_dir": str(frames_dir),
                     "combo_hits": [1, 2, 3],
                     **hand_drawn_evidence(
                         identity_reference_frame="assets/fk/idle.png",
                         drawn_frame="frame00000000.png")},
                ],
                "passives": [
                    {"character": "fire_knight", "passive_phase": "active",
                     "evidence_status": "present",
                     "frames_dir": str(frames_dir),
                     "hud_state": "fire-marks:3 burning",
                     "passive_visual_state": "ember-marks:chest",
                     **hand_drawn_evidence()},
                    {"character": "red_metal",
                     "passive_phase": "expire-or-reset",
                     "evidence_status": "blocked",
                     "reason": "overheat demo not landed"},
                ],
            }
            batch_file = Path(tmp) / "batch.json"
            batch_file.write_text(json.dumps(batch))
            out = Path(tmp) / "out"
            code = cp.main(["--batch-file", str(batch_file),
                            "--output-dir", str(out), "--formats", "frames"])
            self.assertEqual(code, cp.EXIT_OK)
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["combo_hit_totals"]["wind_hashashin"], 4)
            combo = [e for e in manifest["matrix"]["entries"]
                     if e["action"] == "normal-combo"
                     and e["character"] == "fire_knight"][0]
            self.assertTrue(combo["combo_complete"])
            passives = manifest["character_passives"]
            self.assertEqual(passives["counts"],
                             {"present": 1, "missing": 13, "blocked": 1})
            active = [e for e in passives["entries"]
                      if e["character"] == "fire_knight"
                      and e["passive_phase"] == "active"][0]
            self.assertEqual(active["passive_name"], "Dấu lửa")
            self.assertEqual(active["hud_state"], "fire-marks:3 burning")
            entry_manifest = json.loads(
                (out / "passives" / "fire_knight" / "active"
                 / "manifest.json").read_text())
            self.assertEqual(entry_manifest["passive_phase"], "active")
            self.assertIn("hud=fire-marks:3 burning",
                          entry_manifest["frames"][0]["label"])


class InteractionMatrixTest(unittest.TestCase):
    def present_case(self, case, **kw):
        character = cp.INTERACTION_CASES[case][0]
        return {"interaction_case": case, "evidence_status": "present",
                "frames_dir": "frames/x",
                "animation_phases": list(cp.ANIMATION_PHASES),
                "hud_state": "hud:on", "passive_visual_state": "body:on",
                **hand_drawn_evidence(),
                "vfx_tags": [cp.VFX_TAGS[character][0]], **kw}

    def test_all_cases_default_missing_with_blocker(self):
        matrix = cp.build_interaction_matrix([])
        self.assertEqual(matrix["total"], 9)
        self.assertEqual(matrix["counts"],
                         {"present": 0, "missing": 9, "blocked": 0})
        cases = {e["interaction_case"] for e in matrix["entries"]}
        self.assertEqual(cases, {
            "fire-ember-trail", "fire-smoke-column", "wind-hit-crossup",
            "wind-miss-exposed", "wind-steer-skill2", "ground-armor-convert",
            "ground-move-retain-armor", "red-metal-heat-spend",
            "red-metal-overheat-vent"})
        for entry in matrix["entries"]:
            self.assertTrue(entry["blocker"])
            self.assertTrue(entry["next_milestone"])
            self.assertEqual(entry["frame_source"], "missing")
            self.assertEqual(entry["preview_type"], "missing")

    def test_complete_case_present_hit_and_miss(self):
        matrix = cp.build_interaction_matrix([
            self.present_case("wind-hit-crossup"),
            self.present_case("wind-miss-exposed"),
            self.present_case("red-metal-heat-spend"),
            self.present_case("ground-armor-convert"),
        ])
        self.assertEqual(matrix["counts"]["present"], 4)

    def test_missing_phase_or_hud_downgrades_to_blocked(self):
        for kw in ({"animation_phases": ["anticipation", "active"]},
                   {"hud_state": None},
                   {"passive_visual_state": None},
                   {"frame_source": "missing"},
                   {"vfx_tags": []},
                   {"preview_type": "missing"}):
            matrix = cp.build_interaction_matrix(
                [self.present_case("fire-ember-trail", **kw)])
            entry = [e for e in matrix["entries"]
                     if e["interaction_case"] == "fire-ember-trail"][0]
            self.assertEqual(entry["evidence_status"], "blocked", kw)
            self.assertTrue(entry["evidence_gaps"], kw)

    def test_invalid_interaction_entries_rejected(self):
        for entries in (
            [{"interaction_case": "fire-nuke"}],
            [{"interaction_case": "fire-ember-trail",
              "character": "red_metal"}],
            [self.present_case("fire-ember-trail",
                               vfx_tags=["wind-silver-cut"])],
            [self.present_case("fire-ember-trail",
                               animation_phases=["windup"])],
            [self.present_case("fire-ember-trail", frame_source="ai")],
            [{"interaction_case": "fire-ember-trail"},
             {"interaction_case": "fire-ember-trail"}],
        ):
            with self.assertRaises(cp.CaptureError):
                cp.build_interaction_matrix(entries)

    def test_vfx_tag_catalogue(self):
        self.assertEqual(set(cp.VFX_TAGS["fire_knight"]), {
            "fire-thin-trail", "fire-crescent", "fire-ring",
            "ember-trail", "heat-column"})
        self.assertEqual(set(cp.VFX_TAGS["wind_hashashin"]), {
            "wind-silver-cut", "afterimage", "ankle-wind",
            "wind-blade-spin", "vortex-column"})
        self.assertEqual(set(cp.VFX_TAGS["ground_monk"]), {
            "ground-hand-stone", "stone-shards", "ground-crack",
            "stone-dust", "stone-pillars"})
        self.assertEqual(set(cp.VFX_TAGS["red_metal"]), {
            "red-metal-piston-sparks", "heat-vents-color", "smoke-vent",
            "jetpack", "heat-shield", "charge-ring", "chest-core-open"})


class NearMatchHandDrawnTest(unittest.TestCase):
    def test_forbidden_frame_sources_fail_hard(self):
        for source in cp.FORBIDDEN_FRAME_SOURCES:
            with self.assertRaises(cp.CaptureError, msg=source):
                cp.build_roster_matrix([
                    {"character": "fire_knight", "action": "skill1",
                     "evidence_status": "present", "frames_dir": "frames/x",
                     **hand_drawn_evidence(frame_source=source)}])
            with self.assertRaises(cp.CaptureError, msg=source):
                cp.build_interaction_matrix([
                    {"interaction_case": "fire-ember-trail",
                     "evidence_status": "present", "frames_dir": "frames/x",
                     "animation_phases": list(cp.ANIMATION_PHASES),
                     "hud_state": "hud:on", "passive_visual_state": "body:on",
                     **hand_drawn_evidence(frame_source=source),
                     "vfx_tags": ["ember-trail"]}])
            with self.assertRaises(cp.CaptureError, msg=source):
                cp.build_passive_matrix([
                    {"character": "fire_knight", "passive_phase": "active",
                     "evidence_status": "present", "frames_dir": "frames/x",
                     "hud_state": "fire-marks:3",
                     **hand_drawn_evidence(frame_source=source)}])

    def test_near_match_pass_present_and_manifest_fields(self):
        matrix = cp.build_roster_matrix([
            {"character": "wind_hashashin", "action": "skill2",
             "evidence_status": "present", "frames_dir": "frames/wind",
             **hand_drawn_evidence()}])
        entry = [e for e in matrix["entries"]
                 if e["character"] == "wind_hashashin"
                 and e["action"] == "skill2"][0]
        self.assertEqual(entry["evidence_status"], "present")
        for field in ("character", "action", "animation_phase",
                      "gemini_reference", "near_match_status", "frame_source",
                      "identity_reference_frame", "drawn_frame", "vfx_tags",
                      "passive_name", "passive_visual_state", "hud_state",
                      "preview_type"):
            self.assertIn(field, entry)
        missing = [e for e in matrix["entries"]
                   if e["evidence_status"] == "missing"][0]
        self.assertEqual(missing["frame_source"], "missing")
        self.assertEqual(missing["near_match_status"], "missing")
        self.assertTrue(missing["blocker"])
        self.assertTrue(missing["next_milestone"])

    def test_near_match_fail_or_missing_downgrades(self):
        for kw in ({"near_match_status": "fail"},
                   {"near_match_status": "missing"},
                   {"gemini_reference": None},
                   {"animation_phase": None},
                   {"frame_source": "missing"},
                   {"identity_reference_frame": None},
                   {"drawn_frame": None},
                   {"preview_type": "missing"}):
            matrix = cp.build_roster_matrix([
                {"character": "ground_monk", "action": "skill1",
                 "evidence_status": "present", "frames_dir": "frames/gm",
                 **hand_drawn_evidence(**kw)}])
            entry = [e for e in matrix["entries"]
                     if e["character"] == "ground_monk"
                     and e["action"] == "skill1"][0]
            self.assertEqual(entry["evidence_status"], "blocked", kw)
            self.assertTrue(entry["evidence_gaps"], kw)

    def test_invalid_near_match_status_rejected(self):
        with self.assertRaises(cp.CaptureError):
            cp.build_roster_matrix([
                {"character": "red_metal", "action": "idle",
                 "near_match_status": "exact"}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
