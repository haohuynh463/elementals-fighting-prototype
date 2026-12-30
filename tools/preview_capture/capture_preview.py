#!/usr/bin/env python3
"""Preview capture harness for the Godot 4.3 game (Issue #141).

Exports a short, reproducible preview of real gameplay animation for review:
a PNG frame sequence from Godot Movie Maker mode, plus optional GIF / MP4 /
contact sheet, and a machine-readable ``manifest.json`` describing exactly
what was captured (head SHA if supplied, exact commands, frame/video/GIF/
contact-sheet paths, per-segment timestamps, character/action labels).

Roster scope (Lead amendments 2026-12-24): the harness serves the whole
roster -- Fire Knight, Wind Hashashin, Ground Monk and Red Metal
(``red_metal``, medium agile mech; heavy startup/recovery, stationary while
charging its beam, overheating loses jet/beam) -- across the actions
idle/move/jump/block-or-roll/normal-combo/Skill1/Skill2/ultimate/hit-or-KO.
Batch mode emits the full character x action matrix; entries without real
frames are recorded as ``missing``/``blocked`` with a reason. The harness
never fabricates frames and never claims a preview exists when the game did
not run.

Normal combo counts (Lead amendment 2026-12-24): Fire Knight 3 hits,
Wind Hashashin 4, Ground Monk 3, Red Metal 3. ``normal-combo`` entries
carry ``combo_hit_index``/``combo_hit_total``/``combo_hits`` so QA can
count every hit; a wrong declared total, a duplicate hit index, or a hit
index beyond the roster total is rejected, and a ``present`` entry missing
hits is downgraded to ``blocked`` with the missing indices listed.

Character passives (Lead amendments 2026-12-24, incl. Gemini critique):
Fire Knight "Dau lua" (fire marks), Wind Hashashin "Nhip gio" (wind
rhythm), Ground Monk "Quan tinh da" (stone inertia, supersedes "Than
da"), Red Metal "Nhiet dong co" (engine heat). Batch ``passives`` entries
cover accumulate/active/expire-or-reset per character with ``hud_state``;
a ``present`` passive entry without HUD state is downgraded to
``blocked`` -- preview evidence must show the passive on the HUD at
activation, while active, and at expiry/reset. (Names are stored with
full Vietnamese diacritics in PASSIVES below.)

Identity gate: entries carry ``source_identity_ref`` (original sprite/frame
reference, path and/or hash) and ``new_frame_ref`` so QA can compare new
frames side-by-side with the original at the same scale. A ``present`` entry
without identity references is flagged in the manifest, not silently passed.

Near-match + hand-drawn gate (Lead amendment 2026-12-24 23:34+07): the
Gemini description is a near-match target -- small detail deviations are
not a FAIL when the action reads clearly, the main anticipation/active/
recovery phases are present, the VFX fits the character and the original
identity is kept. But every animation frame used in game must be newly
hand-drawn for its own pose (``frame_source=newly_hand_drawn``); original/
avatar/old frames are identity references only and must never be stretched,
scaled, flipped, rotated, tweened, warped or morphed into animation frames.
Manifest records carry ``gemini_reference``, ``near_match_status``,
``identity_reference_frame`` and ``drawn_frame`` alongside the legacy
``source_identity_ref``/``new_frame_ref`` aliases.

Godot notes (4.3 Movie Maker): ``--write-movie frame.png`` writes
``frame00000000.png``, ``frame00000001.png``, ... plus ``frame.wav``;
``--fixed-fps`` pins the recording rate and ``--quit-after`` stops after N
frames. ``--headless`` uses a dummy renderer and can produce blank frames,
so on Linux the default display mode wraps Godot in ``xvfb-run`` when it is
available; ``--display headless`` is explicit opt-in and is warned about in
the manifest.

Exit codes: 0 ok; 2 setup error (missing Godot/project/ffmpeg when required);
3 capture ran but produced no frames; 4 frames exist but an encode step
failed (frame sequence fallback is still in the manifest); 5 invalid
arguments or batch file. A manifest is written on every path that gets as
far as resolving the output directory, including failures.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROSTER = [
    ("fire_knight", "Fire Knight"),
    ("wind_hashashin", "Wind Hashashin"),
    ("ground_monk", "Ground Monk"),
    ("red_metal", "Red Metal"),
    ("rion", "Rion"),
]
ACTIONS = [
    "idle",
    "move",
    "jump",
    "block-or-roll",
    "normal-combo",
    "skill1",
    "skill2",
    "ultimate",
    "hit-or-ko",
    "fight",
]
EVIDENCE_STATUSES = ("present", "missing", "blocked")
# Normal-combo hit totals per character (one normal button, repeated
# presses inside the combo window; reset rules live in game/docs).
COMBO_HIT_TOTALS = {
    "fire_knight": 3,
    "wind_hashashin": 4,
    "ground_monk": 3,
    "red_metal": 3,
    "rion": 4,
}
# Character passives: id -> (passive_name, interaction note for QA labels).
PASSIVES = {
    "fire_knight": ("Dấu lửa",
                    "marks accumulate on hit, full marks burn, combo hit 3 "
                    "detonates and leaves a short ember trail"),
    "wind_hashashin": ("Nhịp gió",
                       "hits/dashes build rhythm (speed, Skill1 cooldown); "
                       "combo hit 4 crosses behind only if previous hit landed"),
    "ground_monk": ("Quán tính đá",
                    "standing/blocking builds stone armor; final combo hit "
                    "or Skill1 converts armor to shockwave/counter"),
    "red_metal": ("Nhiệt động cơ",
                  "skills build heat; normal hits spend heat for close "
                  "pressure; overheat loses jet/beam and vents heat nearby"),
    "rion": ("Quá Tải",
             "hover/Skill 3 build Overload; shield converts to healing; "
             "100% normal Overload triggers 5s Overheat lockout"),
}
PASSIVE_PHASES = ("accumulate", "active", "expire-or-reset")
ANIMATION_PHASES = ("anticipation", "active", "recovery")
FRAME_SOURCES = ("newly_hand_drawn", "missing")
# Forbidden frame sources: transformed/reused old frames are a hard FAIL,
# never a downgrade. Legacy "original"/"added" are rejected too so old
# batch files cannot silently pass the hand-drawn gate.
FORBIDDEN_FRAME_SOURCES = ("original_reused", "transformed_old_frame",
                           "stretched", "scaled", "flipped", "rotated",
                           "tween_substitute", "warped", "morphed",
                           "original", "added")
NEAR_MATCH_STATUSES = ("pass", "fail", "missing")
PREVIEW_TYPES = ("video", "gif", "contact_sheet", "missing")
# Skill/passive interaction cases (Gemini critique fix, Lead 2026-12-24):
# case -> (character, action, what QA must see)
INTERACTION_CASES = {
    "fire-ember-trail": ("fire_knight", "normal-combo",
                         "combo hit 3 leaves a short ember trail on the ground"),
    "fire-smoke-column": ("fire_knight", "skill2",
                          "heat/smoke column at the planted sword punishes early jumps"),
    "wind-hit-crossup": ("wind_hashashin", "normal-combo",
                         "combo hit 4 crosses behind only if previous hit landed"),
    "wind-miss-exposed": ("wind_hashashin", "normal-combo",
                          "combo whiff stops in front, flank exposed"),
    "wind-steer-skill2": ("wind_hashashin", "skill2",
                          "wind blade steers slightly with held direction"),
    "ground-armor-convert": ("ground_monk", "normal-combo",
                             "final combo hit / Skill1 converts armor to shockwave"),
    "ground-move-retain-armor": ("ground_monk", "move",
                                 "moving does not wipe stone armor"),
    "red-metal-heat-spend": ("red_metal", "normal-combo",
                             "normal hits spend heat for close pressure"),
    "red-metal-overheat-vent": ("red_metal", "skill1",
                                "overheat: flank exposed, vents smoke/heat nearby"),
}
# Animation/VFX tags per character (Gemini animation/VFX spec, Lead 2026-12-24)
VFX_TAGS = {
    "fire_knight": ("fire-thin-trail", "fire-crescent", "fire-ring",
                    "ember-trail", "heat-column"),
    "wind_hashashin": ("wind-silver-cut", "afterimage", "ankle-wind",
                       "wind-blade-spin", "vortex-column"),
    "ground_monk": ("ground-hand-stone", "stone-shards", "ground-crack",
                    "stone-dust", "stone-pillars"),
    "red_metal": ("red-metal-piston-sparks", "heat-vents-color", "smoke-vent",
                  "jetpack", "heat-shield", "charge-ring", "chest-core-open"),
    "rion": ("red-electricity", "fist-trail", "impact", "laser-beam",
             "shield-hex", "thruster-flame", "core-beam", "transform-burst",
             "overheat-smoke-sparks"),
}
FORMATS = ("frames", "gif", "mp4", "contact-sheet")
EXIT_OK = 0
EXIT_SETUP = 2
EXIT_NO_FRAMES = 3
EXIT_ENCODE = 4
EXIT_INVALID = 5


class CaptureError(Exception):
    def __init__(self, message: str, exit_code: int):
        super().__init__(message)
        self.exit_code = exit_code


def character_name(character_id: str) -> str:
    return dict(ROSTER).get(character_id, character_id)


def find_tool(explicit: str | None, env_var: str, names: tuple[str, ...]) -> str | None:
    if explicit:
        return explicit if Path(explicit).exists() or shutil.which(explicit) else None
    env_bin = os.environ.get(env_var)
    if env_bin:
        return env_bin if Path(env_bin).exists() or shutil.which(env_bin) else None
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def png_dimensions(path: Path) -> tuple[int, int] | None:
    """Width/height from the PNG IHDR chunk, stdlib only."""
    try:
        with path.open("rb") as fh:
            header = fh.read(24)
    except OSError:
        return None
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", header[16:24])
    return width, height


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_frames(frames_dir: Path, pattern: str = "*.png") -> list[Path]:
    if not frames_dir.is_dir():
        return []
    return sorted(p for p in frames_dir.glob(pattern) if p.is_file())


def parse_segment(spec: str) -> dict:
    """`label:start_frame:end_frame` (end exclusive)."""
    parts = spec.rsplit(":", 2)
    if len(parts) != 3 or not parts[0]:
        raise CaptureError(f"invalid --segment {spec!r}, want label:start:end", EXIT_INVALID)
    label, start, end = parts
    try:
        start_i, end_i = int(start), int(end)
    except ValueError:
        raise CaptureError(f"invalid --segment frames in {spec!r}", EXIT_INVALID) from None
    if start_i < 0 or end_i <= start_i:
        raise CaptureError(f"invalid --segment range in {spec!r}", EXIT_INVALID)
    return {"label": label, "start_frame": start_i, "end_frame": end_i}


def segment_timestamps(segments: list[dict], fps: int, frame_count: int) -> list[dict]:
    out = []
    for seg in segments:
        if seg["end_frame"] > frame_count:
            raise CaptureError(
                f"segment {seg['label']!r} ends at frame {seg['end_frame']} "
                f"but only {frame_count} frames were captured",
                EXIT_INVALID,
            )
        out.append(
            {
                **seg,
                "start_s": round(seg["start_frame"] / fps, 3),
                "end_s": round(seg["end_frame"] / fps, 3),
            }
        )
    return out


def contact_sheet_layout(count: int, columns: int, thumb_w: int, thumb_h: int,
                         label_h: int = 18) -> dict:
    """Grid geometry for a labeled contact sheet (pure, unit-tested)."""
    if count < 1 or columns < 1:
        raise CaptureError("contact sheet needs count>=1 and columns>=1", EXIT_INVALID)
    rows = (count + columns - 1) // columns
    cells = [
        {
            "index": i,
            "row": i // columns,
            "col": i % columns,
            "x": (i % columns) * thumb_w,
            "y": (i // columns) * (thumb_h + label_h),
        }
        for i in range(count)
    ]
    return {
        "columns": columns,
        "rows": rows,
        "thumb_width": thumb_w,
        "thumb_height": thumb_h,
        "label_height": label_h,
        "sheet_width": columns * thumb_w,
        "sheet_height": rows * (thumb_h + label_h),
        "cells": cells,
    }


def identity_pair_layout(source_dims: tuple[int, int] | None,
                         new_dims: tuple[int, int] | None,
                         target_height: int = 256) -> dict:
    """Side-by-side original-vs-new layout at the SAME scale (identity gate).

    Both images are scaled by one shared factor so neither is stretched
    relative to the other; QA compares design/palette/silhouette/proportions
    without a scale trick hiding a mismatch.
    """
    if not source_dims or not new_dims:
        return {"status": "unknown-dimensions", "source": source_dims, "new": new_dims}
    scale = target_height / max(source_dims[1], new_dims[1])
    return {
        "status": "ok",
        "shared_scale": round(scale, 6),
        "source": {"width": source_dims[0], "height": source_dims[1],
                   "scaled_width": round(source_dims[0] * scale),
                   "scaled_height": round(source_dims[1] * scale), "x": 0},
        "new": {"width": new_dims[0], "height": new_dims[1],
                "scaled_width": round(new_dims[0] * scale),
                "scaled_height": round(new_dims[1] * scale),
                "x": round(source_dims[0] * scale)},
    }


def validate_combo(character: str, entry: dict, status: str) -> dict:
    """Combo-hit fields for a normal-combo entry (Lead amendment).

    Rejects a declared total that differs from the roster total, duplicate
    hit indices, and indices beyond the total (extra hits). Missing hits
    are listed; the caller downgrades a ``present`` entry that is missing
    hits to ``blocked`` so QA never counts an incomplete combo as present.
    """
    total = COMBO_HIT_TOTALS[character]
    declared = entry.get("combo_hit_total", total)
    if declared != total:
        raise CaptureError(
            f"combo_hit_total {declared!r} for {character} != roster total {total}",
            EXIT_INVALID)
    hits = []
    for raw in entry.get("combo_hits", []):
        hit = {"combo_hit_index": raw} if isinstance(raw, int) else dict(raw)
        index = hit.get("combo_hit_index")
        if not isinstance(index, int) or isinstance(index, bool):
            raise CaptureError(
                f"combo hit without integer combo_hit_index: {raw!r}", EXIT_INVALID)
        if index < 1 or index > total:
            raise CaptureError(
                f"combo_hit_index {index} out of range 1..{total} for {character} "
                "(extra hit beyond the roster combo)", EXIT_INVALID)
        hit_status = hit.get("evidence_status", status)
        if hit_status not in EVIDENCE_STATUSES:
            raise CaptureError(
                f"invalid combo hit evidence_status {hit_status!r}", EXIT_INVALID)
        hits.append({"combo_hit_index": index,
                     "combo_hit_total": total,
                     "evidence_status": hit_status,
                     "label": hit.get("label")})
    indices = [h["combo_hit_index"] for h in hits]
    if len(set(indices)) != len(indices):
        raise CaptureError(
            f"duplicate combo_hit_index for {character}: {sorted(indices)}",
            EXIT_INVALID)
    hits.sort(key=lambda h: h["combo_hit_index"])
    present_indices = {h["combo_hit_index"] for h in hits
                       if h["evidence_status"] == "present"}
    missing = [i for i in range(1, total + 1) if i not in present_indices]
    return {"combo_hit_total": total, "combo_hits": hits,
            "combo_hits_missing": missing,
            "combo_complete": not missing}


def build_passive_matrix(entries: list[dict]) -> dict:
    """Character-passive matrix: 4 characters x 3 phases, default missing.

    Each record carries character/passive_name/passive_phase/hud_state/
    evidence_status. A ``present`` entry must reference real frames/output
    and a non-empty ``hud_state`` (the HUD must show the passive); missing
    HUD state downgrades it to ``blocked`` instead of silently passing.
    """
    seen: dict[tuple[str, str], dict] = {}
    for entry in entries:
        character = entry.get("character")
        phase = entry.get("passive_phase")
        status = entry.get("evidence_status", "missing")
        if character not in PASSIVES:
            raise CaptureError(f"unknown character {character!r}", EXIT_INVALID)
        if phase not in PASSIVE_PHASES:
            raise CaptureError(f"unknown passive_phase {phase!r}", EXIT_INVALID)
        if status not in EVIDENCE_STATUSES:
            raise CaptureError(f"invalid evidence_status {status!r}", EXIT_INVALID)
        passive_name, interaction = PASSIVES[character]
        if entry.get("passive_name") not in (None, passive_name):
            raise CaptureError(
                f"passive_name {entry.get('passive_name')!r} != {passive_name!r} "
                f"for {character}", EXIT_INVALID)
        key = (character, phase)
        if key in seen:
            raise CaptureError(
                f"duplicate passive entry {character}/{phase}", EXIT_INVALID)
        if status == "present" and not (entry.get("frames_dir")
                                         or entry.get("output_dir")):
            raise CaptureError(
                f"present passive {character}/{phase} has no frames_dir/output_dir",
                EXIT_INVALID)
        record = {
            "character": character,
            "character_name": character_name(character),
            "action": entry.get("action", "idle"),
            "animation_phase": entry.get("animation_phase"),
            "passive_name": passive_name,
            "passive_interaction": interaction,
            "passive_phase": phase,
            "hud_state": entry.get("hud_state"),
            "passive_visual_state": entry.get("passive_visual_state"),
            "frame_source": validate_frame_source(
                entry.get("frame_source", "missing")),
            **evidence_fields(entry),
            "vfx_tags": validate_vfx_tags(character, entry.get("vfx_tags")),
            "preview_type": entry.get("preview_type", "missing"),
            "blocker": entry.get("blocker") or entry.get("reason"),
            "next_milestone": entry.get("next_milestone"),
            "evidence_status": status,
            "reason": entry.get("reason"),
            "output_dir": entry.get("output_dir"),
        }
        if record["preview_type"] not in PREVIEW_TYPES:
            raise CaptureError(
                f"invalid preview_type {record['preview_type']!r}", EXIT_INVALID)
        if status == "present":
            gaps = present_evidence_gaps(record, require_phase=False)
            if not record["hud_state"]:
                gaps.append("hud_state")
                record["hud_state_missing"] = True
            if gaps:
                record["evidence_status"] = "blocked"
                record["evidence_gaps"] = gaps
                record["reason"] = ("present passive evidence missing "
                                    + ", ".join(gaps))
                record["blocker"] = record["reason"]
        seen[key] = record
    matrix = []
    counts = {status: 0 for status in EVIDENCE_STATUSES}
    for character, name in ROSTER:
        passive_name, interaction = PASSIVES[character]
        for phase in PASSIVE_PHASES:
            record = seen.get((character, phase)) or {
                "character": character,
                "character_name": name,
                "passive_name": passive_name,
                "passive_interaction": interaction,
                "passive_phase": phase,
                "hud_state": None,
                "passive_visual_state": None,
                "frame_source": "missing",
                **evidence_fields({}),
                "vfx_tags": [],
                "preview_type": "missing",
                "blocker": "no batch entry supplied",
                "next_milestone": "capture real game preview for this passive",
                "evidence_status": "missing",
                "reason": "no batch entry supplied",
                "output_dir": None,
            }
            counts[record["evidence_status"]] += 1
            matrix.append(record)
    return {"entries": matrix, "counts": counts, "total": len(matrix)}


def validate_vfx_tags(character: str, tags) -> list:
    tags = list(tags or [])
    unknown = [t for t in tags if t not in VFX_TAGS[character]]
    if unknown:
        raise CaptureError(
            f"unknown vfx_tags {unknown} for {character}; "
            f"choose from {list(VFX_TAGS[character])}", EXIT_INVALID)
    return tags


def validate_frame_source(frame_source) -> str:
    if frame_source in FORBIDDEN_FRAME_SOURCES:
        raise CaptureError(
            f"frame_source {frame_source!r} FAILs the hand-drawn gate: "
            "every animation frame must be newly_hand_drawn; original/old "
            "frames are identity references only, never stretched/scaled/"
            "flipped/rotated/tweened/warped/morphed into animation",
            EXIT_INVALID)
    if frame_source not in FRAME_SOURCES:
        raise CaptureError(f"invalid frame_source {frame_source!r}",
                           EXIT_INVALID)
    return frame_source


def evidence_fields(entry: dict) -> dict:
    """Near-match/hand-drawn manifest fields (with legacy aliases synced)."""
    near_match_status = entry.get("near_match_status", "missing")
    if near_match_status not in NEAR_MATCH_STATUSES:
        raise CaptureError(
            f"invalid near_match_status {near_match_status!r}", EXIT_INVALID)
    identity = (entry.get("identity_reference_frame")
                or entry.get("source_identity_ref"))
    drawn = entry.get("drawn_frame") or entry.get("new_frame_ref")
    return {
        "gemini_reference": entry.get("gemini_reference"),
        "near_match_status": near_match_status,
        "identity_reference_frame": identity,
        "drawn_frame": drawn,
        "source_identity_ref": identity,
        "new_frame_ref": drawn,
    }


def present_evidence_gaps(record: dict, *, require_phase: bool = True) -> list:
    """Gaps that downgrade a ``present`` entry to ``blocked`` (never pass)."""
    gaps = []
    if require_phase and not record.get("animation_phase"):
        gaps.append("animation_phase")
    if record.get("near_match_status") != "pass":
        gaps.append(f"near_match_status={record.get('near_match_status')}")
    if not record.get("gemini_reference"):
        gaps.append("gemini_reference")
    if record.get("frame_source") != "newly_hand_drawn":
        gaps.append("frame_source=newly_hand_drawn")
    if not record.get("identity_reference_frame"):
        gaps.append("identity_reference_frame")
    if not record.get("drawn_frame"):
        gaps.append("drawn_frame")
    return gaps


def build_interaction_matrix(entries: list[dict]) -> dict:
    """Skill/passive interaction cases (Gemini fix): 9 cases, default missing.

    Each record carries character/action/animation_phase(s)/passive_name/
    interaction_case/hud_state plus frame_source/vfx_tags/
    passive_visual_state/preview_type and blocker/next_milestone when not
    present. A ``present`` case must show all animation phases
    (anticipation/active/recovery), HUD + on-body passive visual state, a
    newly_hand_drawn frame source with near-match pass vs the Gemini
    reference, VFX tags and a real preview type;
    anything missing downgrades it to ``blocked`` with the gaps listed --
    never a silent pass, never a fabricated frame.
    """
    seen: dict[str, dict] = {}
    for entry in entries:
        case = entry.get("interaction_case")
        if case not in INTERACTION_CASES:
            raise CaptureError(f"unknown interaction_case {case!r}", EXIT_INVALID)
        if case in seen:
            raise CaptureError(f"duplicate interaction_case {case}", EXIT_INVALID)
        character, action, expectation = INTERACTION_CASES[case]
        if entry.get("character") not in (None, character):
            raise CaptureError(
                f"interaction_case {case} belongs to {character}, "
                f"not {entry.get('character')!r}", EXIT_INVALID)
        status = entry.get("evidence_status", "missing")
        if status not in EVIDENCE_STATUSES:
            raise CaptureError(f"invalid evidence_status {status!r}", EXIT_INVALID)
        phases = entry.get("animation_phases") or (
            [entry["animation_phase"]] if entry.get("animation_phase") else [])
        bad_phases = [ph for ph in phases if ph not in ANIMATION_PHASES]
        if bad_phases:
            raise CaptureError(f"unknown animation_phase {bad_phases}",
                               EXIT_INVALID)
        frame_source = validate_frame_source(entry.get("frame_source", "missing"))
        preview_type = entry.get("preview_type", "missing")
        if preview_type not in PREVIEW_TYPES:
            raise CaptureError(f"invalid preview_type {preview_type!r}",
                               EXIT_INVALID)
        if status == "present" and not (entry.get("frames_dir")
                                         or entry.get("output_dir")):
            raise CaptureError(
                f"present interaction {case} has no frames_dir/output_dir",
                EXIT_INVALID)
        record = {
            "character": character,
            "character_name": character_name(character),
            "action": entry.get("action", action),
            "animation_phases": phases,
            "animation_phases_missing": [ph for ph in ANIMATION_PHASES
                                         if ph not in phases],
            "passive_name": PASSIVES[character][0],
            "interaction_case": case,
            "interaction_expectation": expectation,
            "hud_state": entry.get("hud_state"),
            "passive_visual_state": entry.get("passive_visual_state"),
            "frame_source": frame_source,
            **evidence_fields(entry),
            "vfx_tags": validate_vfx_tags(character, entry.get("vfx_tags")),
            "preview_type": preview_type,
            "evidence_status": status,
            "blocker": entry.get("blocker") or entry.get("reason"),
            "next_milestone": entry.get("next_milestone"),
            "output_dir": entry.get("output_dir"),
        }
        if status == "present":
            gaps = []
            if record["animation_phases_missing"]:
                gaps.append(f"animation phases {record['animation_phases_missing']}")
            if not record["hud_state"]:
                gaps.append("hud_state")
            if not record["passive_visual_state"]:
                gaps.append("passive_visual_state")
            gaps.extend(present_evidence_gaps(
                {**record, "animation_phase": phases[0] if phases else None},
                require_phase=False))
            if not record["vfx_tags"]:
                gaps.append("vfx_tags")
            if preview_type == "missing":
                gaps.append("preview_type")
            if gaps:
                record["evidence_status"] = "blocked"
                record["evidence_gaps"] = gaps
                record["blocker"] = ("present interaction evidence missing "
                                     + ", ".join(gaps))
        elif not record["blocker"]:
            record["blocker"] = "no batch entry supplied"
            record["next_milestone"] = record["next_milestone"] or (
                "capture real game preview for this interaction case")
        seen[case] = record
    matrix = []
    counts = {status: 0 for status in EVIDENCE_STATUSES}
    for case, (character, action, expectation) in INTERACTION_CASES.items():
        record = seen.get(case) or {
            "character": character,
            "character_name": character_name(character),
            "action": action,
            "animation_phases": [],
            "animation_phases_missing": list(ANIMATION_PHASES),
            "passive_name": PASSIVES[character][0],
            "interaction_case": case,
            "interaction_expectation": expectation,
            "hud_state": None,
            "passive_visual_state": None,
            "frame_source": "missing",
            **evidence_fields({}),
            "vfx_tags": [],
            "preview_type": "missing",
            "evidence_status": "missing",
            "blocker": "no batch entry supplied",
            "next_milestone": "capture real game preview for this interaction case",
            "output_dir": None,
        }
        counts[record["evidence_status"]] += 1
        matrix.append(record)
    return {"entries": matrix, "counts": counts, "total": len(matrix)}


def build_roster_matrix(entries: list[dict]) -> dict:
    """Full roster x action matrix; absent entries default to ``missing``.

    Raises CaptureError on unknown character/action, duplicate entries, bad
    evidence_status, or a ``present`` entry with no frames/output reference.
    A ``present`` entry missing identity references is kept but flagged via
    ``identity_ref_missing`` so QA sees the gap instead of a silent pass.
    """
    seen: dict[tuple[str, str], dict] = {}
    for entry in entries:
        character = entry.get("character")
        action = entry.get("action")
        status = entry.get("evidence_status", "missing")
        if character not in dict(ROSTER):
            raise CaptureError(f"unknown character {character!r}", EXIT_INVALID)
        if action not in ACTIONS:
            raise CaptureError(f"unknown action {action!r}", EXIT_INVALID)
        if status not in EVIDENCE_STATUSES:
            raise CaptureError(f"invalid evidence_status {status!r}", EXIT_INVALID)
        key = (character, action)
        if key in seen:
            raise CaptureError(f"duplicate batch entry {character}/{action}", EXIT_INVALID)
        if status == "present" and not (entry.get("frames_dir") or entry.get("output_dir")):
            raise CaptureError(
                f"present entry {character}/{action} has no frames_dir/output_dir",
                EXIT_INVALID,
            )
        frame_source = validate_frame_source(entry.get("frame_source", "missing"))
        preview_type = entry.get("preview_type", "missing")
        if preview_type not in PREVIEW_TYPES:
            raise CaptureError(f"invalid preview_type {preview_type!r}",
                               EXIT_INVALID)
        animation_phase = entry.get("animation_phase")
        if animation_phase not in (None, *ANIMATION_PHASES):
            raise CaptureError(f"unknown animation_phase {animation_phase!r}",
                               EXIT_INVALID)
        record = {
            "character": character,
            "character_name": character_name(character),
            "action": action,
            "animation_phase": animation_phase,
            "frame_source": frame_source,
            **evidence_fields(entry),
            "vfx_tags": validate_vfx_tags(character, entry.get("vfx_tags")),
            "passive_name": PASSIVES[character][0],
            "passive_visual_state": entry.get("passive_visual_state"),
            "hud_state": entry.get("hud_state"),
            "preview_type": preview_type,
            "blocker": entry.get("blocker") or entry.get("reason"),
            "next_milestone": entry.get("next_milestone"),
            "evidence_status": status,
            "reason": entry.get("reason"),
            "output_dir": entry.get("output_dir"),
        }
        if status == "present":
            if not (record["identity_reference_frame"]
                    and record["drawn_frame"]):
                record["identity_ref_missing"] = True
            gaps = present_evidence_gaps(record)
            if preview_type == "missing":
                gaps.append("preview_type")
            if gaps:
                record["evidence_status"] = "blocked"
                record["evidence_gaps"] = gaps
                record["blocker"] = ("present roster evidence missing "
                                     + ", ".join(gaps))
                record["next_milestone"] = record["next_milestone"] or (
                    "supply newly hand-drawn frames + near-match preview "
                    "evidence for this action")
        if action == "normal-combo":
            record.update(validate_combo(character, entry, status))
            if status == "present" and record["combo_hits_missing"]:
                record["evidence_status"] = "blocked"
                combo_reason = (
                    "present normal-combo missing hit(s) "
                    f"{record['combo_hits_missing']} of "
                    f"{record['combo_hit_total']}; QA cannot count the full combo")
                record["reason"] = combo_reason
                record.setdefault("evidence_gaps", []).append(
                    f"combo_hits_missing={record['combo_hits_missing']}")
                record["blocker"] = record.get("blocker") or combo_reason
        seen[key] = record
    matrix = []
    counts = {status: 0 for status in EVIDENCE_STATUSES}
    for character, name in ROSTER:
        for action in ACTIONS:
            record = seen.get((character, action)) or {
                "character": character,
                "character_name": name,
                "action": action,
                "animation_phase": None,
                "frame_source": "missing",
                **evidence_fields({}),
                "vfx_tags": [],
                "passive_name": PASSIVES[character][0],
                "passive_visual_state": None,
                "hud_state": None,
                "preview_type": "missing",
                "blocker": "no batch entry supplied",
                "next_milestone": "capture real game preview for this action",
                "evidence_status": "missing",
                "reason": "no batch entry supplied",
                "output_dir": None,
            }
            if action == "normal-combo" and "combo_hit_total" not in record:
                total = COMBO_HIT_TOTALS[character]
                record.update(combo_hit_total=total, combo_hits=[],
                              combo_hits_missing=list(range(1, total + 1)),
                              combo_complete=False)
            counts[record["evidence_status"]] += 1
            matrix.append(record)
    return {"entries": matrix, "counts": counts, "total": len(matrix)}


def build_godot_command(godot: str, project: Path, frames_dir: Path, *,
                        scene: str | None, frames: int, fps: int,
                        resolution: str | None, display: str,
                        demo_args: list[str]) -> list[str]:
    """Movie Maker PNG-sequence command; display wrapping is explicit."""
    cmd: list[str] = []
    if display == "xvfb":
        cmd += ["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24"]
    cmd += [godot]
    if display == "headless":
        cmd += ["--headless"]
    cmd += ["--path", str(project)]
    if scene:
        cmd += [scene]
    cmd += [
        "--write-movie", str(frames_dir / "frame.png"),
        "--fixed-fps", str(fps),
        "--quit-after", str(frames),
    ]
    if resolution:
        cmd += ["--resolution", resolution]
    if demo_args:
        cmd += ["--", *demo_args]
    return cmd


def resolve_display(requested: str) -> tuple[str, list[str]]:
    warnings: list[str] = []
    if requested == "auto":
        if shutil.which("xvfb-run"):
            return "xvfb", warnings
        warnings.append("xvfb-run not found; running Godot without a virtual "
                        "display -- rendering may fail or produce blank frames")
        return "none", warnings
    if requested == "xvfb" and not shutil.which("xvfb-run"):
        raise CaptureError("--display xvfb but xvfb-run not found on PATH", EXIT_SETUP)
    if requested == "headless":
        warnings.append("--headless uses a dummy renderer; frames may be blank. "
                        "Prefer --display xvfb for real preview evidence")
    return requested, warnings


def run_command(cmd: list[str], timeout: int) -> dict:
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {
            "command": cmd,
            "returncode": proc.returncode,
            "stdout_tail": proc.stdout[-2000:],
            "stderr_tail": proc.stderr[-2000:],
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
    except subprocess.TimeoutExpired:
        return {"command": cmd, "returncode": 124, "stdout_tail": "",
                "stderr_tail": f"timeout after {timeout}s",
                "duration_ms": round((time.monotonic() - started) * 1000)}
    except OSError as exc:
        return {"command": cmd, "returncode": 127, "stdout_tail": "",
                "stderr_tail": str(exc),
                "duration_ms": round((time.monotonic() - started) * 1000)}


def encode_with_ffmpeg(ffmpeg: str, frames: list[Path], fps: int,
                       output_dir: Path, formats: list[str],
                       character: str, action: str, timeout: int) -> tuple[dict, list[dict]]:
    """GIF/MP4/contact-sheet from a PNG sequence; frames stay the fallback."""
    outputs: dict[str, str] = {}
    runs: list[dict] = []
    if not frames:
        return outputs, runs
    first = frames[0]
    match = re.search(r"(\d+)(\.png)$", first.name)
    if match:
        digits = len(match.group(1))
        pattern = str(first.parent / (first.name[: match.start(1)] + f"%0{digits}d.png"))
        start_number = int(match.group(1))
    else:
        pattern = str(first.parent / "*.png")
        start_number = 0
    base = f"{character}_{action}"
    if "gif" in formats:
        gif = output_dir / f"{base}.gif"
        cmd = [ffmpeg, "-y", "-framerate", str(fps), "-start_number", str(start_number),
               "-i", pattern, "-vf", "scale=640:-1:flags=lanczos", str(gif)]
        run = run_command(cmd, timeout)
        runs.append(run)
        if run["returncode"] == 0 and gif.exists():
            outputs["gif"] = str(gif)
    if "mp4" in formats:
        mp4 = output_dir / f"{base}.mp4"
        cmd = [ffmpeg, "-y", "-framerate", str(fps), "-start_number", str(start_number),
               "-i", pattern, "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(mp4)]
        run = run_command(cmd, timeout)
        runs.append(run)
        if run["returncode"] == 0 and mp4.exists():
            outputs["mp4"] = str(mp4)
    if "contact-sheet" in formats:
        sheet = output_dir / f"{base}_contact_sheet.png"
        columns = 6
        step = max(1, len(frames) // 24)
        rows = max(1, (min(len(frames), 24) + columns - 1) // columns)
        vf = (f"select='not(mod(n\\,{step}))',scale=320:-1,"
              f"tile={columns}x{rows}:margin=4:padding=4")
        cmd = [ffmpeg, "-y", "-framerate", str(fps), "-start_number", str(start_number),
               "-i", pattern, "-vf", vf, "-frames:v", "1", str(sheet)]
        run = run_command(cmd, timeout)
        runs.append(run)
        if run["returncode"] == 0 and sheet.exists():
            outputs["contact_sheet"] = str(sheet)
            outputs["contact_sheet_note"] = (
                "ffmpeg tile (unlabeled pixels); per-frame labels/timestamps "
                "are in manifest segments/frames"
            )
    return outputs, runs


def labeled_contact_sheet(frames: list[Path], labels: list[str], sheet: Path,
                          columns: int = 6, thumb_w: int = 320) -> bool:
    """Labeled sheet via Pillow when available; False => caller falls back."""
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except ImportError:
        return False
    if len(frames) > 24:
        picks = sorted({round(i * (len(frames) - 1) / 23) for i in range(24)})
        sample = [frames[i] for i in picks]
        sample_labels = [labels[i] for i in picks]
    else:
        sample, sample_labels = frames, labels
    thumbs = []
    for frame in sample:
        with Image.open(frame) as img:
            img = img.convert("RGB")
            ratio = thumb_w / img.width
            thumbs.append(img.resize((thumb_w, max(1, round(img.height * ratio)))))
    thumb_h = max(t.height for t in thumbs)
    layout = contact_sheet_layout(len(thumbs), columns, thumb_w, thumb_h)
    canvas = Image.new("RGB", (layout["sheet_width"], layout["sheet_height"]), (24, 24, 24))
    draw = ImageDraw.Draw(canvas)
    for thumb, cell, label in zip(thumbs, layout["cells"], sample_labels):
        canvas.paste(thumb, (cell["x"], cell["y"]))
        draw.text((cell["x"] + 4, cell["y"] + thumb_h + 3), label, fill=(255, 255, 255))
    sheet.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(sheet)
    return True


def frame_records(frames: list[Path], fps: int, character: str, action: str,
                  label_suffix: str = "") -> list[dict]:
    records = []
    for index, frame in enumerate(frames):
        dims = png_dimensions(frame)
        records.append({
            "index": index,
            "path": str(frame),
            "label": f"{character_name(character)} {action}{label_suffix} f{index}",
            "timestamp_s": round(index / fps, 3),
            "width": dims[0] if dims else None,
            "height": dims[1] if dims else None,
            "bytes": frame.stat().st_size,
            "sha256": sha256_file(frame),
        })
    return records


def write_manifest(output_dir: Path, manifest: dict) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "manifest.json"
    path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return path


def base_manifest(args: argparse.Namespace, started: float) -> dict:
    return {
        "tool": "tools/preview_capture/capture_preview.py",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "head_sha": args.head_sha,
        "character": args.character,
        "character_name": character_name(args.character),
        "action": args.action,
        "label": args.label,
        "combo_hit_index": getattr(args, "combo_hit_index", None),
        "combo_hit_total": (COMBO_HIT_TOTALS[args.character]
                            if args.action == "normal-combo" else None),
        "passive_name": PASSIVES[args.character][0],
        "passive_phase": getattr(args, "passive_phase", None),
        "hud_state": getattr(args, "hud_state", None),
        "animation_phase": getattr(args, "animation_phase", None),
        "interaction_case": getattr(args, "interaction_case", None),
        "frame_source": getattr(args, "frame_source", "missing"),
        "gemini_reference": getattr(args, "gemini_reference", None),
        "near_match_status": getattr(args, "near_match_status", "missing"),
        "identity_reference_frame": (
            getattr(args, "identity_reference_frame", None)
            or args.source_identity_ref),
        "drawn_frame": (getattr(args, "drawn_frame", None)
                        or args.new_frame_ref),
        "vfx_tags": list(getattr(args, "vfx_tag", []) or []),
        "passive_visual_state": getattr(args, "passive_visual_state", None),
        "preview_type": getattr(args, "preview_type", "missing"),
        "blocker": getattr(args, "blocker", None),
        "next_milestone": getattr(args, "next_milestone", None),
        "source_identity_ref": args.source_identity_ref,
        "new_frame_ref": args.new_frame_ref,
        "fps": args.fps,
        "requested_frames": args.frames,
        "formats": args.formats,
        "warnings": [],
        "commands": [],
        "outputs": {},
        "overhead_ms": round((time.monotonic() - started) * 1000),
    }


def process_frames(args: argparse.Namespace, frames: list[Path], output_dir: Path,
                   manifest: dict, source: str) -> int:
    """Shared tail: records, segments, encodes, manifest. Returns exit code."""
    manifest["source"] = source
    manifest["frame_count"] = len(frames)
    manifest["duration_s"] = round(len(frames) / args.fps, 3) if frames else 0
    suffix = ""
    if args.action == "normal-combo" and getattr(args, "combo_hit_index", None):
        suffix += f" hit {args.combo_hit_index}/{COMBO_HIT_TOTALS[args.character]}"
    if getattr(args, "passive_phase", None):
        suffix += f" passive:{PASSIVES[args.character][0]}/{args.passive_phase}"
        if getattr(args, "hud_state", None):
            suffix += f" hud={args.hud_state}"
    # Contact-sheet labels: character/action/phase/frame_source on every cell.
    suffix += (f" phase={getattr(args, 'animation_phase', None) or 'missing'}"
               f" frame_source={getattr(args, 'frame_source', 'missing')}")
    identity_ref = manifest.get("identity_reference_frame")
    if frames and identity_ref and Path(str(identity_ref)).exists():
        # Original identity reference beside the newly drawn frame, same scale.
        manifest["identity_pair_layout"] = identity_pair_layout(
            png_dimensions(Path(str(identity_ref))),
            png_dimensions(frames[0]))
    manifest["frames"] = frame_records(frames, args.fps, args.character,
                                       args.action, suffix)
    manifest["segments"] = segment_timestamps(args.segments, args.fps, len(frames))
    if frames:
        manifest["outputs"]["frames_dir"] = str(frames[0].parent)
        manifest["outputs"]["first_frame"] = str(frames[0])
        manifest["outputs"]["last_frame"] = str(frames[-1])
    if not frames:
        manifest["status"] = "error"
        manifest["error"] = "no PNG frames produced; no preview claimed"
        write_manifest(output_dir, manifest)
        return EXIT_NO_FRAMES
    exit_code = EXIT_OK
    wants_encode = [f for f in args.formats if f != "frames"]
    if wants_encode:
        if "contact-sheet" in wants_encode:
            sheet = output_dir / f"{args.character}_{args.action}_contact_sheet.png"
            labels = [r["label"] for r in manifest["frames"]]
            if labeled_contact_sheet(frames, labels, sheet):
                manifest["outputs"]["contact_sheet"] = str(sheet)
                manifest["outputs"]["contact_sheet_note"] = "Pillow labeled sheet"
                wants_encode = [f for f in wants_encode if f != "contact-sheet"]
        if wants_encode:
            ffmpeg = find_tool(args.ffmpeg, "FFMPEG_BIN", ("ffmpeg",))
            if not ffmpeg:
                manifest["warnings"].append(
                    "ffmpeg not found; GIF/MP4/contact-sheet skipped, "
                    "PNG frame sequence is the fallback evidence")
                exit_code = EXIT_ENCODE
            else:
                outputs, runs = encode_with_ffmpeg(
                    ffmpeg, frames, args.fps, output_dir, wants_encode,
                    args.character, args.action, args.timeout)
                manifest["outputs"].update(outputs)
                manifest["commands"].extend(runs)
                requested = {"gif": "gif", "mp4": "mp4",
                             "contact-sheet": "contact_sheet"}
                missing = [f for f in wants_encode
                           if requested[f] not in manifest["outputs"]]
                if missing:
                    manifest["warnings"].append(
                        f"encode failed for {missing}; frame sequence fallback kept")
                    exit_code = EXIT_ENCODE
    manifest["status"] = "ok" if exit_code == EXIT_OK else "partial"
    write_manifest(output_dir, manifest)
    return exit_code


def run_single(args: argparse.Namespace, started: float) -> int:
    output_dir = Path(args.output_dir)
    manifest = base_manifest(args, started)
    if args.from_frames:
        frames = collect_frames(Path(args.from_frames), args.frame_pattern)
        if not frames:
            manifest.update(status="error",
                            error=f"no frames matching {args.frame_pattern} "
                                  f"in {args.from_frames}")
            write_manifest(output_dir, manifest)
            return EXIT_NO_FRAMES
        return process_frames(args, frames, output_dir, manifest,
                              source="existing-frames-dir (not a fresh game capture)")
    project = Path(args.project)
    if not (project / "project.godot").exists():
        manifest.update(status="error",
                        error=f"no project.godot under {project}")
        write_manifest(output_dir, manifest)
        return EXIT_SETUP
    godot = find_tool(args.godot, "GODOT_BIN", ("godot", "godot4", "Godot"))
    if not godot:
        manifest.update(
            status="error",
            error="Godot binary not found: pass --godot <path>, set GODOT_BIN, "
                  "or put godot on PATH. No preview fabricated.")
        write_manifest(output_dir, manifest)
        return EXIT_SETUP
    display, warnings = resolve_display(args.display)
    manifest["display"] = display
    manifest["warnings"].extend(warnings)
    frames_dir = output_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for stale in frames_dir.glob("frame*.png"):
        stale.unlink()
    if args.import_first:
        import_cmd = [godot, "--headless", "--path", str(project), "--import"]
        manifest["commands"].append(
            {"command": import_cmd} if args.dry_run
            else run_command(import_cmd, args.timeout))
    cmd = build_godot_command(
        godot, project, frames_dir, scene=args.scene, frames=args.frames,
        fps=args.fps, resolution=args.resolution, display=display,
        demo_args=args.demo_args)
    manifest["reproduce_command"] = cmd
    if args.dry_run:
        manifest.update(status="dry-run", frame_count=0, frames=[], segments=[])
        write_manifest(output_dir, manifest)
        print("[PREVIEW_CAPTURE] dry-run command:", " ".join(cmd))
        return EXIT_OK
    run = run_command(cmd, args.timeout)
    manifest["commands"].append(run)
    frames = collect_frames(frames_dir, "frame*.png")
    if run["returncode"] != 0 and not frames:
        manifest["warnings"].append(
            f"Godot exited {run['returncode']}; see commands stderr_tail")
    return process_frames(args, frames, output_dir, manifest,
                          source="godot-movie-maker")


def run_batch(args: argparse.Namespace, started: float) -> int:
    output_dir = Path(args.output_dir)
    try:
        batch = json.loads(Path(args.batch_file).read_text(encoding="utf-8"))
        entries = batch["entries"] if isinstance(batch, dict) else batch
        passive_entries = batch.get("passives", []) if isinstance(batch, dict) else []
        matrix = build_roster_matrix(entries)
        passive_matrix = build_passive_matrix(passive_entries)
        interaction_entries = (batch.get("interactions", [])
                               if isinstance(batch, dict) else [])
        interaction_matrix = build_interaction_matrix(interaction_entries)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CaptureError(f"invalid batch file: {exc}", EXIT_INVALID) from None
    by_key = {(e["character"], e["action"]): e for e in entries}
    exit_code = EXIT_OK
    for record in matrix["entries"]:
        entry = by_key.get((record["character"], record["action"]))
        if not entry or record["evidence_status"] != "present":
            continue
        entry_args = argparse.Namespace(**vars(args))
        entry_args.character = record["character"]
        entry_args.action = record["action"]
        entry_args.from_frames = entry.get("frames_dir")
        entry_args.output_dir = str(
            output_dir / record["character"] / record["action"])
        entry_args.source_identity_ref = record["source_identity_ref"]
        entry_args.new_frame_ref = record["new_frame_ref"]
        entry_args.animation_phase = record["animation_phase"]
        entry_args.frame_source = record["frame_source"]
        entry_args.gemini_reference = record["gemini_reference"]
        entry_args.near_match_status = record["near_match_status"]
        entry_args.identity_reference_frame = record["identity_reference_frame"]
        entry_args.drawn_frame = record["drawn_frame"]
        entry_args.vfx_tag = record["vfx_tags"]
        entry_args.passive_visual_state = record["passive_visual_state"]
        entry_args.preview_type = record["preview_type"]
        entry_args.blocker = record["blocker"]
        entry_args.next_milestone = record["next_milestone"]
        entry_args.combo_hit_index = entry.get("combo_hit_index")
        entry_args.passive_phase = entry.get("passive_phase")
        entry_args.hud_state = entry.get("hud_state")
        entry_args.segments = [parse_segment(s) for s in entry.get("segments", [])]
        if entry.get("fps"):
            entry_args.fps = int(entry["fps"])
        code = run_single(entry_args, started)
        record["output_dir"] = entry_args.output_dir
        record["capture_exit_code"] = code
        if code != EXIT_OK:
            record["evidence_status"] = "blocked"
            record["reason"] = f"frame processing failed with exit {code}"
            exit_code = code
        # Identity pair geometry from the first real frame, when refs are files.
        frames = collect_frames(Path(entry["frames_dir"])) if entry.get("frames_dir") else []
        source_ref = record["source_identity_ref"]
        if frames and source_ref and Path(str(source_ref)).exists():
            record["identity_pair_layout"] = identity_pair_layout(
                png_dimensions(Path(str(source_ref))), png_dimensions(frames[0]))
    passive_by_key = {(e["character"], e["passive_phase"]): e
                      for e in passive_entries}
    for record in passive_matrix["entries"]:
        entry = passive_by_key.get((record["character"], record["passive_phase"]))
        if not entry or record["evidence_status"] != "present":
            continue
        entry_args = argparse.Namespace(**vars(args))
        entry_args.character = record["character"]
        entry_args.action = "idle"
        entry_args.passive_phase = record["passive_phase"]
        entry_args.hud_state = record["hud_state"]
        entry_args.from_frames = entry.get("frames_dir")
        entry_args.output_dir = str(
            output_dir / "passives" / record["character"] / record["passive_phase"])
        entry_args.source_identity_ref = record["source_identity_ref"]
        entry_args.new_frame_ref = record["new_frame_ref"]
        entry_args.animation_phase = record["animation_phase"]
        entry_args.frame_source = record["frame_source"]
        entry_args.gemini_reference = record["gemini_reference"]
        entry_args.near_match_status = record["near_match_status"]
        entry_args.identity_reference_frame = record["identity_reference_frame"]
        entry_args.drawn_frame = record["drawn_frame"]
        entry_args.vfx_tag = record["vfx_tags"]
        entry_args.passive_visual_state = record["passive_visual_state"]
        entry_args.preview_type = record["preview_type"]
        entry_args.blocker = record["blocker"]
        entry_args.next_milestone = record["next_milestone"]
        entry_args.segments = [parse_segment(s) for s in entry.get("segments", [])]
        if entry.get("fps"):
            entry_args.fps = int(entry["fps"])
        code = run_single(entry_args, started)
        record["output_dir"] = entry_args.output_dir
        record["capture_exit_code"] = code
        if code != EXIT_OK:
            record["evidence_status"] = "blocked"
            record["reason"] = f"frame processing failed with exit {code}"
            exit_code = code
    interaction_by_case = {e["interaction_case"]: e
                           for e in interaction_entries}
    for record in interaction_matrix["entries"]:
        entry = interaction_by_case.get(record["interaction_case"])
        if not entry or record["evidence_status"] != "present":
            continue
        entry_args = argparse.Namespace(**vars(args))
        entry_args.character = record["character"]
        entry_args.action = record["action"]
        entry_args.interaction_case = record["interaction_case"]
        entry_args.hud_state = record["hud_state"]
        entry_args.passive_visual_state = record["passive_visual_state"]
        entry_args.frame_source = record["frame_source"]
        entry_args.vfx_tag = record["vfx_tags"]
        entry_args.preview_type = record["preview_type"]
        entry_args.from_frames = entry.get("frames_dir")
        entry_args.output_dir = str(
            output_dir / "interactions" / record["interaction_case"])
        entry_args.source_identity_ref = record["source_identity_ref"]
        entry_args.new_frame_ref = record["new_frame_ref"]
        entry_args.gemini_reference = record["gemini_reference"]
        entry_args.near_match_status = record["near_match_status"]
        entry_args.identity_reference_frame = record["identity_reference_frame"]
        entry_args.drawn_frame = record["drawn_frame"]
        entry_args.blocker = record["blocker"]
        entry_args.next_milestone = record["next_milestone"]
        entry_args.animation_phase = (
            record["animation_phases"][0] if record["animation_phases"] else None)
        entry_args.segments = [parse_segment(s) for s in entry.get("segments", [])]
        if entry.get("fps"):
            entry_args.fps = int(entry["fps"])
        code = run_single(entry_args, started)
        record["output_dir"] = entry_args.output_dir
        record["capture_exit_code"] = code
        if code != EXIT_OK:
            record["evidence_status"] = "blocked"
            record["blocker"] = f"frame processing failed with exit {code}"
            exit_code = code
    # recount after possible downgrades during capture
    for mat in (matrix, passive_matrix, interaction_matrix):
        mat["counts"] = {status: sum(1 for e in mat["entries"]
                                     if e["evidence_status"] == status)
                         for status in EVIDENCE_STATUSES}
    manifest = {
        "tool": "tools/preview_capture/capture_preview.py",
        "mode": "batch",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "head_sha": args.head_sha,
        "roster": [{"id": cid, "name": name} for cid, name in ROSTER],
        "actions": ACTIONS,
        "matrix": matrix,
        "character_passives": passive_matrix,
        "interaction_cases": interaction_matrix,
        "combo_hit_totals": COMBO_HIT_TOTALS,
        "status": "ok" if exit_code == EXIT_OK else "partial",
        "overhead_ms": round((time.monotonic() - started) * 1000),
    }
    write_manifest(output_dir, manifest)
    print(f"[PREVIEW_CAPTURE] batch present={matrix['counts']['present']} "
          f"missing={matrix['counts']['missing']} "
          f"blocked={matrix['counts']['blocked']} total={matrix['total']} "
          f"passives present={passive_matrix['counts']['present']} "
          f"missing={passive_matrix['counts']['missing']} "
          f"blocked={passive_matrix['counts']['blocked']} "
          f"total={passive_matrix['total']}")
    return exit_code


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", default=".", help="Godot project dir")
    parser.add_argument("--scene", help="Scene path, e.g. res://main.tscn")
    parser.add_argument("--godot", help="Godot binary (default $GODOT_BIN or PATH)")
    parser.add_argument("--ffmpeg", help="ffmpeg binary (default $FFMPEG_BIN or PATH)")
    parser.add_argument("--frames", type=int, default=120)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--resolution", help="e.g. 1280x720")
    parser.add_argument("--output-dir", default="build/preview-capture")
    parser.add_argument("--character", default="red_metal",
                        choices=[cid for cid, _ in ROSTER])
    parser.add_argument("--action", default="idle", choices=ACTIONS)
    parser.add_argument("--label", help="Free-form preview label")
    parser.add_argument("--combo-hit-index", type=int,
                        help="Normal-combo hit index (1..roster total)")
    parser.add_argument("--passive-phase", choices=PASSIVE_PHASES,
                        help="Character passive phase being captured")
    parser.add_argument("--hud-state",
                        help="HUD passive state shown in the capture")
    parser.add_argument("--animation-phase", choices=ANIMATION_PHASES)
    parser.add_argument("--interaction-case", choices=sorted(INTERACTION_CASES))
    parser.add_argument("--frame-source", default="missing",
                        choices=FRAME_SOURCES,
                        help="newly_hand_drawn (every animation frame drawn "
                             "new for its pose) or missing; reused/transformed "
                             "old frames FAIL the hand-drawn gate")
    parser.add_argument("--gemini-reference",
                        help="Gemini description reference this preview "
                             "near-matches (link/section/detail note)")
    parser.add_argument("--near-match-status", default="missing",
                        choices=NEAR_MATCH_STATUSES,
                        help="near-match vs Gemini: pass|fail|missing "
                             "(small detail deviations still pass)")
    parser.add_argument("--identity-reference-frame",
                        help="Original identity reference frame (alias of "
                             "--source-identity-ref)")
    parser.add_argument("--drawn-frame",
                        help="Newly hand-drawn frame ref (alias of "
                             "--new-frame-ref)")
    parser.add_argument("--blocker", help="Blocker when evidence is missing")
    parser.add_argument("--next-milestone",
                        help="Next milestone when evidence is missing")
    parser.add_argument("--vfx-tag", action="append", default=[],
                        help="VFX tag for this character (repeatable)")
    parser.add_argument("--passive-visual-state",
                        help="On-body passive visual state in the capture")
    parser.add_argument("--preview-type", default="missing",
                        choices=PREVIEW_TYPES)
    parser.add_argument("--source-identity-ref",
                        help="Original sprite/frame ref (path and/or hash)")
    parser.add_argument("--new-frame-ref", help="New frame ref for identity QA")
    parser.add_argument("--head-sha", help="Head SHA the preview was captured at")
    parser.add_argument("--formats", default="frames,gif,contact-sheet",
                        help="Comma list of frames,gif,mp4,contact-sheet")
    parser.add_argument("--segment", action="append", default=[],
                        help="label:start_frame:end_frame (repeatable)")
    parser.add_argument("--demo-arg", action="append", default=[],
                        help="User arg passed to the game after -- (repeatable)")
    parser.add_argument("--display", default="auto",
                        choices=("auto", "xvfb", "headless", "none"))
    parser.add_argument("--import-first", action="store_true",
                        help="Run godot --headless --import before capture")
    parser.add_argument("--from-frames",
                        help="Process an existing PNG sequence instead of "
                             "running Godot (fallback/fixture; manifest says so)")
    parser.add_argument("--frame-pattern", default="*.png")
    parser.add_argument("--batch-file",
                        help="JSON roster batch entries; emits full matrix")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--dry-run", action="store_true")
    args, extra = parser.parse_known_args(argv)
    # Sync identity/drawn aliases both ways for the manifest.
    args.source_identity_ref = (args.source_identity_ref
                                or args.identity_reference_frame)
    args.identity_reference_frame = (args.identity_reference_frame
                                     or args.source_identity_ref)
    args.new_frame_ref = args.new_frame_ref or args.drawn_frame
    args.drawn_frame = args.drawn_frame or args.new_frame_ref
    if extra[:1] == ["--"]:
        args.demo_args = args.demo_arg + extra[1:]
    elif extra:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    else:
        args.demo_args = args.demo_arg
    if args.combo_hit_index is not None:
        total = COMBO_HIT_TOTALS[args.character]
        if not 1 <= args.combo_hit_index <= total:
            parser.error(f"--combo-hit-index must be 1..{total} for "
                         f"{args.character} (roster combo total)")
    try:
        validate_vfx_tags(args.character, args.vfx_tag)
    except CaptureError as exc:
        parser.error(str(exc))
    if args.interaction_case and \
            INTERACTION_CASES[args.interaction_case][0] != args.character:
        parser.error(f"--interaction-case {args.interaction_case} belongs to "
                     f"{INTERACTION_CASES[args.interaction_case][0]}")
    if args.frames < 1 or args.fps < 1 or args.timeout < 1:
        parser.error("--frames/--fps/--timeout must be >= 1")
    if args.resolution and not re.fullmatch(r"\d+x\d+", args.resolution):
        parser.error("--resolution must look like 1280x720")
    args.formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    bad = [f for f in args.formats if f not in FORMATS]
    if bad:
        parser.error(f"unknown formats {bad}; choose from {FORMATS}")
    try:
        args.segments = [parse_segment(s) for s in args.segment]
    except CaptureError as exc:
        parser.error(str(exc))
    return args


def main(argv: list[str] | None = None) -> int:
    started = time.monotonic()
    args = parse_args(argv)
    try:
        code = run_batch(args, started) if args.batch_file else run_single(args, started)
    except CaptureError as exc:
        print(f"[PREVIEW_CAPTURE] FAIL {exc}")
        return exc.exit_code
    manifest_path = Path(args.output_dir) / "manifest.json"
    print(f"[PREVIEW_CAPTURE] exit={code} manifest={manifest_path} "
          f"overhead_ms={round((time.monotonic() - started) * 1000)}")
    return code


if __name__ == "__main__":
    sys.exit(main())
