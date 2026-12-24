# Preview capture harness

`capture_preview.py` exports a short, reproducible preview of real gameplay
animation for review (Issue #141): a PNG frame sequence from Godot 4.3
Movie Maker mode, plus optional GIF / MP4 / labeled contact sheet, and a
machine-readable `manifest.json` (head SHA if supplied, exact commands,
frame/video/GIF/contact-sheet paths, per-segment timestamps,
character/action labels, per-frame size/SHA-256).

The harness never fabricates frames and never claims a preview exists when
the game did not run: failures still write a manifest with
`status: error|partial`, the exact command, and the reason.

## Roster scope

Whole roster: Fire Knight (`fire_knight`), Wind Hashashin
(`wind_hashashin`), Ground Monk (`ground_monk`), Red Metal (`red_metal`,
medium agile mech; heavy startup/recovery, stationary while charging its
beam, overheating loses jet/beam) x actions `idle`, `move`, `jump`,
`block-or-roll`, `normal-combo`, `skill1`, `skill2`, `ultimate`,
`hit-or-ko`.

### Normal combo counts

One normal button, repeated presses inside the combo window. Expected hit
totals: **Fire Knight 3, Wind Hashashin 4, Ground Monk 3, Red Metal 3**.
`normal-combo` batch entries carry `combo_hits` (each hit:
`combo_hit_index`, `combo_hit_total`, `evidence_status`, optional
`label`); the manifest records `combo_hit_total`, `combo_hits`,
`combo_hits_missing`, `combo_complete`. A wrong declared total, duplicate
hit index, or hit index beyond the roster total is rejected (exit 5); a
`present` combo missing hits is downgraded to `blocked` with the missing
indices, so QA never counts an incomplete combo as present. Single
captures take `--combo-hit-index N` (validated against the roster total)
and frame/contact-sheet labels show `hit N/total`.

### Character passives + HUD

| Character | Passive | Interaction QA must see |
|---|---|---|
| Fire Knight | Dấu lửa | marks accumulate on hit, full marks burn over time, combo hit 3 detonates lightly, consumes/resets marks, leaves a short ember trail; Skill2 heat/smoke column at the planted sword |
| Wind Hashashin | Nhịp gió | hits/successful dashes build rhythm (move speed up, Skill1 cooldown down), taking a hit loses part of it; combo hit 4 crosses behind only if the previous hit landed, a whiff stops in front and exposes the flank; Skill2 steers slightly with held direction |
| Ground Monk | Quán tính đá | standing/blocking builds stone armor (interrupt resistance, damage reduction); final combo hit or Skill1 converts armor into shockwave/counter; moving does not wipe armor |
| Red Metal | Nhiệt động cơ | Skill1/Skill2/ultimate build heat; mid heat boosts normal damage and normal hits spend heat for close pressure; overheat loses jet/beam, slows, exposes the flank but vents smoke/heat at close range until cooled |

Batch `passives` entries cover every character x
`passive_phase=accumulate|active|expire-or-reset` (12 entries; absent =
`missing`). Each manifest record has `character`, `passive_name`,
`passive_phase`, `hud_state`, `evidence_status`. A `present` passive entry
must reference real frames/output **and** a non-empty `hud_state` (the HUD
must show the passive at activation, while active, and at expiry/reset);
missing HUD state downgrades it to `blocked` (`hud_state_missing: true`).
Single captures take `--passive-phase` + `--hud-state`; labels show
`passive:<name>/<phase> hud=<state>`. The superseded Ground Monk name
"Thân đá" is rejected; the current name is "Quán tính đá".

### Identity gate

Entries carry `source_identity_ref` (original sprite/frame reference, path
and/or hash) and `new_frame_ref` so QA can compare new frames side-by-side
with the original at the same scale (`identity_pair_layout`: one shared
scale factor). A `present` entry without identity references is flagged
`identity_ref_missing`, not silently passed. New frames must keep the
original design 100% (silhouette/palette/proportions); animation must show
clear anticipation/active/recovery per hit.

## Usage

Single capture (Godot Movie Maker; Linux default wraps in `xvfb-run` when
available because `--headless` uses a dummy renderer and can produce blank
frames — `--display headless` is explicit opt-in and warned in the
manifest):

```sh
python3 tools/preview_capture/capture_preview.py \
  --project . --godot /path/to/godot --scene res://main.tscn \
  --character red_metal --action skill1 --frames 90 --fps 30 \
  --resolution 1280x720 --head-sha <sha> \
  --source-identity-ref assets/red_metal/idle.png \
  --segment jet-dash:0:45 --segment recovery:45:90 \
  --demo-arg --demo --demo-arg red_metal \
  --output-dir build/preview-capture/red_metal-skill1
```

Process an existing PNG sequence instead of running Godot (fallback /
fixture; the manifest `source` says it is not a fresh game capture):

```sh
python3 tools/preview_capture/capture_preview.py \
  --from-frames build/frames --character fire_knight \
  --action normal-combo --combo-hit-index 3 \
  --passive-phase active --hud-state "fire-marks:3 burning" \
  --formats frames,gif,mp4,contact-sheet \
  --output-dir build/preview-capture/fire-knight-combo
```

Batch roster + passives matrix (`entries` = character x action,
`passives` = character x passive phase; absent entries default to
`missing`, explicit `blocked` needs a `reason`):

```json
{
  "entries": [
    {"character": "wind_hashashin", "action": "normal-combo",
     "evidence_status": "present", "frames_dir": "build/frames/wind-combo",
     "combo_hits": [1, 2, 3, 4],
     "source_identity_ref": "assets/wind_hashashin/idle.png",
     "new_frame_ref": "build/frames/wind-combo/frame00000000.png"},
    {"character": "red_metal", "action": "ultimate",
     "evidence_status": "blocked", "reason": "demo mode not landed"}
  ],
  "passives": [
    {"character": "red_metal", "passive_phase": "active",
     "evidence_status": "present", "frames_dir": "build/frames/red-heat",
     "hud_state": "heat:72/100"},
    {"character": "red_metal", "passive_phase": "expire-or-reset",
     "evidence_status": "blocked", "reason": "overheat demo not landed"}
  ]
}
```

```sh
python3 tools/preview_capture/capture_preview.py \
  --batch-file batch.json --output-dir build/preview-capture/batch \
  --head-sha <sha>
```

Outputs: per-entry `manifest.json` + frames/GIF/MP4/contact sheet under
`<output>/<character>/<action>/` and `<output>/passives/<character>/<phase>/`,
plus the batch `manifest.json` with the full 36-entry roster matrix,
12-entry `character_passives` matrix, and `combo_hit_totals`.

## Exit codes

`0` ok; `2` setup error (missing Godot/project/ffmpeg when required);
`3` capture ran but produced no frames; `4` frames exist but an encode
step failed (frame sequence fallback stays in the manifest); `5` invalid
arguments or batch file (unknown character/action, duplicate entry, wrong
combo total, extra/duplicate combo hit, unknown passive phase/name).

## Tests

Stdlib only, no Godot needed:

```sh
python3 tools/preview_capture/test_capture_preview.py
```

Covers argument parsing, Movie Maker command construction, roster/passive
matrices (present/missing/blocked, identity-ref and HUD-state downgrades),
combo counts (complete/missing/extra/duplicate/wrong total), contact-sheet
and identity-pair layout, PNG dimensions, frame processing + manifest,
missing-Godot/project/empty-frames failure manifests, and batch manifests.

## Interaction cases + animation/VFX (Gemini amendments)

Batch `interactions` entries cover 9 skill/passive interaction cases:
`fire-ember-trail`, `fire-smoke-column`, `wind-hit-crossup`,
`wind-miss-exposed`, `wind-steer-skill2`, `ground-armor-convert`,
`ground-move-retain-armor`, `red-metal-heat-spend`,
`red-metal-overheat-vent` (absent = `missing` with `blocker` +
`next_milestone`). Each manifest record has `character`, `action`,
`animation_phases`, `passive_name`, `interaction_case`, `hud_state`,
`passive_visual_state`, `frame_source=original|added|missing`, `vfx_tags`,
`preview_type=video|gif|contact_sheet|missing`, `evidence_status`, and
`blocker`/`next_milestone` when not present. A `present` case must show all
animation phases (`anticipation`/`active`/`recovery`), HUD state, on-body
passive visual state, an original-or-added frame source, VFX tags, and a
real preview type; any gap downgrades it to `blocked` with
`evidence_gaps`. Roster entries accept the same optional
`animation_phase`/`frame_source`/`vfx_tags`/`passive_visual_state`/
`hud_state`/`preview_type`/`blocker`/`next_milestone` fields, and single
captures take `--animation-phase`, `--interaction-case`, `--frame-source`,
`--vfx-tag` (repeatable), `--passive-visual-state`, `--preview-type`.

VFX tag catalogue per character (unknown tags are rejected):
Fire Knight `fire-thin-trail`, `fire-crescent`, `fire-ring`,
`ember-trail`, `heat-column`; Wind Hashashin `wind-silver-cut`,
`afterimage`, `ankle-wind`, `wind-blade-spin`, `vortex-column`;
Ground Monk `ground-hand-stone`, `stone-shards`, `ground-crack`,
`stone-dust`, `stone-pillars`; Red Metal `red-metal-piston-sparks`,
`heat-vents-color`, `smoke-vent`, `jetpack`, `heat-shield`,
`charge-ring`, `chest-core-open`. Prefer reusing original animation
frames (`frame_source: original`); added frames keep the original design
100% and are compared side-by-side on the contact sheet. Preview evidence
must come from the real game — missing frame/VFX/action is recorded as
missing/blocked, never replaced with a static fake.
