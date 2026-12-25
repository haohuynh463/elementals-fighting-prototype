extends SceneTree
## Headless parity test for scripts/animation/animation_metadata_loader.gd
## (Issue #141). Run from the project root with Godot 4.3:
##
##   godot --headless --path . --script tools/animation_metadata/godot_loader_test.gd
##
## Valid idle/Attack01 fixtures must load with the same PASS verdict as
## tools/animation_metadata/validate_animation_metadata.py; each negative
## case must be rejected fail-closed with the named error. Prints one line
## per case plus a summary; exit code 0 = all pass, 1 = any failure.
## Fixtures are metadata examples only, not a claim that any character
## animation is production-ready.

const Loader := preload("res://scripts/animation/animation_metadata_loader.gd")

var _passed := 0
var _failed := 0


func _check(name: String, condition: bool, detail: String = "") -> void:
	if condition:
		_passed += 1
		print("PASS ", name)
	else:
		_failed += 1
		print("FAIL ", name, " ", detail)


func _expect_rejected(name: String, data: Dictionary, error_prefix: String) -> void:
	var errors: Array = Loader.validate(data)
	var found := false
	for e in errors:
		if String(e).begins_with(error_prefix):
			found = true
	_check(name, found, "expected error %s, got %s" % [error_prefix, str(errors)])


func _init() -> void:
	var idle := Loader.load_metadata("res://tools/animation_metadata/fixtures/red_metal_idle.json")
	_check("valid_idle_fixture_loads", idle["ok"], str(idle["errors"]))
	var attack := Loader.load_metadata("res://tools/animation_metadata/fixtures/red_metal_attack01.json")
	_check("valid_attack01_fixture_loads", attack["ok"], str(attack["errors"]))
	if not attack["ok"]:
		print("SUMMARY passed=%d failed=%d" % [_passed, _failed])
		quit(1)
		return
	var base: Dictionary = attack["data"]

	# Runtime contract: hitbox active on hit frame, cleared by disable
	# and by cancel/interrupt before the disable frame.
	_check("active_hitbox_on_hit_frame",
			Loader.active_hitboxes_at(base, 3) == ["fist"],
			str(Loader.active_hitboxes_at(base, 3)))
	_check("active_hitbox_cleared_after_disable",
			Loader.active_hitboxes_at(base, 4).is_empty(),
			str(Loader.active_hitboxes_at(base, 4)))
	_check("active_hitbox_cleared_by_cancel",
			Loader.active_hitboxes_at(base, 3, 3).is_empty(),
			str(Loader.active_hitboxes_at(base, 3, 3)))

	var pivot_drift: Dictionary = base.duplicate(true)
	pivot_drift["pivot"] = {"x": 127, "y": 240}
	_expect_rejected("reject_pivot_drift", pivot_drift, "pivot_drift:")

	var frame_pivot_drift: Dictionary = base.duplicate(true)
	frame_pivot_drift["frames"][2]["pivot"] = {"x": 128, "y": 241}
	_expect_rejected("reject_frame_pivot_drift", frame_pivot_drift, "frames[2]_pivot_drift:")

	var order_dup: Dictionary = base.duplicate(true)
	order_dup["frame_order"] = [0, 1, 2, 3, 3, 5, 6]
	_expect_rejected("reject_frame_order_duplicate", order_dup, "frame_order_not_permutation:")

	var event_out: Dictionary = base.duplicate(true)
	event_out["events"][1]["frame"] = 7 # one past the last frame
	_expect_rejected("reject_event_out_of_frame", event_out, "events[1]_frame_out_of_range:")

	var no_disable: Dictionary = base.duplicate(true)
	no_disable["events"] = no_disable["events"].filter(
			func(e: Dictionary) -> bool: return e["type"] != "hitbox_disable")
	for e in no_disable["events"]:
		if e["type"] == "hitbox_enable":
			e.erase("cancel_safe")
	_expect_rejected("reject_enable_without_disable_or_cancel_safe",
			no_disable, "hitbox_enable_without_disable_or_cancel_safe:")

	var canvas_bad: Dictionary = base.duplicate(true)
	canvas_bad["canvas"] = {"width": 128, "height": 256}
	_expect_rejected("reject_canvas_not_256x256", canvas_bad, "canvas_not_256x256:")

	var facing_bad: Dictionary = base.duplicate(true)
	facing_bad["facing"] = "left"
	_expect_rejected("reject_facing_not_right_only", facing_bad, "facing_not_right_only:")

	var unknown_field: Dictionary = base.duplicate(true)
	unknown_field["surprise"] = true
	_expect_rejected("reject_unknown_field", unknown_field, "unknown_field:surprise")

	var missing := Loader.load_metadata("res://tools/animation_metadata/fixtures/does_not_exist.json")
	_check("reject_missing_file", not missing["ok"], str(missing))

	print("SUMMARY passed=%d failed=%d" % [_passed, _failed])
	quit(0 if _failed == 0 else 1)
