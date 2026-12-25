# Animation event metadata (`tools/animation_metadata/`)

Machine-readable animation metadata contract + fail-closed validator
(Issue #141, Dev-Gameplay). Implements the fixed production spec: canvas
256x256, fixed pivot `(128, 240)`, root/baseline locked to the pivot,
animation fps declared per animation (fixtures use 12), frames drawn
facing right only and mirrored with `flip_h` for the left direction, and
hitbox/hurtbox/projectile/VFX data kept separate from the sprite.
Per-frame bounding-box centering is forbidden: every frame declares
`alignment: "fixed_pivot"` and the same pivot.

## Files

- `animation_metadata.schema.json` — JSON Schema (draft 2020-12) for one
  animation of one character: canvas/pivot/root/baseline/fps/
  `frame_order`/`frames`/`hit_frames`/`events`/`hitboxes`/`hurtboxes`/
  `projectiles`/`vfx`. Event types: `attack_start`, `hitbox_enable`,
  `hitbox_disable`, `projectile_spawn`, `vfx_spawn`, `land`,
  `animation_complete`.
- `validate_animation_metadata.py` — pure-Python fail-closed validator
  (no third-party dependency, no file/network/Godot access in the core
  function). It enforces what a schema alone cannot: pivot/root/baseline
  drift, `frame_order` as a permutation of `0..frame_count-1`, event
  frames inside the animation (last frame valid, one past it invalid),
  attacks declaring `hit_frames` with every `hitbox_enable` on a hit
  frame, enable/disable pairing, spawn references resolving to declared
  projectile/VFX ids, and unknown fields/event types rejected.
- `fixtures/red_metal_idle.json`, `fixtures/red_metal_attack01.json` —
  independent integration fixtures (idle loop; Attack01, 7 frames, hit
  frame 3). They are metadata examples only: no pilot frame, rejected or
  otherwise, is used as a passing standard, and they make no claim that
  Red Metal animation is production-ready.
- `test_validate_animation_metadata.py` — fault-injection suite.
- `godot_loader_test.gd` — headless Godot parity test for the consumer
  side (below): valid fixtures load, negative cases are rejected.

## Godot loader (consumer parity)

`scripts/animation/animation_metadata_loader.gd` is the Godot-side
loader/validator with the same rules and error names as
`validate_animation_metadata.py`, so producer and consumer reach the
same verdict on the same JSON. It is fail-closed: unknown/missing
fields, canvas not 256x256, pivot/root/baseline drift from (128, 240),
`frame_order` not a permutation, events outside the frame range or of
unknown type, `hitbox_enable` without `hitbox_disable` or
`cancel_safe: true`, spawn references to undeclared projectile/VFX
ids, boxes not `separate_from_sprite`, and facing other than
right-only + `flip_h` are all rejected with explicit errors; nothing
is auto-fixed or guessed.

```gdscript
var Loader := preload("res://scripts/animation/animation_metadata_loader.gd")
var result := Loader.load_metadata("res://path/to/metadata.json")
if not result["ok"]:
    push_error(str(result["errors"]))
var active := Loader.active_hitboxes_at(result["data"], frame, cancelled_at)
```

## Hitbox cancel safety

A `hitbox_enable` must have a later `hitbox_disable`, or declare
`cancel_safe: true`, meaning cancel/interrupt clears the hitbox even if
the disable event is never reached. `active_hitboxes_at(data, frame,
cancelled_at=...)` encodes that runtime contract: from the cancel frame
on, no hitbox stays active.

## Running

```bash
python3 tools/animation_metadata/validate_animation_metadata.py \
  tools/animation_metadata/fixtures/red_metal_idle.json \
  tools/animation_metadata/fixtures/red_metal_attack01.json
python3 -m unittest discover -s tools/animation_metadata -v
godot --headless --path . --script tools/animation_metadata/godot_loader_test.gd
```

Exit codes: `0` all PASS, `1` validation FAIL, `2` usage error.
