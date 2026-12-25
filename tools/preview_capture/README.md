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

### Identity gate + near-match / hand-drawn gate

Entries carry `identity_reference_frame` (alias `source_identity_ref`:
original sprite/frame reference, path and/or hash) and `drawn_frame`
(alias `new_frame_ref`) so QA can compare new frames side-by-side with the
original at the same scale (`identity_pair_layout`: one shared scale
factor; contact-sheet labels carry character/action/phase/frame_source).
A `present` entry without identity/drawn references is flagged
`identity_ref_missing` and downgraded to `blocked`, not silently passed.

Near-match (Lead amendment 2026-12-24 23:34+07): the Gemini description is
a near-match target (`gemini_reference`, `near_match_status=pass|fail|missing`).
Small detail deviations do **not** FAIL when the action reads clearly, the
main anticipation/active/recovery phases are present, the VFX fits the
character and the original identity is kept. But every animation frame
used in game must be newly hand-drawn for its own pose:
`frame_source=newly_hand_drawn|missing` only. Original/avatar/old frames
are identity references only — the validator hard-FAILs (exit 5)
`frame_source=original_reused|transformed_old_frame|stretched|scaled|flipped|rotated|tween_substitute|warped|morphed`
(and legacy `original|added`). A `present` entry missing a main phase,
near-match pass, Gemini reference, identity/drawn frame, HUD/passive state
(where applicable) or a real preview type is downgraded to `blocked` with
`evidence_gaps` + `blocker`/`next_milestone`.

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
     "combo_hits": [1, 2, 3, 4], "animation_phase": "active",
     "frame_source": "newly_hand_drawn",
     "gemini_reference": "gemini:wind-combo-crossup",
     "near_match_status": "pass",
     "identity_reference_frame": "assets/wind_hashashin/idle.png",
     "drawn_frame": "build/frames/wind-combo/frame00000000.png",
     "preview_type": "gif"},
    {"character": "red_metal", "action": "ultimate",
     "evidence_status": "blocked", "reason": "demo mode not landed"}
  ],
  "passives": [
    {"character": "red_metal", "passive_phase": "active",
     "evidence_status": "present", "frames_dir": "build/frames/red-heat",
     "hud_state": "heat:72/100", "passive_visual_state": "heat-vents:orange",
     "frame_source": "newly_hand_drawn",
     "gemini_reference": "gemini:red-metal-heat",
     "near_match_status": "pass",
     "identity_reference_frame": "assets/red_metal/idle.png",
     "drawn_frame": "build/frames/red-heat/frame00000000.png",
     "preview_type": "gif"},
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
matrices (present/missing/blocked, identity-ref/HUD-state/near-match
downgrades, forbidden transformed-frame sources hard-FAIL),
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
`passive_visual_state`, `frame_source=newly_hand_drawn|missing`,
`gemini_reference`, `near_match_status=pass|fail|missing`,
`identity_reference_frame`, `drawn_frame`, `vfx_tags`,
`preview_type=video|gif|contact_sheet|missing`, `evidence_status`, and
`blocker`/`next_milestone` when not present. A `present` case must show all
animation phases (`anticipation`/`active`/`recovery`), HUD state, on-body
passive visual state, a newly hand-drawn frame source with near-match pass,
VFX tags, and a real preview type; any gap downgrades it to `blocked` with
`evidence_gaps`. Roster/passive entries accept the same
`animation_phase`/`frame_source`/`gemini_reference`/`near_match_status`/
`identity_reference_frame`/`drawn_frame`/`vfx_tags`/`passive_visual_state`/
`hud_state`/`preview_type`/`blocker`/`next_milestone` fields, and single
captures take `--animation-phase`, `--interaction-case`, `--frame-source`,
`--gemini-reference`, `--near-match-status`, `--identity-reference-frame`,
`--drawn-frame`, `--blocker`, `--next-milestone`, `--vfx-tag` (repeatable),
`--passive-visual-state`, `--preview-type`.

VFX tag catalogue per character (unknown tags are rejected):
Fire Knight `fire-thin-trail`, `fire-crescent`, `fire-ring`,
`ember-trail`, `heat-column`; Wind Hashashin `wind-silver-cut`,
`afterimage`, `ankle-wind`, `wind-blade-spin`, `vortex-column`;
Ground Monk `ground-hand-stone`, `stone-shards`, `ground-crack`,
`stone-dust`, `stone-pillars`; Red Metal `red-metal-piston-sparks`,
`heat-vents-color`, `smoke-vent`, `jetpack`, `heat-shield`,
`charge-ring`, `chest-core-open`. Every animation frame must be newly
hand-drawn (`frame_source: newly_hand_drawn`); original frames are identity
references only, compared side-by-side on the contact sheet, and must
never be transformed into animation frames. Preview evidence must come
from the real game — missing frame/VFX/action is recorded as
missing/blocked, never replaced with a static fake.

## CI capture (GitHub Actions)

`.github/workflows/preview-capture.yml` (Issue #141) runs this harness on
a GitHub runner so a real-game preview does not need a local Godot/xvfb
setup:

- `workflow_dispatch` inputs: `target_ref` (required; branch or SHA of
  the game to capture), `character` (default `red_metal`), `action`
  (default `idle`), `frames`, `fps`, `scene`, `demo_args`
  (space-separated, forwarded as `--demo-arg` each) and
  `source_identity_ref`.
- The harness is checked out from the ref the workflow runs on and the
  game from `target_ref` into separate directories, so a target head
  that predates this harness can still be captured. The target's
  `tools/unpack_assets.py` (when present) and a headless `--import` run
  before capture; Godot 4.3-stable + xvfb + ffmpeg are installed on the
  runner, matching the Android CI / Headless Regression setup.
- The capture output directory is absolute (`$GITHUB_WORKSPACE/build/
  preview-capture/...`): Godot resolves a relative `--write-movie` path
  inside `--path target`, which would write frames under `target/build/`
  while the harness looks in the workspace and reports 0 frames.
- Output (`frames,gif,contact-sheet` + `manifest.json` + logs) is
  uploaded as artifact
  `preview-capture-<character>-<action>-<target-sha>` even on failure.
  The job fails clearly when the manifest is missing or its
  `status` is not `ok`, when `frame_count` (or the real frame PNG
  count) is below the requested `frames` (truncated capture), when no
  non-empty PNG frames exist, when all real frames are byte-identical
  (the contact sheet is excluded from the hash/YAVG checks, so it
  cannot mask a static capture), or when sampled frames look blank.
  Blank detection scales to full range before `signalstats`
  (`scale=out_range=full,signalstats`): signalstats alone reports
  limited-range luma (pure white `YAVG=235`, pure black `YAVG=16`), so
  full-range thresholds are required — a sampled frame fails when its
  full-range mean luma is `>= 245` (near-white, including light
  variation around white) or `<= 10` (near-black, including light
  variation around black). An empty, truncated or blank capture
  is never reported as a usable preview.
- On pull requests touching the workflow or this directory, the same
  job smoke-captures the PR head (`fire_knight`/`idle`) after running
  the harness unit tests, so CI proves the capture path with real
  frames before merge. After merge, dispatch the workflow with the
  exact head SHA to capture (for example a character PR head) and
  record the run id, artifact name/id, captured head SHA and manifest
  summary in the DONE report.

