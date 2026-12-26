#!/usr/bin/env python3
"""Visual-gate profile validator for the 5-character design sheets.

Issue #141, event content-visual-gate-validator-20261226-0900.
Owner: Character/Content. QA runs this on the submitted JSON profile
*before* looking at any preview: a profile that fails here is rejected
without a visual review, a profile that passes still needs the human
QA visual gate (this tool does not judge art quality).

Fail-closed: unreadable file, corrupt JSON, duplicate JSON keys at
any level, unknown/missing fields, wrong types (bool is not an int),
duplicate/missing/extra characters or views, an identity_lock_ref
that does not point at the profile character's own identity-lock,
bad palette hex, pivot/baseline/canvas drift, measurements outside
the identity-lock tolerance, or an incomplete hand/foot/joint
checklist all exit 2 with a JSON list of reasons. Exit 0 only when
every check passes.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
CHARACTERS = ("Rion", "Kael", "Selene", "Raka", "Doro")
# Canonical identity-lock reference per character (QA FAIL PR #250 F2):
# a profile must point at its own character's anchor, not another
# character's, and not at a free-form string.
IDENTITY_LOCK_REFS = {
    name: f"docs/animation/design-sheet-prep-5chars.md#{name.lower()}"
    for name in CHARACTERS
}
VIEWS = (
    "front",
    "three_quarter_left",
    "left",
    "three_quarter_right",
    "right",
    "back",
)
CANVAS = {"width": 256, "height": 256}
PIVOT = {"x": 128, "y": 240}
BASELINE_Y = 240
# Identity-lock measurements from docs/animation/design-sheet-prep-5chars.md
# (PR #248 prep, inherited from the QA-passed curriculum exam). A submitted
# profile may deviate at most MEASUREMENT_TOLERANCE_PX per measurement
# (cluster tolerance on the sheet); more is an identity drift.
MEASUREMENT_TOLERANCE_PX = 2
LOCKED_MEASUREMENTS = {
    "Rion": {
        "height_px": 208,
        "shoulder_width_px": 52,
        "hip_width_px": 36,
        "leg_length_px": 104,
    },
    "Kael": {
        "height_px": 200,
        "shoulder_width_px": 56,
        "hip_width_px": 38,
        "leg_length_px": 98,
    },
    "Selene": {
        "height_px": 196,
        "shoulder_width_px": 48,
        "hip_width_px": 40,
        "leg_length_px": 94,
    },
    "Raka": {
        "height_px": 148,
        "shoulder_width_px": 54,
        "hip_width_px": 42,
        "leg_length_px": 62,
    },
    "Doro": {
        "height_px": 204,
        "shoulder_width_px": 78,
        "hip_width_px": 58,
        "leg_length_px": 88,
    },
}
TOP_KEYS = {"schema_version", "characters"}
CHARACTER_KEYS = {
    "name",
    "identity_lock_ref",
    "canvas",
    "pivot",
    "baseline_y",
    "views",
    "hands",
    "feet_grounded",
    "palette_hex",
    "measurements",
    "checklist",
}
HAND_KEYS = {"fist", "open", "weapon_grip"}
CHECKLIST_KEYS = {
    "arms_count",
    "legs_count",
    "fingers_per_hand",
    "joints_checked",
    "thumb_side_correct",
    "no_third_limb",
}
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_exact_keys(obj: dict, allowed: set, path: str, errors: list) -> None:
    for key in sorted(set(obj) - allowed):
        errors.append(f"{path}: unknown field {key!r}")
    for key in sorted(allowed - set(obj)):
        errors.append(f"{path}: missing field {key!r}")


def _validate_character(char: object, index: int, errors: list) -> str | None:
    path = f"characters[{index}]"
    if not isinstance(char, dict):
        errors.append(f"{path}: must be an object")
        return None
    name = char.get("name")
    if isinstance(name, str) and name:
        path = f"characters[{name}]"
    _check_exact_keys(char, CHARACTER_KEYS, path, errors)

    if not isinstance(name, str) or not name:
        errors.append(f"{path}.name: must be a non-empty string")
        name = None

    ref = char.get("identity_lock_ref")
    if not isinstance(ref, str) or not ref.strip():
        errors.append(f"{path}.identity_lock_ref: must be a non-empty string")
    elif name in IDENTITY_LOCK_REFS and ref != IDENTITY_LOCK_REFS[name]:
        errors.append(
            f"{path}.identity_lock_ref: must be "
            f"{IDENTITY_LOCK_REFS[name]!r} for {name}, got {ref!r}"
        )

    canvas = char.get("canvas")
    if not isinstance(canvas, dict):
        errors.append(f"{path}.canvas: must be an object")
    else:
        _check_exact_keys(canvas, set(CANVAS), f"{path}.canvas", errors)
        for key, expected in CANVAS.items():
            if key in canvas and (not _is_int(canvas[key]) or canvas[key] != expected):
                errors.append(
                    f"{path}.canvas.{key}: must be {expected}, got {canvas[key]!r}"
                )

    pivot = char.get("pivot")
    if not isinstance(pivot, dict):
        errors.append(f"{path}.pivot: must be an object")
    else:
        _check_exact_keys(pivot, set(PIVOT), f"{path}.pivot", errors)
        for key, expected in PIVOT.items():
            if key in pivot and (not _is_int(pivot[key]) or pivot[key] != expected):
                errors.append(
                    f"{path}.pivot.{key}: must be {expected}, got {pivot[key]!r}"
                )

    baseline = char.get("baseline_y")
    if not _is_int(baseline) or baseline != BASELINE_Y:
        errors.append(f"{path}.baseline_y: must be {BASELINE_Y}, got {baseline!r}")

    views = char.get("views")
    if not isinstance(views, list) or not all(isinstance(v, str) for v in views):
        errors.append(f"{path}.views: must be a list of view name strings")
    else:
        if len(views) != len(set(views)):
            errors.append(f"{path}.views: duplicate view in {views!r}")
        for view in VIEWS:
            if view not in views:
                errors.append(f"{path}.views: missing view {view!r}")
        for view in views:
            if view not in VIEWS:
                errors.append(f"{path}.views: unknown view {view!r}")
        if set(views) == set(VIEWS) and tuple(views) != VIEWS:
            errors.append(
                f"{path}.views: order must be {list(VIEWS)!r}, got {views!r}"
            )

    hands = char.get("hands")
    if not isinstance(hands, dict):
        errors.append(f"{path}.hands: must be an object")
    else:
        _check_exact_keys(hands, HAND_KEYS, f"{path}.hands", errors)
        for key in sorted(HAND_KEYS & set(hands)):
            if hands[key] is not True:
                errors.append(f"{path}.hands.{key}: must be true")

    if char.get("feet_grounded") is not True:
        errors.append(f"{path}.feet_grounded: must be true")

    palette = char.get("palette_hex")
    if not isinstance(palette, list) or not palette:
        errors.append(f"{path}.palette_hex: must be a non-empty list")
    else:
        seen = set()
        for i, value in enumerate(palette):
            if not isinstance(value, str) or not HEX_RE.match(value):
                errors.append(
                    f"{path}.palette_hex[{i}]: invalid hex {value!r} "
                    "(expected #RRGGBB)"
                )
            elif value.upper() in seen:
                errors.append(f"{path}.palette_hex[{i}]: duplicate hex {value!r}")
            else:
                seen.add(value.upper())

    measurements = char.get("measurements")
    locked = LOCKED_MEASUREMENTS.get(name) if name else None
    if not isinstance(measurements, dict):
        errors.append(f"{path}.measurements: must be an object")
    else:
        expected_keys = set(next(iter(LOCKED_MEASUREMENTS.values())))
        _check_exact_keys(measurements, expected_keys, f"{path}.measurements", errors)
        for key in sorted(expected_keys & set(measurements)):
            value = measurements[key]
            if not _is_int(value) or value <= 0:
                errors.append(
                    f"{path}.measurements.{key}: must be a positive int, "
                    f"got {value!r}"
                )
            elif locked is not None and abs(value - locked[key]) > MEASUREMENT_TOLERANCE_PX:
                errors.append(
                    f"{path}.measurements.{key}: {value} drifts from "
                    f"identity-lock {locked[key]} by more than "
                    f"{MEASUREMENT_TOLERANCE_PX}px"
                )

    checklist = char.get("checklist")
    if not isinstance(checklist, dict):
        errors.append(f"{path}.checklist: must be an object")
    else:
        _check_exact_keys(checklist, CHECKLIST_KEYS, f"{path}.checklist", errors)
        for key, expected in (
            ("arms_count", 2),
            ("legs_count", 2),
            ("fingers_per_hand", 5),
        ):
            if key in checklist and (
                not _is_int(checklist[key]) or checklist[key] != expected
            ):
                errors.append(
                    f"{path}.checklist.{key}: must be {expected}, "
                    f"got {checklist[key]!r}"
                )
        for key in ("joints_checked", "thumb_side_correct", "no_third_limb"):
            if key in checklist and checklist[key] is not True:
                errors.append(f"{path}.checklist.{key}: must be true")

    return name


def validate_profile(profile: object) -> list:
    """Return a list of error strings; empty means the profile passes."""
    errors: list = []
    if not isinstance(profile, dict):
        return ["profile: must be a JSON object"]
    _check_exact_keys(profile, TOP_KEYS, "profile", errors)

    version = profile.get("schema_version")
    if not _is_int(version) or version != SCHEMA_VERSION:
        errors.append(
            f"profile.schema_version: must be {SCHEMA_VERSION}, got {version!r}"
        )

    characters = profile.get("characters")
    if not isinstance(characters, list):
        errors.append("profile.characters: must be a list")
        return errors

    names = []
    for i, char in enumerate(characters):
        name = _validate_character(char, i, errors)
        if name:
            names.append(name)

    if len(names) != len(set(names)):
        errors.append(f"profile.characters: duplicate character in {names!r}")
    for name in CHARACTERS:
        if name not in names:
            errors.append(f"profile.characters: missing character {name!r}")
    for name in names:
        if name not in CHARACTERS:
            errors.append(f"profile.characters: unknown character {name!r}")
    return errors


def _reject_duplicate_keys(pairs: list) -> dict:
    """object_pairs_hook: duplicate JSON keys are ambiguous, reject them.

    Plain json.loads keeps the last value, so a profile could carry
    e.g. "schema_version": 999, "schema_version": 1 and pass. QA FAIL
    PR #250 F1 requires rejecting duplicates at every nesting level.
    """
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def parse_profile_text(text: str) -> object:
    """Parse profile JSON strictly (duplicate keys rejected)."""
    return json.loads(text, object_pairs_hook=_reject_duplicate_keys)


def main(argv: list) -> int:
    if len(argv) != 2:
        print(
            json.dumps(
                {
                    "ok": False,
                    "errors": ["usage: visual_gate_validator.py <profile.json>"],
                }
            )
        )
        return 2
    path = Path(argv[1])
    try:
        profile = parse_profile_text(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        print(
            json.dumps(
                {"ok": False, "errors": [f"profile: cannot read/parse {path}: {exc}"]}
            )
        )
        return 2
    errors = validate_profile(profile)
    names = []
    if isinstance(profile, dict) and isinstance(profile.get("characters"), list):
        names = [
            c.get("name")
            for c in profile["characters"]
            if isinstance(c, dict) and isinstance(c.get("name"), str)
        ]
    print(json.dumps({"ok": not errors, "characters": names, "errors": errors}))
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
