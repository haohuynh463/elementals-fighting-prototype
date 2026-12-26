#!/usr/bin/env python3
"""Fail-closed validator for animation-gate manifests (Issue #141).

A manifest is a declaration record for hand-drawn animation frames; it is
not art and this validator never inspects pixels. QA runs it before
looking at an animation preview so a malformed or rule-breaking
declaration is rejected before any visual judgement.

Schema (schema_version 1, strict: unknown/missing/mistyped fields fail):

    {
      "schema_version": 1,
      "animations": [
        {
          "character": "Rion" | "Kael" | "Selene" | "Raka" | "Doro",
          "state": "idle" | "walk" | "attack" | "skill" | "ultimate"
                   | "hit" | "death",
          "fps": <positive number; exactly 12 when
                  "spec_profile": "red_metal" is declared>,
          "spec_profile": "red_metal",            // optional, only value
          "canvas": {"width": 256, "height": 256},
          "pivot": {"x": 128, "y": 240},
          "baseline_y": 240,
          "identity_lock_ref": "<non-empty string>",
          "frames": [
            {
              "path": "frames/rion/idle/frame_01.png",
              "hand_drawn": true,
              "tween": false,
              "transform_deform": false,
              "feet_grounded": true
            }
          ]
        }
      ]
    }

Frame paths must be relative POSIX paths ending in .png, with no
absolute prefix, drive, backslash, empty/dot/dot-dot component, and no
duplicates within one animation. (character, state) pairs must not
repeat. Booleans are never accepted where a number is required, and
numbers are never accepted where a boolean declaration is required.

CLI: prints one JSON object {"ok": bool, "errors": [{code, path,
message}, ...]} and exits 0 when valid, 2 otherwise (including a
missing file, invalid UTF-8, corrupt JSON, duplicate JSON keys, or
NaN/Infinity). Mistyped fields (e.g. a non-string spec_profile) also
fail closed with exit 2, never a traceback.
"""

import json
import math
import re
import sys

SCHEMA_VERSION = 1
CHARACTERS = ("Rion", "Kael", "Selene", "Raka", "Doro")
STATES = ("idle", "walk", "attack", "skill", "ultimate", "hit", "death")
SPEC_PROFILES = {"red_metal": 12}
CANVAS = {"width": 256, "height": 256}
PIVOT = {"x": 128, "y": 240}
BASELINE_Y = 240

TOP_KEYS = {"schema_version", "animations"}
ANIMATION_REQUIRED = {
    "character", "state", "fps", "canvas", "pivot", "baseline_y",
    "identity_lock_ref", "frames",
}
ANIMATION_OPTIONAL = {"spec_profile"}
FRAME_KEYS = {"path", "hand_drawn", "tween", "transform_deform",
              "feet_grounded"}

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _err(errors, code, path, message):
    errors.append({"code": code, "path": path, "message": message})


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, int):
        # math.isfinite(huge_int) raises OverflowError converting to
        # float (QA FAIL PR #252, fps=10**400). Compare against the
        # finite float range instead: int/float comparison is exact
        # and never overflows, so out-of-range ints fail closed.
        return abs(value) <= sys.float_info.max
    return math.isfinite(value)


def _check_keys(obj, required, optional, path, errors):
    keys = set(obj)
    for name in sorted(required - keys):
        _err(errors, "missing_field", f"{path}.{name}",
             f"required field '{name}' is missing")
    for name in sorted(keys - required - optional):
        _err(errors, "unknown_field", f"{path}.{name}",
             f"unknown field '{name}' (strict schema)")


def _check_exact_int_map(value, expected, path, errors):
    if not isinstance(value, dict):
        _err(errors, "wrong_type", path, "must be an object")
        return
    _check_keys(value, set(expected), set(), path, errors)
    for name, want in expected.items():
        if name not in value:
            continue
        got = value[name]
        if not _is_int(got):
            _err(errors, "wrong_type", f"{path}.{name}",
                 "must be an integer (bool/float/str rejected)")
        elif got != want:
            _err(errors, "wrong_value", f"{path}.{name}",
                 f"must be {want}, got {got}")


def _check_frame_path(value, path, errors):
    if not isinstance(value, str) or not value.strip():
        _err(errors, "wrong_type", path, "frame path must be a non-empty string")
        return None
    if value != value.strip():
        _err(errors, "invalid_path", path, "frame path has surrounding whitespace")
        return None
    if "\\" in value or _DRIVE_RE.match(value) or value.startswith("/"):
        _err(errors, "invalid_path", path,
             "frame path must be a relative POSIX path (no absolute/drive/backslash)")
        return None
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        _err(errors, "invalid_path", path,
             "frame path must not contain empty, '.' or '..' components")
        return None
    if not value.endswith(".png"):
        _err(errors, "invalid_path", path, "frame path must end in .png")
        return None
    return value


def _check_frame(frame, path, errors):
    if not isinstance(frame, dict):
        _err(errors, "wrong_type", path, "frame must be an object")
        return None
    _check_keys(frame, FRAME_KEYS, set(), path, errors)
    frame_path = None
    if "path" in frame:
        frame_path = _check_frame_path(frame["path"], f"{path}.path", errors)
    for name, want in (("hand_drawn", True), ("tween", False),
                       ("transform_deform", False)):
        if name not in frame:
            continue
        got = frame[name]
        if not isinstance(got, bool):
            _err(errors, "wrong_type", f"{path}.{name}",
                 "must be a boolean declaration (numbers/strings rejected)")
        elif got is not want:
            _err(errors, "wrong_value", f"{path}.{name}",
                 f"must be {str(want).lower()} for hand-drawn frames")
    if "feet_grounded" in frame and not isinstance(frame["feet_grounded"], bool):
        _err(errors, "wrong_type", f"{path}.feet_grounded",
             "must be a declared boolean (true or false)")
    return frame_path


def _check_animation(anim, path, errors):
    if not isinstance(anim, dict):
        _err(errors, "wrong_type", path, "animation must be an object")
        return None
    _check_keys(anim, ANIMATION_REQUIRED, ANIMATION_OPTIONAL, path, errors)

    character = anim.get("character")
    if "character" in anim and character not in CHARACTERS:
        _err(errors, "wrong_value", f"{path}.character",
             f"must be one of {list(CHARACTERS)}")
    state = anim.get("state")
    if "state" in anim and state not in STATES:
        _err(errors, "wrong_value", f"{path}.state",
             f"must be one of {list(STATES)}")

    profile = anim.get("spec_profile")
    # isinstance first: an unhashable list/dict profile must fail closed
    # with a JSON error, not crash on dict membership (QA F1, PR #252).
    profile_valid = isinstance(profile, str) and profile in SPEC_PROFILES
    if "spec_profile" in anim and not profile_valid:
        _err(errors, "wrong_value", f"{path}.spec_profile",
             f"must be one of {sorted(SPEC_PROFILES)} when declared")
    if "fps" in anim:
        fps = anim["fps"]
        if not _is_number(fps):
            _err(errors, "wrong_type", f"{path}.fps",
                 "fps must be a finite number (bool/str rejected)")
        elif fps <= 0:
            _err(errors, "wrong_value", f"{path}.fps", "fps must be positive")
        elif profile_valid and fps != SPEC_PROFILES[profile]:
            _err(errors, "wrong_value", f"{path}.fps",
                 f"spec_profile '{profile}' requires fps "
                 f"{SPEC_PROFILES[profile]}, got {fps}")

    if "canvas" in anim:
        _check_exact_int_map(anim["canvas"], CANVAS, f"{path}.canvas", errors)
    if "pivot" in anim:
        _check_exact_int_map(anim["pivot"], PIVOT, f"{path}.pivot", errors)
    if "baseline_y" in anim:
        baseline = anim["baseline_y"]
        if not _is_int(baseline):
            _err(errors, "wrong_type", f"{path}.baseline_y",
                 "must be an integer (bool/float/str rejected)")
        elif baseline != BASELINE_Y:
            _err(errors, "wrong_value", f"{path}.baseline_y",
                 f"must be {BASELINE_Y}, got {baseline}")

    if "identity_lock_ref" in anim:
        ref = anim["identity_lock_ref"]
        if not isinstance(ref, str):
            _err(errors, "wrong_type", f"{path}.identity_lock_ref",
                 "must be a string")
        elif not ref.strip():
            _err(errors, "wrong_value", f"{path}.identity_lock_ref",
                 "must be a non-empty string")

    if "frames" in anim:
        frames = anim["frames"]
        if not isinstance(frames, list) or not frames:
            _err(errors, "wrong_value", f"{path}.frames",
                 "frames must be a non-empty list")
        else:
            seen = set()
            for index, frame in enumerate(frames):
                frame_path = _check_frame(
                    frame, f"{path}.frames[{index}]", errors)
                if frame_path is None:
                    continue
                if frame_path in seen:
                    _err(errors, "duplicate_frame_path",
                         f"{path}.frames[{index}].path",
                         f"duplicate frame path '{frame_path}'")
                seen.add(frame_path)

    if character in CHARACTERS and state in STATES:
        return (character, state)
    return None


def validate(manifest):
    """Return a list of error dicts; empty means the manifest is valid."""
    errors = []
    if not isinstance(manifest, dict):
        _err(errors, "wrong_type", "$", "manifest must be a JSON object")
        return errors
    _check_keys(manifest, TOP_KEYS, set(), "$", errors)
    if "schema_version" in manifest:
        version = manifest["schema_version"]
        if not _is_int(version) or version != SCHEMA_VERSION:
            _err(errors, "wrong_value", "$.schema_version",
                 f"must be integer {SCHEMA_VERSION}")
    if "animations" in manifest:
        animations = manifest["animations"]
        if not isinstance(animations, list) or not animations:
            _err(errors, "wrong_value", "$.animations",
                 "animations must be a non-empty list")
        else:
            seen = set()
            for index, anim in enumerate(animations):
                pair = _check_animation(
                    anim, f"$.animations[{index}]", errors)
                if pair is None:
                    continue
                if pair in seen:
                    _err(errors, "duplicate_animation",
                         f"$.animations[{index}]",
                         f"duplicate (character, state) pair {pair}")
                seen.add(pair)
    return errors


class _DuplicateKeyError(ValueError):
    pass


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise _DuplicateKeyError(f"duplicate JSON key '{key}'")
        obj[key] = value
    return obj


def _reject_constant(name):
    raise ValueError(f"non-finite JSON constant '{name}' is not allowed")


def load_manifest(text):
    return json.loads(text, object_pairs_hook=_no_duplicate_keys,
                      parse_constant=_reject_constant)


def main(argv):
    if len(argv) != 2:
        print(json.dumps({"ok": False, "errors": [{
            "code": "usage", "path": "$",
            "message": "usage: animation_gate_validator.py <manifest.json>"}]}))
        return 2
    try:
        with open(argv[1], "r", encoding="utf-8") as handle:
            text = handle.read()
    except UnicodeDecodeError as exc:
        # Invalid UTF-8 fails closed as invalid_json exit 2, never a
        # traceback (QA F2, PR #252).
        print(json.dumps({"ok": False, "errors": [{
            "code": "invalid_json", "path": "$",
            "message": f"manifest is not valid UTF-8: {exc}"}]}))
        return 2
    except OSError as exc:
        print(json.dumps({"ok": False, "errors": [{
            "code": "unreadable_file", "path": "$",
            "message": f"cannot read manifest: {exc.strerror or exc}"}]}))
        return 2
    try:
        manifest = load_manifest(text)
    except (ValueError, RecursionError) as exc:
        print(json.dumps({"ok": False, "errors": [{
            "code": "invalid_json", "path": "$", "message": str(exc)}]}))
        return 2
    errors = validate(manifest)
    print(json.dumps({"ok": not errors, "errors": errors},
                     ensure_ascii=False, sort_keys=True))
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
