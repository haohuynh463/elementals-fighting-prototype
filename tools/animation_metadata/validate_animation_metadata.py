#!/usr/bin/env python3
"""Fail-closed validator for animation event metadata (Issue #141).

The canonical production spec (Lead design mix, 2026-12-25) fixes every
character animation cell at 256x256 with a fixed pivot at (128, 240):
frames are drawn facing right only and mirrored with ``flip_h`` for the
left direction, and hitbox/hurtbox/projectile/VFX data lives outside the
sprite.  This module is the machine enforcement of that spec.  It is a
pure function over plain JSON values: no file, network, or Godot access,
so it can run in CI, in a pre-commit check, or inside another tool.

``validate_animation_metadata(data)`` returns a list of error strings;
an empty list means PASS.  Anything unknown, missing, mistyped, or out
of range is an error (fail-closed), never silently ignored.
"""

import json
import math
import sys

CANVAS_WIDTH = 256
CANVAS_HEIGHT = 256
PIVOT_X = 128
PIVOT_Y = 240
BASELINE_Y = 240
SCHEMA_VERSION = 1

EVENT_TYPES = (
    "attack_start",
    "hitbox_enable",
    "hitbox_disable",
    "projectile_spawn",
    "vfx_spawn",
    "land",
    "animation_complete",
)

TOP_LEVEL_FIELDS = {
    "schema_version", "character_id", "animation_id", "is_attack",
    "loop", "canvas", "pivot", "root", "baseline_y", "fps", "facing",
    "flip_h_for_left", "frame_count", "frame_order", "frames",
    "hit_frames", "events", "hitboxes", "hurtboxes", "projectiles",
    "vfx",
}
REQUIRED_FIELDS = TOP_LEVEL_FIELDS - {"hit_frames"}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def _is_nonempty_str(value):
    return isinstance(value, str) and bool(value.strip())


def _check_point(errors, label, point, expect_x, expect_y):
    if not isinstance(point, dict) or set(point) != {"x", "y"}:
        errors.append(f"{label}_malformed")
        return
    if point["x"] != expect_x or point["y"] != expect_y:
        errors.append(
            f"{label}_drift:{point['x']},{point['y']}!={expect_x},{expect_y}")


def _check_boxes(errors, label, boxes):
    """Validate a hitbox/hurtbox/projectile/vfx list; return its ids."""
    ids = set()
    if not isinstance(boxes, list):
        errors.append(f"{label}_not_list")
        return ids
    for i, box in enumerate(boxes):
        where = f"{label}[{i}]"
        if not isinstance(box, dict):
            errors.append(f"{where}_not_object")
            continue
        box_id = box.get("id")
        if not _is_nonempty_str(box_id):
            errors.append(f"{where}_missing_id")
        elif box_id in ids:
            errors.append(f"{where}_duplicate_id:{box_id}")
        else:
            ids.add(box_id)
        if box.get("separate_from_sprite") is not True:
            errors.append(f"{where}_not_separate_from_sprite")
        rect = box.get("rect")
        if rect is not None:
            if not isinstance(rect, dict) or set(rect) != {
                    "x", "y", "width", "height"}:
                errors.append(f"{where}_rect_malformed")
            elif not all(_is_number(rect[k]) for k in rect):
                errors.append(f"{where}_rect_not_numeric")
            elif rect["width"] <= 0 or rect["height"] <= 0:
                errors.append(f"{where}_rect_non_positive_size")
    return ids


def validate_animation_metadata(data):
    """Return a list of error strings; empty means the metadata passes."""
    errors = []
    if not isinstance(data, dict):
        return ["metadata_not_object"]

    unknown = sorted(set(data) - TOP_LEVEL_FIELDS)
    for field in unknown:
        errors.append(f"unknown_field:{field}")
    for field in sorted(REQUIRED_FIELDS - set(data)):
        errors.append(f"missing_field:{field}")
    if errors:
        # Fail closed early: downstream checks assume the shape exists.
        return errors

    if data["schema_version"] != SCHEMA_VERSION:
        errors.append(f"schema_version_unsupported:{data['schema_version']!r}")
    for field in ("character_id", "animation_id"):
        if not _is_nonempty_str(data[field]):
            errors.append(f"{field}_missing")
    for field in ("is_attack", "loop"):
        if not isinstance(data[field], bool):
            errors.append(f"{field}_not_bool")

    canvas = data["canvas"]
    if not isinstance(canvas, dict) or set(canvas) != {"width", "height"}:
        errors.append("canvas_malformed")
    elif (canvas["width"] != CANVAS_WIDTH
          or canvas["height"] != CANVAS_HEIGHT):
        errors.append(
            f"canvas_not_256x256:{canvas['width']}x{canvas['height']}")

    _check_point(errors, "pivot", data["pivot"], PIVOT_X, PIVOT_Y)
    _check_point(errors, "root", data["root"], PIVOT_X, PIVOT_Y)
    if data["baseline_y"] != BASELINE_Y:
        errors.append(f"baseline_drift:{data['baseline_y']!r}!={BASELINE_Y}")

    fps = data["fps"]
    if not _is_int(fps) or not 1 <= fps <= 60:
        errors.append(f"fps_invalid:{fps!r}")

    if data["facing"] != "right":
        errors.append(f"facing_not_right_only:{data['facing']!r}")
    if data["flip_h_for_left"] is not True:
        errors.append("flip_h_for_left_not_true")

    frame_count = data["frame_count"]
    if not _is_int(frame_count) or frame_count < 1:
        errors.append(f"frame_count_invalid:{frame_count!r}")
        return errors

    order = data["frame_order"]
    if not isinstance(order, list) or not all(_is_int(f) for f in order):
        errors.append("frame_order_not_int_list")
    elif len(order) != frame_count:
        errors.append(
            f"frame_order_length:{len(order)}!={frame_count}")
    elif sorted(order) != list(range(frame_count)):
        # Covers duplicates, gaps, and out-of-range indices in one check.
        errors.append(f"frame_order_not_permutation:{order}")

    frames = data["frames"]
    if not isinstance(frames, list):
        errors.append("frames_not_list")
        frames = []
    if len(frames) != frame_count:
        errors.append(f"frames_length:{len(frames)}!={frame_count}")
    seen_indices = set()
    for i, frame in enumerate(frames):
        where = f"frames[{i}]"
        if not isinstance(frame, dict):
            errors.append(f"{where}_not_object")
            continue
        index = frame.get("index")
        if not _is_int(index) or not 0 <= index < frame_count:
            errors.append(f"{where}_index_out_of_range:{index!r}")
        elif index in seen_indices:
            errors.append(f"{where}_duplicate_index:{index}")
        else:
            seen_indices.add(index)
        if frame.get("alignment") != "fixed_pivot":
            # Rejects bounding-box centering (and a missing declaration):
            # alignment must be the fixed pivot, never per-frame bbox.
            errors.append(
                f"{where}_alignment_not_fixed_pivot:"
                f"{frame.get('alignment')!r}")
        if frame.get("center_on_bounding_box"):
            errors.append(f"{where}_center_on_bounding_box_forbidden")
        _check_point(errors, f"{where}_pivot", frame.get("pivot"),
                     PIVOT_X, PIVOT_Y)
        bbox = frame.get("bounding_box")
        if bbox is not None:
            if not isinstance(bbox, dict) or set(bbox) != {
                    "x", "y", "width", "height"}:
                errors.append(f"{where}_bounding_box_malformed")
            elif not all(_is_number(bbox[k]) for k in bbox):
                errors.append(f"{where}_bounding_box_not_numeric")
            elif (bbox["width"] <= 0 or bbox["height"] <= 0
                  or bbox["x"] < 0 or bbox["y"] < 0
                  or bbox["x"] + bbox["width"] > CANVAS_WIDTH
                  or bbox["y"] + bbox["height"] > CANVAS_HEIGHT):
                errors.append(f"{where}_bounding_box_outside_canvas")

    hitbox_ids = _check_boxes(errors, "hitboxes", data["hitboxes"])
    _check_boxes(errors, "hurtboxes", data["hurtboxes"])
    projectile_ids = _check_boxes(errors, "projectiles", data["projectiles"])
    vfx_ids = _check_boxes(errors, "vfx", data["vfx"])

    hit_frames = data.get("hit_frames")
    if hit_frames is not None:
        if (not isinstance(hit_frames, list)
                or not all(_is_int(f) for f in hit_frames)):
            errors.append("hit_frames_not_int_list")
            hit_frames = None
        else:
            for f in hit_frames:
                if not 0 <= f < frame_count:
                    errors.append(f"hit_frame_out_of_range:{f}")
            if len(set(hit_frames)) != len(hit_frames):
                errors.append("hit_frames_duplicate")

    events = data["events"]
    if not isinstance(events, list):
        errors.append("events_not_list")
        return errors

    enable_frames = []
    open_hitboxes = {}  # hitbox_id -> (frame, cancel_safe)
    has_attack_start = False
    # Pair enable/disable in playback order (frame, then list order),
    # so the JSON list order alone cannot hide or invent a pairing.
    ordered = sorted(
        enumerate(events),
        key=lambda pair: (pair[1].get("frame", 0)
                          if isinstance(pair[1], dict) else 0, pair[0]))
    for i, event in ordered:
        where = f"events[{i}]"
        if not isinstance(event, dict):
            errors.append(f"{where}_not_object")
            continue
        etype = event.get("type")
        frame = event.get("frame")
        if etype not in EVENT_TYPES:
            errors.append(f"{where}_unknown_event_type:{etype!r}")
            continue
        if not _is_int(frame) or not 0 <= frame < frame_count:
            errors.append(f"{where}_frame_out_of_range:{frame!r}")
            continue
        if etype == "attack_start":
            has_attack_start = True
        elif etype == "animation_complete":
            if frame != frame_count - 1:
                errors.append(
                    f"{where}_animation_complete_not_last_frame:{frame}")
        elif etype == "hitbox_enable":
            enable_frames.append(frame)
            hid = event.get("hitbox_id")
            if hid not in hitbox_ids:
                errors.append(f"{where}_unknown_hitbox_id:{hid!r}")
            elif hid in open_hitboxes:
                errors.append(f"{where}_hitbox_double_enable:{hid}")
            else:
                open_hitboxes[hid] = (
                    frame, event.get("cancel_safe") is True)
        elif etype == "hitbox_disable":
            hid = event.get("hitbox_id")
            if hid not in hitbox_ids:
                errors.append(f"{where}_unknown_hitbox_id:{hid!r}")
            elif hid not in open_hitboxes:
                errors.append(f"{where}_hitbox_disable_without_enable:{hid}")
            else:
                del open_hitboxes[hid]
        elif etype == "projectile_spawn":
            if event.get("projectile_id") not in projectile_ids:
                errors.append(
                    f"{where}_unknown_projectile_id:"
                    f"{event.get('projectile_id')!r}")
        elif etype == "vfx_spawn":
            if event.get("vfx_id") not in vfx_ids:
                errors.append(
                    f"{where}_unknown_vfx_id:{event.get('vfx_id')!r}")

    for hid, (frame, cancel_safe) in sorted(open_hitboxes.items()):
        if not cancel_safe:
            # An enabled hitbox must be turned off explicitly, or be
            # declared cancel-safe so cancel/interrupt clears it.
            errors.append(
                f"hitbox_enable_without_disable_or_cancel_safe:{hid}@{frame}")

    if data["is_attack"] is True:
        if not has_attack_start:
            errors.append("attack_missing_attack_start")
        if not enable_frames:
            errors.append("attack_missing_hitbox_enable")
        if not hit_frames:
            errors.append("attack_missing_hit_frame")
        else:
            for frame in enable_frames:
                if frame not in hit_frames:
                    errors.append(
                        f"hitbox_enable_frame_not_hit_frame:{frame}")
    elif enable_frames:
        errors.append("non_attack_has_hitbox_enable")

    return errors


def active_hitboxes_at(data, frame, cancelled_at=None):
    """Hitbox ids active on ``frame``; cancel/interrupt clears them all.

    ``cancelled_at`` is the frame on which the animation was cancelled or
    interrupted: from that frame on, no hitbox stays active, even one
    whose ``hitbox_disable`` event was never reached.  This is the
    runtime contract a ``cancel_safe`` enable relies on.
    """
    if cancelled_at is not None and frame >= cancelled_at:
        return set()
    active = set()
    for event in data.get("events", []):
        if not isinstance(event, dict) or event.get("frame", 0) > frame:
            continue
        if event.get("type") == "hitbox_enable":
            active.add(event.get("hitbox_id"))
        elif event.get("type") == "hitbox_disable":
            active.discard(event.get("hitbox_id"))
    return active


def main(argv):
    if not argv:
        print("usage: validate_animation_metadata.py <metadata.json> [...]",
              file=sys.stderr)
        return 2
    failed = 0
    for path in argv:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"FAIL {path}: unreadable:{exc}")
            failed += 1
            continue
        errors = validate_animation_metadata(data)
        if errors:
            failed += 1
            for error in errors:
                print(f"FAIL {path}: {error}")
        else:
            print(f"PASS {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
