extends RefCounted
## Fail-closed Godot loader for animation event metadata (Issue #141).
##
## Godot-side parity with tools/animation_metadata/validate_animation_metadata.py:
## same fixed production spec (canvas 256x256, pivot/root/baseline locked to
## (128, 240), frames drawn facing right only and mirrored with flip_h,
## hitbox/hurtbox/projectile/VFX data separate from the sprite) and the same
## error names, so producer (Python validator) and consumer (Godot) reach the
## same verdict on the same JSON. Invalid metadata is rejected with explicit
## errors; nothing is auto-fixed or guessed.
##
## Usage:
##   var Loader := preload("res://scripts/animation/animation_metadata_loader.gd")
##   var result := Loader.load_metadata("res://path/to/metadata.json")
##   if not result["ok"]: push_error(str(result["errors"]))

const CANVAS_WIDTH := 256
const CANVAS_HEIGHT := 256
const PIVOT_X := 128
const PIVOT_Y := 240
const BASELINE_Y := 240
const SCHEMA_VERSION := 1

const EVENT_TYPES := [
	"attack_start",
	"hitbox_enable",
	"hitbox_disable",
	"projectile_spawn",
	"vfx_spawn",
	"land",
	"animation_complete",
]

const TOP_LEVEL_FIELDS := [
	"schema_version", "character_id", "animation_id", "is_attack",
	"loop", "canvas", "pivot", "root", "baseline_y", "fps", "facing",
	"flip_h_for_left", "frame_count", "frame_order", "frames",
	"hit_frames", "events", "hitboxes", "hurtboxes", "projectiles",
	"vfx",
]


static func load_metadata(path: String) -> Dictionary:
	## Read + parse + validate a metadata JSON file. Fail-closed:
	## returns {"ok": false, "errors": [...], "data": {}} on any problem.
	if not FileAccess.file_exists(path):
		return {"ok": false, "errors": ["metadata_file_missing:" + path], "data": {}}
	var text := FileAccess.get_file_as_string(path)
	var parsed: Variant = JSON.parse_string(text)
	if parsed == null:
		return {"ok": false, "errors": ["metadata_json_unparseable:" + path], "data": {}}
	var errors := validate(parsed)
	return {"ok": errors.is_empty(), "errors": errors, "data": parsed if errors.is_empty() else {}}


static func _is_int(value: Variant) -> bool:
	# JSON numbers arrive as float in Godot; accept integral values only.
	if typeof(value) == TYPE_INT:
		return true
	if typeof(value) == TYPE_FLOAT:
		return is_finite(value) and value == floor(value)
	return false


static func _is_number(value: Variant) -> bool:
	return (typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT) and is_finite(float(value))


static func _is_nonempty_str(value: Variant) -> bool:
	return typeof(value) == TYPE_STRING and not String(value).strip_edges().is_empty()


static func _check_point(errors: Array, label: String, point: Variant, expect_x: int, expect_y: int) -> void:
	if typeof(point) != TYPE_DICTIONARY or point.size() != 2 or not point.has("x") or not point.has("y"):
		errors.append(label + "_malformed")
		return
	if not _is_int(point["x"]) or not _is_int(point["y"]) or int(point["x"]) != expect_x or int(point["y"]) != expect_y:
		errors.append("%s_drift:%s,%s!=%d,%d" % [label, str(point["x"]), str(point["y"]), expect_x, expect_y])


static func _check_boxes(errors: Array, label: String, boxes: Variant) -> Dictionary:
	## Validate a hitbox/hurtbox/projectile/vfx list; return its ids as a set.
	var ids := {}
	if typeof(boxes) != TYPE_ARRAY:
		errors.append(label + "_not_list")
		return ids
	for i in boxes.size():
		var where := "%s[%d]" % [label, i]
		var box: Variant = boxes[i]
		if typeof(box) != TYPE_DICTIONARY:
			errors.append(where + "_not_object")
			continue
		var box_id: Variant = box.get("id")
		if not _is_nonempty_str(box_id):
			errors.append(where + "_missing_id")
		elif ids.has(box_id):
			errors.append(where + "_duplicate_id:" + String(box_id))
		else:
			ids[box_id] = true
		if box.get("separate_from_sprite") != true:
			errors.append(where + "_not_separate_from_sprite")
		var rect: Variant = box.get("rect")
		if rect != null:
			if typeof(rect) != TYPE_DICTIONARY or rect.size() != 4 \
					or not rect.has("x") or not rect.has("y") \
					or not rect.has("width") or not rect.has("height"):
				errors.append(where + "_rect_malformed")
			elif not (_is_number(rect["x"]) and _is_number(rect["y"]) \
					and _is_number(rect["width"]) and _is_number(rect["height"])):
				errors.append(where + "_rect_not_numeric")
			elif float(rect["width"]) <= 0.0 or float(rect["height"]) <= 0.0:
				errors.append(where + "_rect_non_positive_size")
	return ids


static func validate(data: Variant) -> Array:
	## Return a list of error strings; empty means the metadata passes.
	## Mirrors validate_animation_metadata() in the Python validator.
	var errors: Array = []
	if typeof(data) != TYPE_DICTIONARY:
		return ["metadata_not_object"]

	for field in data.keys():
		if field not in TOP_LEVEL_FIELDS:
			errors.append("unknown_field:" + String(field))
	for field in TOP_LEVEL_FIELDS:
		if field != "hit_frames" and not data.has(field):
			errors.append("missing_field:" + field)
	if not errors.is_empty():
		# Fail closed early: downstream checks assume the shape exists.
		errors.sort()
		return errors

	if not _is_int(data["schema_version"]) or int(data["schema_version"]) != SCHEMA_VERSION:
		errors.append("schema_version_unsupported:" + str(data["schema_version"]))
	for field in ["character_id", "animation_id"]:
		if not _is_nonempty_str(data[field]):
			errors.append(field + "_missing")
	for field in ["is_attack", "loop"]:
		if typeof(data[field]) != TYPE_BOOL:
			errors.append(field + "_not_bool")

	var canvas: Variant = data["canvas"]
	if typeof(canvas) != TYPE_DICTIONARY or canvas.size() != 2 \
			or not canvas.has("width") or not canvas.has("height"):
		errors.append("canvas_malformed")
	elif not _is_int(canvas["width"]) or not _is_int(canvas["height"]) \
			or int(canvas["width"]) != CANVAS_WIDTH or int(canvas["height"]) != CANVAS_HEIGHT:
		errors.append("canvas_not_256x256:%sx%s" % [str(canvas["width"]), str(canvas["height"])])

	_check_point(errors, "pivot", data["pivot"], PIVOT_X, PIVOT_Y)
	_check_point(errors, "root", data["root"], PIVOT_X, PIVOT_Y)
	if not _is_int(data["baseline_y"]) or int(data["baseline_y"]) != BASELINE_Y:
		errors.append("baseline_drift:%s!=%d" % [str(data["baseline_y"]), BASELINE_Y])

	if not _is_int(data["fps"]) or int(data["fps"]) < 1 or int(data["fps"]) > 60:
		errors.append("fps_invalid:" + str(data["fps"]))

	if data["facing"] != "right":
		errors.append("facing_not_right_only:" + str(data["facing"]))
	if data["flip_h_for_left"] != true:
		errors.append("flip_h_for_left_not_true")

	if not _is_int(data["frame_count"]) or int(data["frame_count"]) < 1:
		errors.append("frame_count_invalid:" + str(data["frame_count"]))
		return errors
	var frame_count := int(data["frame_count"])

	var order: Variant = data["frame_order"]
	if typeof(order) != TYPE_ARRAY or not order.all(func(f: Variant) -> bool: return _is_int(f)):
		errors.append("frame_order_not_int_list")
	elif order.size() != frame_count:
		errors.append("frame_order_length:%d!=%d" % [order.size(), frame_count])
	else:
		var sorted_order: Array = order.map(func(f: Variant) -> int: return int(f))
		sorted_order.sort()
		var expected: Array = []
		for i in frame_count:
			expected.append(i)
		if sorted_order != expected:
			# Covers duplicates, gaps, and out-of-range indices in one check.
			errors.append("frame_order_not_permutation:" + str(order))

	var frames: Variant = data["frames"]
	if typeof(frames) != TYPE_ARRAY:
		errors.append("frames_not_list")
		frames = []
	if frames.size() != frame_count:
		errors.append("frames_length:%d!=%d" % [frames.size(), frame_count])
	var seen_indices := {}
	for i in frames.size():
		var where := "frames[%d]" % i
		var frame: Variant = frames[i]
		if typeof(frame) != TYPE_DICTIONARY:
			errors.append(where + "_not_object")
			continue
		var index: Variant = frame.get("index")
		if not _is_int(index) or int(index) < 0 or int(index) >= frame_count:
			errors.append(where + "_index_out_of_range:" + str(index))
		elif seen_indices.has(int(index)):
			errors.append("%s_duplicate_index:%d" % [where, int(index)])
		else:
			seen_indices[int(index)] = true
		if frame.get("alignment") != "fixed_pivot":
			errors.append(where + "_alignment_not_fixed_pivot:" + str(frame.get("alignment")))
		if frame.get("center_on_bounding_box"):
			errors.append(where + "_center_on_bounding_box_forbidden")
		_check_point(errors, where + "_pivot", frame.get("pivot"), PIVOT_X, PIVOT_Y)
		var bbox: Variant = frame.get("bounding_box")
		if bbox != null:
			if typeof(bbox) != TYPE_DICTIONARY or bbox.size() != 4 \
					or not bbox.has("x") or not bbox.has("y") \
					or not bbox.has("width") or not bbox.has("height"):
				errors.append(where + "_bounding_box_malformed")
			elif not (_is_number(bbox["x"]) and _is_number(bbox["y"]) \
					and _is_number(bbox["width"]) and _is_number(bbox["height"])):
				errors.append(where + "_bounding_box_not_numeric")
			elif float(bbox["width"]) <= 0.0 or float(bbox["height"]) <= 0.0 \
					or float(bbox["x"]) < 0.0 or float(bbox["y"]) < 0.0 \
					or float(bbox["x"]) + float(bbox["width"]) > CANVAS_WIDTH \
					or float(bbox["y"]) + float(bbox["height"]) > CANVAS_HEIGHT:
				errors.append(where + "_bounding_box_outside_canvas")

	var hitbox_ids := _check_boxes(errors, "hitboxes", data["hitboxes"])
	_check_boxes(errors, "hurtboxes", data["hurtboxes"])
	var projectile_ids := _check_boxes(errors, "projectiles", data["projectiles"])
	var vfx_ids := _check_boxes(errors, "vfx", data["vfx"])

	var hit_frames: Variant = data.get("hit_frames")
	if hit_frames != null:
		if typeof(hit_frames) != TYPE_ARRAY \
				or not hit_frames.all(func(f: Variant) -> bool: return _is_int(f)):
			errors.append("hit_frames_not_int_list")
			hit_frames = null
		else:
			var seen_hit := {}
			for f in hit_frames:
				if int(f) < 0 or int(f) >= frame_count:
					errors.append("hit_frame_out_of_range:%d" % int(f))
				if seen_hit.has(int(f)):
					errors.append("hit_frames_duplicate")
				seen_hit[int(f)] = true

	var events: Variant = data["events"]
	if typeof(events) != TYPE_ARRAY:
		errors.append("events_not_list")
		return errors

	var enable_frames: Array = []
	var open_hitboxes := {} # hitbox_id -> [frame, cancel_safe]
	var has_attack_start := false
	# Pair enable/disable in playback order (frame, then list order),
	# so the JSON list order alone cannot hide or invent a pairing.
	var indices: Array = []
	for i in events.size():
		indices.append(i)
	indices.sort_custom(func(a: int, b: int) -> bool:
		var ea: Variant = events[a]
		var eb: Variant = events[b]
		var fa := int(ea.get("frame", 0)) if typeof(ea) == TYPE_DICTIONARY and _is_int(ea.get("frame")) else 0
		var fb := int(eb.get("frame", 0)) if typeof(eb) == TYPE_DICTIONARY and _is_int(eb.get("frame")) else 0
		return fa < fb if fa != fb else a < b)
	for i in indices:
		var where := "events[%d]" % i
		var event: Variant = events[i]
		if typeof(event) != TYPE_DICTIONARY:
			errors.append(where + "_not_object")
			continue
		var etype: Variant = event.get("type")
		var frame: Variant = event.get("frame")
		if etype not in EVENT_TYPES:
			errors.append(where + "_unknown_event_type:" + str(etype))
			continue
		if not _is_int(frame) or int(frame) < 0 or int(frame) >= frame_count:
			errors.append(where + "_frame_out_of_range:" + str(frame))
			continue
		match etype:
			"attack_start":
				has_attack_start = true
			"animation_complete":
				if int(frame) != frame_count - 1:
					errors.append("%s_animation_complete_not_last_frame:%d" % [where, int(frame)])
			"hitbox_enable":
				enable_frames.append(int(frame))
				var hid: Variant = event.get("hitbox_id")
				if not hitbox_ids.has(hid):
					errors.append(where + "_unknown_hitbox_id:" + str(hid))
				elif open_hitboxes.has(hid):
					errors.append(where + "_hitbox_double_enable:" + String(hid))
				else:
					open_hitboxes[hid] = [int(frame), event.get("cancel_safe") == true]
			"hitbox_disable":
				var hid2: Variant = event.get("hitbox_id")
				if not hitbox_ids.has(hid2):
					errors.append(where + "_unknown_hitbox_id:" + str(hid2))
				elif not open_hitboxes.has(hid2):
					errors.append(where + "_hitbox_disable_without_enable:" + String(hid2))
				else:
					open_hitboxes.erase(hid2)
			"projectile_spawn":
				if not projectile_ids.has(event.get("projectile_id")):
					errors.append(where + "_unknown_projectile_id:" + str(event.get("projectile_id")))
			"vfx_spawn":
				if not vfx_ids.has(event.get("vfx_id")):
					errors.append(where + "_unknown_vfx_id:" + str(event.get("vfx_id")))

	var open_ids := open_hitboxes.keys()
	open_ids.sort()
	for hid in open_ids:
		if not open_hitboxes[hid][1]:
			# An enabled hitbox must be turned off explicitly, or be
			# declared cancel-safe so cancel/interrupt clears it.
			errors.append("hitbox_enable_without_disable_or_cancel_safe:%s@%d" % [String(hid), open_hitboxes[hid][0]])

	if data["is_attack"] == true:
		if not has_attack_start:
			errors.append("attack_missing_attack_start")
		if enable_frames.is_empty():
			errors.append("attack_missing_hitbox_enable")
		if hit_frames == null or (typeof(hit_frames) == TYPE_ARRAY and hit_frames.is_empty()):
			errors.append("attack_missing_hit_frame")
		else:
			var hit_set := {}
			for f in hit_frames:
				hit_set[int(f)] = true
			for frame in enable_frames:
				if not hit_set.has(frame):
					errors.append("hitbox_enable_frame_not_hit_frame:%d" % frame)
	elif not enable_frames.is_empty():
		errors.append("non_attack_has_hitbox_enable")

	return errors


static func active_hitboxes_at(data: Dictionary, frame: int, cancelled_at: int = -1) -> Array:
	## Hitbox ids active on `frame`; cancel/interrupt clears them all
	## (cancelled_at >= 0). Mirrors active_hitboxes_at() in Python.
	if cancelled_at >= 0 and frame >= cancelled_at:
		return []
	var active := {}
	for event in data.get("events", []):
		if typeof(event) != TYPE_DICTIONARY or not _is_int(event.get("frame")) \
				or int(event["frame"]) > frame:
			continue
		if event.get("type") == "hitbox_enable":
			active[event.get("hitbox_id")] = true
		elif event.get("type") == "hitbox_disable":
			active.erase(event.get("hitbox_id"))
	var ids := active.keys()
	ids.sort()
	return ids
