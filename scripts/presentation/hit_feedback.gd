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


## Deterministic checks for headless regression (Issue #48): trigger
## raises trauma and yields a non-zero bounded offset, trauma decays
## back to zero, toggle/intensity 0 disable shake, reset is clean.
## Uses a throwaway instance so live shake state is untouched, and
## does not change DECAY_PER_SECOND/MAX_OFFSET tuning.
func self_test() -> bool:
	var h = get_script().new()
	if h.current_trauma() != 0.0 or h.update(0.016) != Vector2.ZERO:
		return false
	h.trigger_hit(0.5)
	if h.current_trauma() <= 0.0:
		return false
	var offset: Vector2 = h.update(0.016)
	if offset == Vector2.ZERO:
		return false
	if absf(offset.x) > MAX_OFFSET.x or absf(offset.y) > MAX_OFFSET.y:
		return false
	var frames := 0
	while h.current_trauma() > 0.0:
		h.update(0.016)
		frames += 1
		if frames > 120:
			return false
	if h.update(0.016) != Vector2.ZERO:
		return false
	h.trigger_hit(2.0)
	if h.current_trauma() != 1.0:
		return false
	h.reset()
	if h.current_trauma() != 0.0 or h.update(0.016) != Vector2.ZERO:
		return false
	h.trigger_hit(0.5)
	if h.toggle_shake():
		return false
	if h.current_trauma() != 0.0:
		return false
	h.trigger_hit(0.5)
	if h.current_trauma() != 0.0 or h.update(0.016) != Vector2.ZERO:
		return false
	if not h.toggle_shake():
		return false
	h.set_intensity_scale(0.0)
	h.trigger_hit(0.5)
	if h.current_trauma() != 0.0 or h.update(0.016) != Vector2.ZERO:
		return false
	h.set_intensity_scale(1.0)
	h.trigger_hit(0.5)
	if h.current_trauma() <= 0.0:
		return false
	h.reset()
	return h.current_trauma() == 0.0
