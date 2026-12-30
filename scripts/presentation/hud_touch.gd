extends Node
## Presentation-only HUD / touch-button state layer (Issue #141).
##
## This module owns button labels, layout, state presentation and the
## passive/resource readouts. It never changes damage, hitboxes, AI,
## cooldown constants or balance: it only reads fighter dictionaries.
## Gameplay fields that do not exist on current main yet (cooldowns,
## combo_stage, heat/arc_charge, passive counters, charging) are read
## defensively when a gameplay slice provides them, so the same HUD
## keeps working when PR #200 / later slices land those states.

const ACTION_DEFS := {
	"attack1": {"label": "ĐÁNH", "key": "J"},
	"attack2": {"label": "SKILL 1", "key": "K"},
	"attack3": {"label": "SKILL 2", "key": "L"},
	"special": {"label": "TUYỆT CHIÊU", "key": "U"},
}
const COMBO_MAX := {
	"fire_knight": 3,
	"wind_hashashin": 4,
	"ground_monk": 3,
	# Mixed Red Metal design chốt 25/12/2026 (amend 8059013267):
	# combo 4 đòn, Skill 1 Repulsor Shot (nạp tia), Skill 2 Thruster
	# Assault, nội tại Arc Charge + Nhiệt động cơ.
	"red_metal": 4,
	"rion": 4,
}
const PASSIVE_NAMES := {
	"fire_knight": "Dấu lửa",
	"wind_hashashin": "Nhịp gió",
	"ground_monk": "Quán tính đá",
	"red_metal": "Arc + Nhiệt",
	"rion": "Quá Tải",
}
const ULTIMATE_COST := 50.0
# Presentation-only window for the ĐÁNH chain indicator. It does not
# change which attack fires or any damage value; gameplay slices that
# provide combo_stage/combo_window_left override this readout.
const COMBO_INDICATOR_WINDOW := 1.1

var buttons := {}
var overlays := {}
var passive_labels := {}
var heat_bars := {}
var _flash_until := {}
var _resource_flash_until := 0.0
var _combo_stage := 0
var _combo_until := 0.0
var _last_player_state := ""


static func combo_max_for(char_id: String) -> int:
	return int(COMBO_MAX.get(char_id, 3))


static func _num(fighter: Dictionary, key: String, fallback := 0.0) -> float:
	return float(fighter.get(key, fallback))


static func button_state(action: String, fighter: Dictionary) -> Dictionary:
	# Priority per docs/HUD_TOUCH_POLISH.md HUD-1:
	# locked_overheat > charging > active > cooldown >
	# insufficient_resource > ready (ultimate_ready is ready+glow).
	var state := String(fighter.get("state", "idle"))
	var cooldowns: Dictionary = fighter.get("cooldowns", {})
	var cooldown_left := float(cooldowns.get(action, 0.0))
	var cooldown_total := float(fighter.get("cooldown_totals", {}).get(action, maxf(cooldown_left, 0.001)))
	if action != "attack1" and bool(fighter.get("overheated", false)):
		return {"state": "locked_overheat", "detail": "QUÁ NHIỆT", "ratio": 1.0}
	var charging_action := String(fighter.get("charging_action", ""))
	if bool(fighter.get("charging", false)) and charging_action == action:
		var ratio := clampf(_num(fighter, "charge_ratio"), 0.0, 1.0)
		return {"state": "charging", "detail": "NẠP %d%%" % int(round(ratio * 100.0)), "ratio": ratio}
	var active_action := state
	if state == "air_attack":
		active_action = "attack1"
	if active_action == action:
		var left := maxf(0.0, _num(fighter, "state_duration") - _num(fighter, "state_time"))
		return {"state": "active", "detail": "%.1fs" % left, "ratio": 0.0}
	if cooldown_left > 0.0:
		return {
			"state": "cooldown",
			"detail": "%.1fs" % cooldown_left,
			"ratio": clampf(cooldown_left / maxf(cooldown_total, 0.001), 0.0, 1.0),
		}
	if action == "special":
		if String(fighter.get("id", "")) == "rion":
			if bool(fighter.get("skill3", false)):
				return {"state": "active", "detail": "CHIÊU 3", "ratio": 0.0}
			return {"state": "ready", "detail": "PHÁ TRẦN", "ratio": 0.0}
		var energy := _num(fighter, "energy")
		if energy < ULTIMATE_COST:
			return {
				"state": "insufficient_resource",
				"detail": "%d/%d nộ" % [int(floor(energy)), int(ULTIMATE_COST)],
				"ratio": clampf(energy / ULTIMATE_COST, 0.0, 1.0),
			}
		return {"state": "ultimate_ready", "detail": "SẴN SÀNG", "ratio": 1.0}
	return {"state": "ready", "detail": "", "ratio": 0.0}


static func passive_text(fighter: Dictionary) -> String:
	var char_id := String(fighter.get("id", ""))
	var name := String(PASSIVE_NAMES.get(char_id, "Nội tại"))
	match char_id:
		"rion":
			# Main HUD already shows the dedicated Overload bar + status
			# label for Rion; avoid a duplicate passive readout.
			return ""
		"fire_knight":
			if fighter.has("fire_marks") or fighter.has("burn_time_left"):
				return "%s: %d dấu • %.1fs" % [name, int(fighter.get("fire_marks", 0)), _num(fighter, "burn_time_left")]
		"wind_hashashin":
			if fighter.has("wind_rhythm"):
				return "%s: mức %d" % [name, int(fighter.get("wind_rhythm", 0))]
		"ground_monk":
			if fighter.has("stone_armor"):
				return "%s: giáp %d" % [name, int(round(_num(fighter, "stone_armor")))]
		"red_metal":
			var arc := int(fighter.get("arc_charge", 0))
			var pips := ""
			for i in range(4):
				pips += "#" if i < arc else "-"
			var heat := _num(fighter, "heat")
			var heat_max := maxf(1.0, _num(fighter, "heat_max", 100.0))
			var suffix := " • QUÁ NHIỆT" if bool(fighter.get("overheated", false)) else (" • CHARGED" if arc >= 4 else "")
			return "Arc [%s] %d/4 • Nhiệt %d/%d%s" % [pips, arc, int(round(heat)), int(round(heat_max)), suffix]
	# Current main has no passive gameplay state for the three shipped
	# fighters yet; show the passive name with an explicit empty marker
	# instead of inventing a counter.
	return "%s: —" % name


func build_passive_readouts(parent: Node) -> void:
	# Passive labels sit under the energy bars (y=112, height 14) on
	# both sides; heat bars only appear for Red Metal / heat fields.
	for side in ["player", "cpu"]:
		var label := Label.new()
		label.position = Vector2(58, 140) if side == "player" else Vector2(802, 140)
		label.size = Vector2(420, 26)
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT if side == "player" else HORIZONTAL_ALIGNMENT_RIGHT
		label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		label.add_theme_font_size_override("font_size", 19)
		label.add_theme_color_override("font_color", Color(1, 0.92, 0.75))
		label.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.85))
		label.add_theme_constant_override("shadow_offset_x", 2)
		label.add_theme_constant_override("shadow_offset_y", 2)
		parent.add_child(label)
		passive_labels[side] = label
		var bar := ProgressBar.new()
		bar.position = Vector2(58, 170) if side == "player" else Vector2(802, 170)
		bar.size = Vector2(300, 10)
		bar.min_value = 0
		bar.max_value = 100
		bar.value = 0
		bar.show_percentage = false
		bar.fill_mode = ProgressBar.FILL_BEGIN_TO_END if side == "player" else ProgressBar.FILL_END_TO_BEGIN
		bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
		bar.visible = false
		var fill := StyleBoxFlat.new()
		fill.bg_color = Color(1, 0.45, 0.15)
		fill.corner_radius_top_left = 3
		fill.corner_radius_top_right = 3
		fill.corner_radius_bottom_left = 3
		fill.corner_radius_bottom_right = 3
		bar.add_theme_stylebox_override("fill", fill)
		var bg := StyleBoxFlat.new()
		bg.bg_color = Color(0.16, 0.16, 0.2, 0.9)
		bg.corner_radius_top_left = 3
		bg.corner_radius_top_right = 3
		bg.corner_radius_bottom_left = 3
		bg.corner_radius_bottom_right = 3
		bar.add_theme_stylebox_override("background", bg)
		parent.add_child(bar)
		heat_bars[side] = bar
	# Ultimate threshold markers at the midpoint of each energy bar
	# (bars start x=55 / x=745, width 480, cost 50/100).
	for x in [55.0 + 240.0, 745.0 + 240.0]:
		var marker := Label.new()
		marker.text = "▼50"
		marker.position = Vector2(x - 18, 124)
		marker.size = Vector2(36, 18)
		marker.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		marker.mouse_filter = Control.MOUSE_FILTER_IGNORE
		marker.add_theme_font_size_override("font_size", 13)
		marker.add_theme_color_override("font_color", Color(1, 0.85, 0.4))
		parent.add_child(marker)


func build_touch_controls(layer: CanvasLayer, on_button: Callable) -> void:
	# Layout (1280x720 design viewport, stretch canvas_items/keep):
	# movement bottom-left, action cluster bottom-right with ĐÁNH the
	# widest, TUYỆT CHIÊU separated above the cluster to avoid
	# mis-taps. Every touch target is >= 96x56 design px with >= 12px
	# gaps (HUD-4.1/HUD-4.2 spec targets at design resolution).
	var defs := [
		["left", "◀", Vector2(24, 532), Vector2(96, 64)],
		["right", "▶", Vector2(132, 532), Vector2(96, 64)],
		["jump", "NHẢY", Vector2(240, 532), Vector2(96, 64)],
		["defend", "ĐỠ", Vector2(24, 608), Vector2(96, 64)],
		["roll", "LĂN", Vector2(132, 608), Vector2(96, 64)],
		["select", "CHỌN NV", Vector2(581, 608), Vector2(118, 64)],
		["restart", "ĐẤU LẠI", Vector2(848, 608), Vector2(104, 64)],
		["special", "TUYỆT CHIÊU", Vector2(1064, 452), Vector2(168, 56)],
		["attack2", "SKILL 1", Vector2(848, 532), Vector2(104, 64)],
		["attack3", "SKILL 2", Vector2(964, 532), Vector2(104, 64)],
		["attack1", "ĐÁNH", Vector2(1080, 532), Vector2(152, 64)],
	]
	for d in defs:
		var action: String = d[0]
		var b := Button.new()
		b.text = d[1]
		b.position = d[2]
		b.size = d[3]
		b.focus_mode = Control.FOCUS_NONE
		b.modulate = Color(1, 1, 1, 0.82)
		b.add_theme_font_size_override("font_size", 17)
		b.add_theme_color_override("font_color", Color(1, 1, 1))
		b.add_theme_color_override("font_hover_color", Color(1, 0.95, 0.8))
		b.add_theme_color_override("font_pressed_color", Color(1, 0.9, 0.6))
		var normal := StyleBoxFlat.new()
		normal.bg_color = Color(0.05, 0.08, 0.13, 0.78)
		normal.border_color = Color(0.85, 0.9, 1.0, 0.55)
		normal.border_width_left = 2
		normal.border_width_right = 2
		normal.border_width_top = 2
		normal.border_width_bottom = 2
		normal.corner_radius_top_left = 12
		normal.corner_radius_top_right = 12
		normal.corner_radius_bottom_left = 12
		normal.corner_radius_bottom_right = 12
		b.add_theme_stylebox_override("normal", normal)
		var pressed_style := normal.duplicate() as StyleBoxFlat
		pressed_style.bg_color = Color(0.35, 0.25, 0.08, 0.9)
		pressed_style.border_color = Color(1, 0.85, 0.4, 0.95)
		b.add_theme_stylebox_override("pressed", pressed_style)
		b.add_theme_stylebox_override("hover", pressed_style)
		b.button_down.connect(func() -> void: on_button.call(action, true))
		b.button_up.connect(func() -> void: on_button.call(action, false))
		# Slide-off cancels a held movement/defend button (HUD-4.4);
		# action buttons are edge-triggered on press by design.
		b.mouse_exited.connect(func() -> void:
			if action in ["left", "right", "defend"]:
				on_button.call(action, false)
		)
		layer.add_child(b)
		buttons[action] = b
		if ACTION_DEFS.has(action):
			var overlay := ColorRect.new()
			overlay.color = Color(0, 0, 0, 0.45)
			overlay.position = Vector2.ZERO
			overlay.size = Vector2(b.size.x, 0)
			overlay.mouse_filter = Control.MOUSE_FILTER_IGNORE
			b.add_child(overlay)
			overlays[action] = overlay


func note_unavailable(action: String) -> void:
	# Visual feedback only (HUD-5): flash the pressed button, and the
	# energy readout when the ultimate lacks resource. No resource is
	# spent here; gameplay decides activation.
	var now := Time.get_ticks_msec() / 1000.0
	_flash_until[action] = now + 0.28
	if action == "special":
		_resource_flash_until = now + 0.45


func reset_combo_indicator() -> void:
	_combo_stage = 0
	_combo_until = 0.0
	_last_player_state = ""


func _track_combo(player: Dictionary, now: float) -> Dictionary:
	# Prefer real gameplay combo fields when present.
	if player.has("combo_stage"):
		return {
			"stage": int(player.get("combo_stage", 0)),
			"max": int(player.get("combo_max", combo_max_for(String(player.get("id", ""))))),
			"window_left": _num(player, "combo_window_left"),
		}
	var state := String(player.get("state", "idle"))
	if state != _last_player_state:
		if state in ["attack1", "air_attack"]:
			_combo_stage = _combo_stage + 1 if now <= _combo_until else 1
			var max_stage := combo_max_for(String(player.get("id", "")))
			if _combo_stage > max_stage:
				_combo_stage = 1
			_combo_until = now + COMBO_INDICATOR_WINDOW
		elif state in ["attack2", "attack3", "special", "roll", "jump_up", "hurt"]:
			_combo_stage = 0
			_combo_until = 0.0
		_last_player_state = state
	if _combo_stage > 0 and now > _combo_until and state not in ["attack1", "air_attack"]:
		_combo_stage = 0
	return {
		"stage": _combo_stage,
		"max": combo_max_for(String(player.get("id", ""))),
		"window_left": maxf(0.0, _combo_until - now),
	}


func refresh(player: Dictionary, cpu: Dictionary, energy_bars: Dictionary) -> void:
	if player.is_empty() or cpu.is_empty():
		return
	var now := Time.get_ticks_msec() / 1000.0
	var combo := _track_combo(player, now)
	for action in ACTION_DEFS.keys():
		var b: Button = buttons.get(action)
		if b == null:
			continue
		var info := button_state(action, player)
		var def: Dictionary = ACTION_DEFS[action]
		var detail := String(info.detail)
		if action == "attack1" and int(combo.stage) > 0:
			detail = "%d/%d" % [int(combo.stage), int(combo.max)]
		b.text = "%s\n%s%s" % [def.label, def.key, (" • " + detail) if detail != "" else ""]
		var base := Color(1, 1, 1, 0.88)
		match String(info.state):
			"active":
				base = Color(1.25, 1.15, 0.8, 0.98)
			"cooldown", "insufficient_resource":
				base = Color(0.78, 0.8, 0.88, 0.92)
			"locked_overheat":
				base = Color(1.2, 0.45, 0.4, 0.9)
			"charging":
				base = Color(0.75, 1.1, 1.25, 0.98)
			"ultimate_ready":
				var pulse := 0.92 + 0.14 * sin(now * 6.0)
				base = Color(1.3 * pulse, 1.05 * pulse, 0.45, 1.0)
		if now < float(_flash_until.get(action, 0.0)):
			base = Color(1.6, 1.3, 0.7, 1.0)
		b.modulate = base
		var overlay: ColorRect = overlays.get(action)
		if overlay != null:
			var ratio := 0.0
			if String(info.state) == "cooldown":
				ratio = float(info.ratio)
			elif String(info.state) == "charging":
				ratio = 1.0 - float(info.ratio)
			overlay.size = Vector2(b.size.x, b.size.y * clampf(ratio, 0.0, 1.0))
	for side in ["player", "cpu"]:
		var fighter: Dictionary = player if side == "player" else cpu
		var label: Label = passive_labels.get(side)
		if label != null:
			label.text = passive_text(fighter)
		var bar: ProgressBar = heat_bars.get(side)
		if bar != null:
			var show_heat := String(fighter.get("id", "")) == "red_metal" or fighter.has("heat")
			bar.visible = show_heat
			if show_heat:
				bar.max_value = maxf(1.0, _num(fighter, "heat_max", 100.0))
				bar.value = clampf(_num(fighter, "heat"), 0.0, bar.max_value)
	var energy_bar: ProgressBar = energy_bars.get("player_energy")
	if energy_bar != null:
		energy_bar.modulate = Color(1.7, 1.35, 0.6) if now < _resource_flash_until else Color.WHITE


func self_test() -> bool:
	var ready := {"id": "fire_knight", "state": "idle", "energy": 35.0}
	if String(button_state("attack1", ready).state) != "ready":
		return false
	if String(button_state("special", ready).state) != "insufficient_resource":
		return false
	ready["energy"] = 50.0
	if String(button_state("special", ready).state) != "ultimate_ready":
		return false
	var cooling := {"id": "wind_hashashin", "state": "idle", "energy": 0.0, "cooldowns": {"attack2": 1.2}, "cooldown_totals": {"attack2": 2.0}}
	var cd := button_state("attack2", cooling)
	if String(cd.state) != "cooldown" or absf(float(cd.ratio) - 0.6) > 0.001:
		return false
	var hot := {"id": "red_metal", "state": "idle", "energy": 80.0, "overheated": true, "arc_charge": 4, "heat": 100.0, "heat_max": 100.0}
	if String(button_state("attack2", hot).state) != "locked_overheat":
		return false
	if String(button_state("attack1", hot).state) != "ready":
		return false
	if combo_max_for("red_metal") != 4 or combo_max_for("wind_hashashin") != 4 or combo_max_for("fire_knight") != 3:
		return false
	if not passive_text(hot).contains("Arc [####] 4/4"):
		return false
	var rion := {"id": "rion", "state": "idle", "energy": 0.0, "overload": 42.0, "skill3": false}
	if String(button_state("special", rion).state) != "ready":
		return false
	if combo_max_for("rion") != 4 or passive_text(rion) != "":
		return false
	var charging := {"id": "red_metal", "state": "idle", "energy": 0.0, "charging": true, "charging_action": "attack2", "charge_ratio": 0.5}
	if String(button_state("attack2", charging).state) != "charging":
		return false
	return true
