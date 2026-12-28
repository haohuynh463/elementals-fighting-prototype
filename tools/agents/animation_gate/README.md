# Animation gate (`tools/agents/animation_gate/`)

Fail-closed validator for animation-gate manifests (Issue #141):
strict schema for declared hand-drawn animation frames (character,
state, fps, 256x256 canvas, pivot (128,240), baseline 240, relative
frame paths, hand-drawn/no-tween/no-transform-deform declarations,
identity-lock reference). It checks the declaration record only, never
pixels.

```bash
python3 tools/agents/animation_gate/animation_gate_validator.py <manifest.json>
python3 -m unittest tools/agents/animation_gate/test_animation_gate_validator.py
```

Schema, enforcement point (QA runs it before any animation preview),
owner and expiry: `docs/animation/animation-gate-validator.md`.
Valid minimal fixture: `fixtures/valid_animation_manifest.json`.
