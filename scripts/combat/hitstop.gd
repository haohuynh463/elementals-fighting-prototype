extends RefCounted
## Gameplay-owned hitstop for confirmed hits (Issue #31).
##
## Combat code reports a confirmed hit (attack name + blocked flag);
## this module owns the freeze timer and tuning. It never changes
## damage, health, meter, AI, roster, or balance values. The caller
## freezes fighter/world updates while advance() returns true and
## keeps HUD, touch controls, menus, and the match timer running.
##
## Tuning (seconds, before intensity scaling): light attacks freeze
## briefly, heavy/special attacks longer, blocked hits shortest.
## Total freeze stays inside the 40-90 ms band from the work order.

const DURATIONS := {
	"attack1": 0.045,
	"air_attack": 0.045,
	"attack2": 0.060,
	"attack3": 0.075,
	"special": 0.090,
}
const BLOCKED_DURATION := 0.040
const DEFAULT_DURATION := 0.045

var enabled := true
var intensity_scale := 1.0

var _remaining := 0.0


func duration_for(attack: String, blocked: bool = false) -> float:
	if blocked:
		return BLOCKED_DURATION
	return float(DURATIONS.get(attack, DEFAULT_DURATION))


## Start (or extend) the freeze for a confirmed hit. Whiffs never
## call this. Returns the freeze length applied, 0 when off.
func trigger_hit(attack: String, blocked: bool = false) -> float:
	if not enabled or intensity_scale <= 0.0:
		return 0.0
	var freeze := duration_for(attack, blocked) * clampf(intensity_scale, 0.0, 1.0)
	# A second hit during the freeze may extend it, never shorten it.
	_remaining = maxf(_remaining, freeze)
	return freeze


## Consume real frame time. Returns true while the world must stay
## frozen for this frame; the first false means play has resumed.
func advance(delta: float) -> bool:
	if _remaining <= 0.0:
		return false
	_remaining = maxf(0.0, _remaining - maxf(delta, 0.0))
	return true


func is_active() -> bool:
	return _remaining > 0.0


func remaining() -> float:
	return _remaining


func toggle() -> bool:
	enabled = not enabled
	if not enabled:
		reset()
	return enabled


func set_intensity_scale(value: float) -> void:
	intensity_scale = clampf(value, 0.0, 1.0)
	if intensity_scale <= 0.0:
		reset()


func reset() -> void:
	_remaining = 0.0


## Deterministic checks for headless regression (trigger lengths by
## attack weight, resume after the freeze, off/intensity controls,
## retrigger never shortens). Whiff/no-trigger is guaranteed by the
## caller only reporting confirmed hits.
func self_test() -> bool:
	var h = get_script().new()
	if not (h.duration_for("attack1") < h.duration_for("attack2")):
		return false
	if not (h.duration_for("attack2") < h.duration_for("attack3")):
		return false
	if not (h.duration_for("attack3") < h.duration_for("special")):
		return false
	if h.duration_for("special", true) > h.duration_for("attack1"):
		return false
	for attack in DURATIONS:
		var d: float = h.duration_for(attack)
		if d < 0.040 or d > 0.090:
			return false
	if h.advance(0.016):
		return false
	if h.trigger_hit("attack1") <= 0.0 or not h.is_active():
		return false
	var frames := 0
	while h.advance(0.016):
		frames += 1
		if frames > 30:
			return false
	if h.is_active() or frames < 2:
		return false
	h.trigger_hit("special")
	var before: float = h.remaining()
	h.trigger_hit("attack1")
	if h.remaining() < before:
		return false
	h.reset()
	h.set_intensity_scale(0.5)
	if absf(h.trigger_hit("special") - 0.045) > 0.0001:
		return false
	h.set_intensity_scale(0.0)
	if h.trigger_hit("special") != 0.0 or h.is_active():
		return false
	h.set_intensity_scale(1.0)
	h.toggle()
	if h.trigger_hit("special") != 0.0 or h.is_active():
		return false
	return true
