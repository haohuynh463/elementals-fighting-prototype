# Rion — Animation (prototype v2)

**Trạng thái:** Asset từ `RION_RED_CORE_2D` pack v2 (30/12/2026, 76 animation /
532 frame, 45 VFX / 326 frame, audio 41 WAV + 41 OGG) tích hợp vào prototype
trên branch `lead/rion-integration-v2` qua `tools/import_rion_assets.py`.
QA pack v2: 6/6 suite PASS_WITH_WARNINGS. Chưa tuyên bố đạt chuẩn production.

## Spec frame

- Canvas 256×256, pivot (128,240), baseline y=240, animation 12 FPS,
  vẽ hướng phải, trái dùng `flip_h`, PNG RGBA, filter nearest.
- Game import 27 animation / 197 frame vào `assets/rion/<anim>/NN.png`,
  12 VFX / 82 frame vào `assets/vfx/rion_<effect>/NN.png`, 13 SFX WAV vào
  `assets/audio/rion/`, portrait/avatar/character-select + 4 icon kỹ năng
  vào `assets/ui/rion/`.

| Animation game | Nguồn pack v2 | Frame |
|---|---|---:|
| idle / run / walk | Idle/idle, Movement/run, Movement/walk_forward | 8/8/8 |
| jump_up / jump_down / land | jump_ascent / jump_descent / landing | 4/4/5 |
| roll / defend | dash_forward / guard | 6/4 |
| hurt / knockback / death | hit_light / knockback / Defeat/death | 5/7/12 |
| attack1..4 | attack1_jab_right, attack2_jab_left, attack3_cross_right, attack4_palm_laser | 6/6/8/8 |
| skill1_on / skill1_off | skill1_ground_to_hover / skill1_shutdown | 6/6 |
| hover_idle / hover_move | skill1_hover_idle / skill1_hover_forward | 8/8 |
| skill2 | skill2_activation | 6 |
| skill3_transform / cross1 / cross2 / beam | skill3_transform, skill3_cross_right/left, skill3_ultimate_beam | 10/8/8/10 |
| overheat | skill3_overheat_immobilized | 8 |
| intro / victory | Victory/intro, Victory/victory | 10/10 |

## Loại trừ bắt buộc: skill2_disappear

QA visual pack v2 kết luận **FAIL** cho `skill2_disappear` (cần vẽ lại).
Animation này **không được import và không dùng trong game**; khiên biến mất
dùng VFX `Shield/shield_idle` (game: `rion_shield_hex`) + sprite
`skill2_activation`. `skill3_ultimate_beam` v2 đủ thân nhân vật 10/10 frame.

## VFX / audio đi kèm (pack v2)

- VFX: punch_trail, hit_spark, laser_projectile, shield_idle, jet_exhaust,
  overload_tier1..4, overheat_smoke_sparks, ultimate_beam,
  limiter_disengage (tên game giữ alias `rion_*` cũ).
- Audio WAV: jab_right, heavy_punch, laser_fire, shield_pulse, shield_impact,
  hover_loop, limiter_disengage, ultimate_beam, critical_alarm, hurt_light,
  death, ui_select, victory_sting (tên game giữ alias cũ).

## Rủi ro visual đã biết (QA pack v2)

- PASS_WITH_WARNINGS: một số pose còn góc 3/4 thay vì side profile thuần,
  cỡ thân lệch nhẹ giữa animation. Cần QA visual trong game (identity cạnh
  mẫu, chân bám đất, trọng tâm, chuỗi lực đòn đấm, không thừa tay/lơ
  lửng/lắc lư) và Hào duyệt preview trước khi tuyên bố đạt.
