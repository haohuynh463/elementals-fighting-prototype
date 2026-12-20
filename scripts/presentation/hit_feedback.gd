extends RefCounted
## Presentation-only camera shake for successful hits (Issue #27).
##
## The combat code only reports a hit strength. This module owns the
## trauma state and returns a world-layer offset; it never changes
## damage, hitboxes, fighter positions, HUD, or touch controls.

var shake_enabled := true
var intensity_scale := 1.0

var _trauma := 0.0
var _time := 0.0

const DECAY_PER_SECOND := 1.8
const MAX_OFFSET := Vector2(10.0, 7.0)
const MIN_TRAUMA := 0.001


func trigger_hit(strength: float) -> void:
	if not shake_enabled or intensity_scale <= 0.0:
		return
	_trauma = clampf(_trauma + maxf(strength, 0.0), 0.0, 1.0)


func update(delta: float) -> Vector2:
	if not shake_enabled or intensity_scale <= 0.0 or _trauma <= MIN_TRAUMA:
		_trauma = 0.0
		return Vector2.ZERO

	_time += maxf(delta, 0.0)
	_trauma = maxf(0.0, _trauma - DECAY_PER_SECOND * maxf(delta, 0.0))
	if _trauma <= MIN_TRAUMA:
		_trauma = 0.0
		return Vector2.ZERO

	# Trauma squared keeps light hits subtle while heavy hits and
	# specials read clearly. Smooth sine combinations avoid the
	# per-frame random jitter that can feel harsh on a small screen.
	var amount := _trauma * _trauma * clampf(intensity_scale, 0.0, 1.0)
	return Vector2(
		sin(_time * 67.0) + 0.45 * sin(_time * 113.0),
		cos(_time * 59.0) + 0.45 * cos(_time * 97.0)
	) / 1.45 * MAX_OFFSET * amount


func toggle_shake() -> bool:
	shake_enabled = not shake_enabled
	if not shake_enabled:
		reset()
	return shake_enabled


func set_intensity_scale(value: float) -> void:
	intensity_scale = clampf(value, 0.0, 1.0)
	if intensity_scale <= 0.0:
		reset()


func reset() -> void:
	_trauma = 0.0
	_time = 0.0


func current_trauma() -> float:
	return _trauma
