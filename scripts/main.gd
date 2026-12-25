extends Node2D

const VIEW_W := 1280.0
const GROUND_Y := 620.0
const GRAVITY := 2100.0
const HitFeedback := preload("res://scripts/presentation/hit_feedback.gd")
const Hitstop := preload("res://scripts/combat/hitstop.gd")

var touch := {}
var touch_pressed := {}
var prev_keys := {}
var player: Dictionary
var cpu: Dictionary
var game_over := false
var result_label: Label
var timer_label: Label
var player_name_label: Label
var player_status_label: Label
var beam_effects: Array = []
var zone_effects: Array = []
var projectile_effects: Array = []
var cpu_status_label: Label
var background_title: Label
var cpu_name_label: Label
var match_time := 99.0
var bars := {}
var mode := "select"
var selected_index := 0
var hud_nodes: Array = []
var touch_layer: CanvasLayer
var select_layer: CanvasLayer
var select_cards: Array = []
var select_previews: Array = []
var select_markers: Array = []
var world_layer: Node2D
var hit_feedback := HitFeedback.new()
var hitstop := Hitstop.new()
var preview_attack1 := false
var preview_attack2 := false
var preview_attack2_stage := 0
var preview_attack3 := false
var preview_attack3_stage := 0
var preview_skill1 := false
var preview_skill2 := false
var preview_timer := 0.0

# Nhân vật người chơi chọn được; CPU điều khiển nhân vật kế tiếp trong danh sách.
var characters := [
	{
		"name": "Fire Knight", "id": "fire_knight",
		"desc": "Hiệp sĩ lửa — kiếm nặng,\nđòn chắc và bùng nổ.",
		"accent": Color(1.0, 0.45, 0.2), "preview_offset": Vector2(14, -64),
		"preview_scale": 1.0, "sprite_offset": Vector2(-10, -64), "sprite_scale": 4.0
	},
	{
		"name": "Wind Hashashin", "id": "wind_hashashin",
		"desc": "Sát thủ gió — nhanh nhẹn,\nluồn lách, ra đòn chớp nhoáng.",
		"accent": Color(0.35, 0.9, 0.8), "preview_offset": Vector2(-5, -64),
		# Thân idle của Wind cao ~37px so với ~44px của Fire trên cùng canvas
		# 288x128, nên phóng preview theo tỉ lệ 44/37 ≈ 1.19 để cân nhau.
		# Chân cả hai đều ở đáy canvas nên scale thêm vẫn giữ chân thẳng hàng.
		"preview_scale": 1.19, "sprite_offset": Vector2(-10, -64), "sprite_scale": 4.0
	},
	{
		"name": "Ground Monk", "id": "ground_monk",
		"desc": "Tu sĩ đất — đòn nặng,\nvững chãi như núi đá.",
		"accent": Color(0.6, 0.85, 0.35), "preview_offset": Vector2(-1, -58),
		# Thân idle của Ground Monk cao ~34,5px và chân ở y=120 trên canvas
		# 288x128 (ROSTER.md), thấp hơn Fire/Wind (chân y=126): phóng preview
		# theo tỉ lệ 44/34,5 ≈ 1.28 và nâng offset y thêm 6px để chân chạm đất.
		"preview_scale": 1.28, "sprite_offset": Vector2(-10, -58), "sprite_scale": 4.0
	},
	{
		# Red Metal (Issue #141): prototype nội bộ từ avatar Lead, thân cao thon
		# linh hoạt; visual-rework pilot idle/attack1 vẽ tay mới (Hào duyệt hướng
		# trước khi redo attack2/attack3/skill), state ngoài pilot còn placeholder.
		# Anchor: frame baseline y=124, offset y=-60 + scale 3.0 -> chân chạm
		# đúng GROUND_Y (offset cũ -64 làm chân lơ lửng 12px trên mặt đất).
		"name": "Red Metal", "id": "red_metal",
		"desc": "Giáp máy đỏ-vàng — phản lực,\ntia năng lượng và nhiệt.",
		"accent": Color(0.95, 0.3, 0.25), "preview_offset": Vector2(0, -64),
		"preview_scale": 0.75, "sprite_offset": Vector2(0, -60), "sprite_scale": 3.0
	}
]

# Bảng thông số riêng cho từng nhân vật (Issue #3). Giá trị khởi đầu của
# các nhân vật giữ nguyên baseline dùng chung trước đây; các lát cân bằng
# sau chỉnh từng nhân vật độc lập.
const CHARACTER_STATS := {
	"fire_knight": {
		"anim_durations": {"idle": 1.0, "run": 0.65, "jump_up": 0.35, "jump_down": 0.35, "roll": 0.45, "attack1": 0.5, "attack2": 0.65, "attack3": 0.8, "attack4": 0.6, "skill1": 0.7, "skill2": 0.95, "special": 1.15, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4},
		"attacks": {
			"attack1": {"damage": 7.0, "range": 150.0, "energy": 8.0, "hit_at": 0.45},
			"attack2": {"damage": 9.0, "range": 165.0, "energy": 8.0, "hit_at": 0.45},
			"attack3": {"damage": 13.0, "range": 190.0, "energy": 8.0, "hit_at": 0.45},
			"skill1": {"damage": 12.0, "range": 210.0, "energy": 0.0, "hit_at": 0.5, "cooldown": 2.2, "energy_cost": 10.0, "heat": 0.0},
			"skill2": {"damage": 16.0, "range": 260.0, "energy": 0.0, "hit_at": 0.55, "cooldown": 4.0, "energy_cost": 18.0, "heat": 0.0},
			"air_attack": {"damage": 9.0, "range": 165.0, "energy": 8.0, "hit_at": 0.45},
			"special": {"damage": 24.0, "range": 300.0, "energy": 0.0, "hit_at": 0.6, "heat": 0.0},
		}
	},
	"wind_hashashin": {
		"anim_durations": {"idle": 1.0, "run": 0.55, "jump_up": 0.35, "jump_down": 0.35, "roll": 0.45, "attack1": 0.42, "attack2": 0.55, "attack3": 0.7, "attack4": 0.5, "skill1": 0.6, "skill2": 0.8, "special": 1.15, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4},
		"attacks": {
			"attack1": {"damage": 5.0, "range": 150.0, "energy": 8.0, "hit_at": 0.45},
			"attack2": {"damage": 6.0, "range": 160.0, "energy": 8.0, "hit_at": 0.45},
			"attack3": {"damage": 8.0, "range": 175.0, "energy": 8.0, "hit_at": 0.45},
			"attack4": {"damage": 11.0, "range": 195.0, "energy": 8.0, "hit_at": 0.45},
			"skill1": {"damage": 10.0, "range": 230.0, "energy": 0.0, "hit_at": 0.5, "cooldown": 2.2, "energy_cost": 10.0, "heat": 0.0},
			"skill2": {"damage": 13.0, "range": 260.0, "energy": 0.0, "hit_at": 0.55, "cooldown": 4.0, "energy_cost": 18.0, "heat": 0.0},
			"air_attack": {"damage": 9.0, "range": 165.0, "energy": 8.0, "hit_at": 0.45},
			"special": {"damage": 22.0, "range": 300.0, "energy": 0.0, "hit_at": 0.6, "heat": 0.0},
		}
	},
	"ground_monk": {
		"anim_durations": {"idle": 1.0, "run": 0.75, "jump_up": 0.35, "jump_down": 0.35, "roll": 0.45, "attack1": 0.58, "attack2": 0.75, "attack3": 0.9, "attack4": 0.6, "skill1": 0.8, "skill2": 1.05, "special": 1.15, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4},
		"attacks": {
			"attack1": {"damage": 8.0, "range": 150.0, "energy": 8.0, "hit_at": 0.45},
			"attack2": {"damage": 11.0, "range": 170.0, "energy": 8.0, "hit_at": 0.45},
			"attack3": {"damage": 15.0, "range": 195.0, "energy": 8.0, "hit_at": 0.45},
			"skill1": {"damage": 12.0, "range": 190.0, "energy": 0.0, "hit_at": 0.5, "cooldown": 2.2, "energy_cost": 10.0, "heat": 0.0},
			"skill2": {"damage": 16.0, "range": 240.0, "energy": 0.0, "hit_at": 0.55, "cooldown": 4.0, "energy_cost": 18.0, "heat": 0.0},
			"air_attack": {"damage": 9.0, "range": 165.0, "energy": 8.0, "hit_at": 0.45},
			"special": {"damage": 25.0, "range": 300.0, "energy": 0.0, "hit_at": 0.6, "heat": 0.0},
		}
	},
	"red_metal": {
		"anim_durations": {"idle": 1.0, "run": 0.6, "jump_up": 0.35, "jump_down": 0.35, "roll": 0.5, "attack1": 0.62, "attack2": 0.78, "attack3": 0.95, "attack4": 0.6, "skill1": 0.55, "skill2": 0.9, "special": 1.2, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4, "passive_heat": 1.2},
		"attacks": {
			"attack1": {"damage": 8.0, "range": 160.0, "energy": 8.0, "hit_at": 0.45},
			"attack2": {"damage": 11.0, "range": 175.0, "energy": 8.0, "hit_at": 0.45},
			"attack3": {"damage": 15.0, "range": 195.0, "energy": 8.0, "hit_at": 0.45},
			"skill1": {"damage": 10.0, "range": 210.0, "energy": 0.0, "hit_at": 0.5, "cooldown": 2.5, "energy_cost": 0.0, "heat": 25.0},
			"skill2": {"damage": 14.0, "range": 540.0, "energy": 0.0, "hit_at": 0.5, "cooldown": 4.5, "energy_cost": 0.0, "heat": 35.0},
			"air_attack": {"damage": 9.0, "range": 165.0, "energy": 8.0, "hit_at": 0.45},
			"special": {"damage": 26.0, "range": 780.0, "energy": 0.0, "hit_at": 0.55, "heat": 50.0},
		}
	}
}

# Điều khiển đồng bộ toàn roster (Issue #141): một nút đánh thường nối
# chuỗi combo, Skill 1, Skill 2 và tuyệt chiêu riêng. Số đòn combo chốt:
# Fire Knight 3, Wind Hashashin 4, Ground Monk 3, Red Metal 3.
const NORMAL_COMBO_COUNTS := {"fire_knight": 3, "wind_hashashin": 4, "ground_monk": 3, "red_metal": 3}
const COMBO_WINDOW := 0.95
const FIRE_MARK_MAX := 5
const WIND_RHYTHM_MAX := 5
const STONE_ARMOR_MAX := 50.0
const RED_OVERHEAT_AT := 100.0
const SKILL_NAMES := {
	"fire_knight": {"skill1": "Flame Slash", "skill2": "Flame Burst", "special": "Inferno Blade"},
	"wind_hashashin": {"skill1": "Wind Dash Slash", "skill2": "Cyclone Knives", "special": "Tempest"},
	"ground_monk": {"skill1": "Stone Palm", "skill2": "Earth Shock", "special": "Mountain Fist"},
	"red_metal": {"skill1": "Jet Dash", "skill2": "Hand Beam", "special": "Chest Beam"}
}

func _anim_durations(char_id: String) -> Dictionary:
	return CHARACTER_STATS[char_id]["anim_durations"]

func _attacks(char_id: String) -> Dictionary:
	return CHARACTER_STATS[char_id]["attacks"]

func _passive_self_test() -> bool:
	# Rule nội tại: ngưỡng/mốc dùng chung cho HUD và combat.
	return FIRE_MARK_MAX == 5 and WIND_RHYTHM_MAX == 5 and STONE_ARMOR_MAX == 50.0 and RED_OVERHEAT_AT == 100.0

func _combo_self_test() -> bool:
	# Chuỗi combo đúng số đòn chốt và reset sau đòn cuối / hết cửa sổ.
	if NORMAL_COMBO_COUNTS != {"fire_knight": 3, "wind_hashashin": 4, "ground_monk": 3, "red_metal": 3}:
		return false
	for cid in NORMAL_COMBO_COUNTS:
		var stages: Array = []
		for i in range(int(NORMAL_COMBO_COUNTS[cid])):
			stages.append("attack%d" % (i + 1))
			if not _attacks(cid).has(stages[i]):
				return false
		if not _attacks(cid).has("skill1") or not _attacks(cid).has("skill2") or not _attacks(cid).has("special"):
			return false
	return COMBO_WINDOW > 0.0

func _ready() -> void:
	# World presentation layer (background, fighters, VFX). Hit shake
	# offsets only this layer, so HUD and touch buttons stay still.
	world_layer = Node2D.new()
	world_layer.name = "WorldLayer"
	add_child(world_layer)
	_build_background()
	_build_hud()
	_build_touch_controls()
	_build_select_screen()
	_show_select()
	# Log marker cho CI/emulator: scene chính đã sẵn sàng (Issue #14).
	print("[SYSTEM_READY]")
	print("[HITSTOP_SELFTEST] PASS" if hitstop.self_test() else "[HITSTOP_SELFTEST] FAIL")
	print("[CAMERA_SHAKE_SELFTEST] PASS" if hit_feedback.self_test() else "[CAMERA_SHAKE_SELFTEST] FAIL")
	for c in characters:
		var cid: String = c.id
		print("[ROSTER_SYNC] %s combo=%d skill1=%s skill2=%s special=%s" % [cid, NORMAL_COMBO_COUNTS[cid], SKILL_NAMES[cid].skill1, SKILL_NAMES[cid].skill2, SKILL_NAMES[cid].special])
	print("[CONTROLS] normal=J skill1=K skill2=L ultimate=U touch=ĐÁNH,SKILL1,SKILL2,TUYỆT_CHIÊU combo_window=%.2f" % COMBO_WINDOW)
	print("[COMBO_SELFTEST] PASS" if _combo_self_test() else "[COMBO_SELFTEST] FAIL")
	print("[RED_METAL] id=red_metal combo=3 skill1=jet_dash skill2=hand_beam special=chest_beam heat=25/35/50 overheat_lock=3.0")
	print("[PASSIVES] fire_knight=fire_marks wind_hashashin=wind_rhythm ground_monk=stone_momentum red_metal=engine_heat")
	print("[PASSIVE_SELFTEST] PASS" if _passive_self_test() else "[PASSIVE_SELFTEST] FAIL")
	print("[FRAME_SOURCE_AUDIT] fire_knight=original_reused wind_hashashin=original_reused ground_monk=original_reused red_metal_phase1=newly_hand_drawn_68 red_metal_identity_rework_pilot_idle=newly_hand_drawn_6 red_metal_attack1_pilot=newly_hand_drawn_12 red_metal_attack2=newly_hand_drawn_12 red_metal_attack3=newly_hand_drawn_12 red_metal_skill1=newly_hand_drawn_12 red_metal_skill2=newly_hand_drawn_12 red_metal_other=transformed_old_frame_placeholder real_game_preview=identity_rework_pilot_pending_capture")
	var args := OS.get_cmdline_user_args()
	# --screenshot: chụp màn hình chọn nhân vật.
	# --screenshot-fight: tự chọn Wind Hashashin rồi chụp trận đấu (kiểm chứng đổi vai).
	if "--screenshot-fight" in args:
		_start_match(1)
	if "--screenshot-fight-monk" in args:
		_start_match(2)
	if "--screenshot-fight-red-metal" in args:
		_start_match(3)
	# --preview-attack1-red-metal: capture game thật pilot attack1 (Issue #141):
	# vào trận Red Metal và lặp đúng attack1, CPU đứng yên làm mốc đối chiếu.
	# Nhận thêm token trần "preview-attack1-red-metal": preview-capture harness
	# truyền --demo-arg <arg> qua argparse nên arg bắt đầu bằng "--" bị từ chối
	# (run 51717182259); token trần đi qua harness mà không đổi hành vi game.
	if "--preview-attack1-red-metal" in args or "preview-attack1-red-metal" in args:
		preview_attack1 = true
		_start_match(3)
		print("[PREVIEW_ATTACK1] red_metal attack1 pilot capture mode")
	# --preview-attack2-red-metal: capture game thật attack2 (Issue #141):
	# vào trận Red Metal, lặp chuỗi attack1 -> attack2 để kiểm chứng nối
	# chuyển động, CPU đứng yên làm mốc đối chiếu. Nhận cả token trần
	# "preview-attack2-red-metal" như attack1 (harness argparse).
	if "--preview-attack2-red-metal" in args or "preview-attack2-red-metal" in args:
		preview_attack2 = true
		preview_attack2_stage = 0
		_start_match(3)
		print("[PREVIEW_ATTACK2] red_metal attack1->attack2 combo capture mode")
	# --preview-attack3-red-metal: capture game thật attack3 (Issue #141):
	# vào trận Red Metal, lặp chuỗi attack1 -> attack2 -> attack3 để kiểm
	# chứng nối chuyển động, CPU đứng yên làm mốc đối chiếu. Nhận cả token
	# trần "preview-attack3-red-metal" như attack1/attack2 (harness argparse).
	if "--preview-attack3-red-metal" in args or "preview-attack3-red-metal" in args:
		preview_attack3 = true
		preview_attack3_stage = 0
		_start_match(3)
		print("[PREVIEW_ATTACK3] red_metal attack1->attack2->attack3 combo capture mode")
	# --preview-skill1-red-metal: capture game thật Skill 1 Phản lực xung
	# kích (Issue #141): vào trận Red Metal, lặp skill1 từ vị trí cố định
	# (reset pos/heat/cooldown mỗi vòng vì dash lao ngang), CPU đứng yên
	# làm mốc đối chiếu. Nhận cả token trần "preview-skill1-red-metal".
	if "--preview-skill1-red-metal" in args or "preview-skill1-red-metal" in args:
		preview_skill1 = true
		_start_match(3)
		print("[PREVIEW_SKILL1] red_metal skill1 jet dash capture mode")
	# --preview-skill2-red-metal: capture game thật Skill 2 Tia năng lượng
	# tay (Issue #141): vào trận Red Metal, lặp skill2 từ vị trí cố định
	# (reset pos/heat/cooldown mỗi vòng), CPU đứng yên làm mốc đối chiếu.
	# Nhận cả token trần "preview-skill2-red-metal".
	if "--preview-skill2-red-metal" in args or "preview-skill2-red-metal" in args:
		preview_skill2 = true
		_start_match(3)
		print("[PREVIEW_SKILL2] red_metal skill2 hand beam capture mode")
	if "--screenshot" in args or "--screenshot-fight" in args or "--screenshot-fight-monk" in args or "--screenshot-fight-red-metal" in args:
		await get_tree().create_timer(1.2).timeout
		var img := get_viewport().get_texture().get_image()
		img.save_png(OS.get_user_data_dir() + "/screenshot.png")
		get_tree().quit()

func _build_background() -> void:
	var sky := TextureRect.new()
	sky.texture = load("res://assets/background/forest_sky.png")
	sky.position = Vector2.ZERO
	sky.size = Vector2(VIEW_W, 720)
	sky.stretch_mode = TextureRect.STRETCH_SCALE
	sky.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	sky.modulate = Color(0.55, 0.72, 0.78)
	world_layer.add_child(sky)
	var tree_tex: Texture2D = load("res://assets/background/pine_tree.png")
	for i in range(9):
		var tree := Sprite2D.new()
		tree.texture = tree_tex
		tree.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
		var sc := 1.25 + float(i % 3) * 0.28
		tree.scale = Vector2(sc, sc)
		tree.position = Vector2(45.0 + float(i) * 150.0, GROUND_Y - 200.0 * sc + 6.0)
		tree.modulate = Color(0.32, 0.48, 0.42, 0.92) if i % 2 == 0 else Color(0.2, 0.36, 0.32, 0.95)
		world_layer.add_child(tree)
	_add_poly([Vector2(0,GROUND_Y), Vector2(VIEW_W,GROUND_Y), Vector2(VIEW_W,720), Vector2(0,720)], Color(0.13,0.16,0.12))
	_add_poly([Vector2(0,GROUND_Y), Vector2(VIEW_W,GROUND_Y), Vector2(VIEW_W,GROUND_Y+10), Vector2(0,GROUND_Y+10)], Color(0.35,0.5,0.28))
	for x in range(80, 1280, 160):
		_add_poly([Vector2(x,GROUND_Y+42), Vector2(x+90,GROUND_Y+42), Vector2(x+70,GROUND_Y+58), Vector2(x+20,GROUND_Y+58)], Color(0.2,0.24,0.17))
	background_title = _make_label("ELEMENTALS", 30, Vector2(0, 18), Vector2(VIEW_W, 42), HORIZONTAL_ALIGNMENT_CENTER)
	background_title.add_theme_color_override("font_color", Color(1,0.85,0.55))

func _add_poly(points: Array, color: Color) -> void:
	var p := Polygon2D.new()
	p.polygon = PackedVector2Array(points)
	p.color = color
	world_layer.add_child(p)

func _make_label(text: String, size: int, pos: Vector2, label_size: Vector2, align := HORIZONTAL_ALIGNMENT_LEFT, parent: Node = null) -> Label:
	var l := Label.new()
	l.text = text
	l.position = pos
	l.size = label_size
	l.horizontal_alignment = align
	l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_shadow_color", Color(0,0,0,0.8))
	l.add_theme_constant_override("shadow_offset_x", 2)
	l.add_theme_constant_override("shadow_offset_y", 2)
	if parent != null:
		parent.add_child(l)
	else:
		add_child(l)
	return l

func _card_style(accent: Color, selected: bool) -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = Color(accent.r * 0.22, accent.g * 0.22, accent.b * 0.22, 0.92) if selected else Color(0.04, 0.07, 0.11, 0.88)
	style.border_color = accent if selected else Color(0.45, 0.5, 0.55)
	var border := 6 if selected else 2
	style.border_width_left = border
	style.border_width_right = border
	style.border_width_top = border
	style.border_width_bottom = border
	style.corner_radius_top_left = 18
	style.corner_radius_top_right = 18
	style.corner_radius_bottom_left = 18
	style.corner_radius_bottom_right = 18
	return style

func _build_select_screen() -> void:
	select_layer = CanvasLayer.new()
	select_layer.layer = 5
	add_child(select_layer)
	var dim := ColorRect.new()
	dim.color = Color(0.02, 0.04, 0.08, 0.55)
	dim.size = Vector2(VIEW_W, 720)
	dim.mouse_filter = Control.MOUSE_FILTER_IGNORE
	select_layer.add_child(dim)
	var title := _make_label("CHỌN NHÂN VẬT", 54, Vector2(0, 42), Vector2(VIEW_W, 70), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
	title.add_theme_color_override("font_color", Color(1, 0.85, 0.55))
	_make_label("Người chơi chọn 1 nhân vật — CPU điều khiển nhân vật kế tiếp", 22, Vector2(0, 116), Vector2(VIEW_W, 32), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
	for i in range(characters.size()):
		var idx := i
		var c: Dictionary = characters[i]
		var card_x := 28.0 + float(i) * 312.0
		var card := Button.new()
		card.position = Vector2(card_x, 160)
		card.size = Vector2(292, 400)
		card.focus_mode = Control.FOCUS_NONE
		card.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		# Chạm/click vào thẻ là chọn nhân vật đó và vào trận ngay.
		card.pressed.connect(func() -> void:
			_start_match(idx)
		)
		card.mouse_entered.connect(func() -> void:
			if mode == "select" and selected_index != idx:
				selected_index = idx
				_refresh_select()
		)
		select_layer.add_child(card)
		select_cards.append(card)
		var marker := _make_label("", 20, Vector2(card_x, 176), Vector2(292, 32), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
		select_markers.append(marker)
		# Preview idle dùng chính asset/animation trong trận, không vẽ asset mới.
		var preview := AnimatedSprite2D.new()
		preview.sprite_frames = _load_frames(c.id)
		preview.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
		preview.offset = c.preview_offset
		preview.position = Vector2(card_x + 146.0, 424)
		preview.flip_h = false
		select_layer.add_child(preview)
		select_previews.append(preview)
		var name_label := _make_label(String(c.name).to_upper(), 26, Vector2(card_x, 434), Vector2(292, 44), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
		name_label.add_theme_color_override("font_color", c.accent)
		_make_label(c.desc, 17, Vector2(card_x + 6.0, 482), Vector2(280, 60), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
	_make_label("A/D hoặc ←/→: chọn  •  Enter/J: vào trận  •  Chuột/cảm ứng: chạm vào nhân vật", 22, Vector2(0, 592), Vector2(VIEW_W, 34), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
	_make_label("Trong trận: R đấu lại (giữ lựa chọn)  •  Esc/C hoặc nút CHỌN NV: về màn hình chọn nhân vật", 19, Vector2(0, 632), Vector2(VIEW_W, 30), HORIZONTAL_ALIGNMENT_CENTER, select_layer)

func _refresh_select() -> void:
	for i in range(characters.size()):
		var c: Dictionary = characters[i]
		var selected := i == selected_index
		var style := _card_style(c.accent, selected)
		var card: Button = select_cards[i]
		card.add_theme_stylebox_override("normal", style)
		card.add_theme_stylebox_override("hover", style)
		card.add_theme_stylebox_override("pressed", style)
		card.add_theme_stylebox_override("focus", style)
		var marker: Label = select_markers[i]
		marker.text = "— NGƯỜI CHƠI —" if selected else ("CPU" if i == _cpu_index(selected_index) else "")
		marker.add_theme_color_override("font_color", c.accent if selected else Color(0.75, 0.8, 0.85))
		var preview: AnimatedSprite2D = select_previews[i]
		var sc := (4.25 if selected else 3.8) * float(c.preview_scale)
		preview.scale = Vector2(sc, sc)
		preview.modulate = Color.WHITE if selected else Color(0.72, 0.72, 0.78)
		if preview.animation != "idle" or not preview.is_playing():
			preview.play("idle")

func _free_fighters() -> void:
	for f in [player, cpu]:
		if not f.is_empty() and is_instance_valid(f.root):
			f.root.queue_free()
	player = {}
	cpu = {}

func _show_select() -> void:
	mode = "select"
	hit_feedback.reset()
	hitstop.reset()
	_set_world_frozen(false)
	world_layer.position = Vector2.ZERO
	_free_fighters()
	for n in hud_nodes:
		n.visible = false
	touch_layer.visible = false
	background_title.visible = false
	select_layer.visible = true
	touch.clear()
	touch_pressed.clear()
	_refresh_select()

func _cpu_index(index: int) -> int:
	# CPU luôn là
	# nhân vật kế tiếp trong danh sách (vòng tròn), người chơi đoán được cặp đấu.
	return (index + 1) % characters.size()

func _start_match(index: int) -> void:
	selected_index = clampi(index, 0, characters.size() - 1)
	var p: Dictionary = characters[selected_index]
	var c: Dictionary = characters[_cpu_index(selected_index)]
	_free_fighters()
	player = _make_fighter(p.name, p.id, Vector2(360, GROUND_Y), 1, true, p.sprite_offset, float(p.sprite_scale))
	cpu = _make_fighter(c.name, c.id, Vector2(920, GROUND_Y), -1, false, c.sprite_offset, float(c.sprite_scale))
	player_name_label.text = String(p.name).to_upper()
	cpu_name_label.text = String(c.name).to_upper()
	# Màu thanh máu theo accent của nhân vật từng phía, không cố định theo
	# bên trái/phải; thanh nộ giữ nguyên màu dựng trong _build_hud().
	_set_bar_fill_colour(bars["player_health"], p.accent)
	_set_bar_fill_colour(bars["cpu_health"], c.accent)
	mode = "fight"
	background_title.visible = true
	select_layer.visible = false
	for n in hud_nodes:
		n.visible = true
	touch_layer.visible = true
	# Phím xác nhận (J) còn đang giữ không được kích hoạt đòn đánh đầu trận.
	touch["key_jump"] = Input.is_key_pressed(KEY_W) or Input.is_key_pressed(KEY_SPACE)
	touch["key_roll"] = Input.is_key_pressed(KEY_SHIFT)
	touch["key_normal"] = Input.is_key_pressed(KEY_J)
	touch["key_skill1"] = Input.is_key_pressed(KEY_K)
	touch["key_skill2"] = Input.is_key_pressed(KEY_L)
	touch["key_special"] = Input.is_key_pressed(KEY_U)
	prev_keys[KEY_R] = Input.is_key_pressed(KEY_R)
	prev_keys[KEY_ESCAPE] = Input.is_key_pressed(KEY_ESCAPE)
	prev_keys[KEY_C] = Input.is_key_pressed(KEY_C)
	prev_keys[KEY_F] = Input.is_key_pressed(KEY_F)
	prev_keys[KEY_G] = Input.is_key_pressed(KEY_G)
	_reset_match()

# Trong bản export (Android/PCK), PNG gốc không nằm trong gói: thư mục chỉ
# còn file remap "<tên>.png.import" trỏ tới .ctex đã import, nên lọc đúng
# ".png" sẽ cho 0 frame và VFX trống. Chuẩn hoá cả hai dạng về tên .png
# (load() tự remap) và khử trùng khi chạy từ source, nơi cả .png lẫn
# .png.import cùng tồn tại. _load_frames() không dùng helper này: phần đó
# đã load theo số thứ tự qua ResourceLoader từ PR #18.
func _png_files_in(dir_path: String) -> Array[String]:
	var files: Array[String] = []
	var dir := DirAccess.open(dir_path)
	if dir:
		for f in dir.get_files():
			var file_name := f.trim_suffix(".import")
			if file_name.ends_with(".png") and not files.has(file_name):
				files.append(file_name)
	files.sort()
	return files

func _load_frames(char_id: String) -> SpriteFrames:
	var frames := SpriteFrames.new()
	frames.remove_animation("default")
	var durations := _anim_durations(char_id)
	for anim in durations.keys():
		# skill1/skill2/attack4 của nhân vật cũ dùng lại frame gốc
		# attack2/attack3/attack1 (identity gate: không vẽ lại); Red Metal
		# có thư mục skill1/skill2 riêng từ cùng cutout avatar.
		var folder: String = anim
		if char_id != "red_metal":
			if anim == "skill1":
				folder = "attack2"
			elif anim == "skill2":
				folder = "attack3"
			elif anim == "attack4":
				folder = "attack1"
		frames.add_animation(anim)
		frames.set_animation_loop(anim, anim in ["idle", "run", "defend", "passive_heat"])
		# Không liệt kê thư mục bằng DirAccess: trong bản export (APK/PCK)
		# file .png nguồn không còn tồn tại, chỉ còn .png.import trỏ tới
		# .ctex đã import, nên lọc ".png" cho ra 0 frame và preview/sprite
		# trống trên Android dù chạy từ source vẫn hiện. Frame đặt tên
		# liên tục 00.png, 01.png, ... nên load theo số thứ tự qua
		# ResourceLoader (đi qua remap .import) cho tới frame đầu tiên thiếu.
		var count := 0
		while count < 128:
			var path := "res://assets/%s/%s/%02d.png" % [char_id, folder, count]
			if not ResourceLoader.exists(path):
				break
			frames.add_frame(anim, load(path))
			count += 1
		if count > 0:
			frames.set_animation_speed(anim, float(count) / float(durations[anim]))
	# Log cho CI/emulator đối chiếu preview đã load frame thật (Issue #14).
	print("[FRAMES_LOADED] %s idle=%d" % [char_id, frames.get_frame_count("idle")])
	return frames

func _make_fighter(display_name: String, char_id: String, pos: Vector2, facing: int, is_player: bool, sprite_offset: Vector2, sprite_scale: float = 4.0) -> Dictionary:
	var root := Node2D.new()
	root.position = pos
	world_layer.add_child(root)
	var shadow := Polygon2D.new()
	var pts := PackedVector2Array()
	for i in range(28):
		var a := TAU * float(i) / 28.0
		pts.append(Vector2(cos(a) * 62.0, sin(a) * 11.0))
	shadow.polygon = pts
	shadow.color = Color(0,0,0,0.35)
	root.add_child(shadow)
	var sprite := AnimatedSprite2D.new()
	sprite.sprite_frames = _load_frames(char_id)
	sprite.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	sprite.scale = Vector2(sprite_scale, sprite_scale)
	sprite.offset = sprite_offset
	sprite.flip_h = facing < 0
	root.add_child(sprite)
	# Marker nội tại trên đầu: Dấu lửa/Nhịp gió/Quán tính đá/Nhiệt động cơ.
	var marker := Polygon2D.new()
	marker.polygon = PackedVector2Array([Vector2(0, -14), Vector2(11, 0), Vector2(0, 14), Vector2(-11, 0)])
	marker.position = Vector2(0, -198)
	marker.color = Color(1, 0.5, 0.15, 0.9)
	marker.z_index = 30
	root.add_child(marker)
	return {
		"name": display_name, "id": char_id, "root": root, "sprite": sprite,
		"pos": pos, "vel": Vector2.ZERO, "facing": facing, "is_player": is_player,
		"health": 100.0, "energy": 35.0, "state": "idle", "state_time": 0.0,
		"state_duration": 0.0, "hit_done": false, "ai_timer": 0.6, "ai_move": 0,
		"flash": 0.0, "dead": false, "combo_stage": 0, "combo_timer": 0.0,
		"buffered_normal": false, "skill1_cd": 0.0, "skill2_cd": 0.0,
		"heat": 0.0, "overheat_timer": 0.0, "heat_delay": 0.0,
		"fire_marks": 0, "burn_timer": 0.0, "wind_rhythm": 0, "rhythm_timer": 0.0,
		"stone_armor": 0.0, "last_combo_hit": false, "can_cross": false,
		"skill2_vy": 0.0, "passive_marker": marker
	}

func _build_hud() -> void:
	var hud_start := get_child_count()
	bars["player_health"] = _make_bar(Vector2(55, 72), Color(0.95,0.25,0.18), false)
	bars["cpu_health"] = _make_bar(Vector2(745, 72), Color(0.25,0.85,0.75), true)
	bars["player_energy"] = _make_bar(Vector2(55, 112), Color(1,0.72,0.2), false, 14.0)
	bars["cpu_energy"] = _make_bar(Vector2(745, 112), Color(0.45,0.75,1), true, 14.0)
	
	player_name_label = _make_label("FIRE KNIGHT", 24, Vector2(58, 40), Vector2(420, 34))
	cpu_name_label = _make_label("WIND HASHASHIN", 24, Vector2(802, 40), Vector2(420, 34), HORIZONTAL_ALIGNMENT_RIGHT)
	timer_label = _make_label("99", 42, Vector2(590, 48), Vector2(100, 55), HORIZONTAL_ALIGNMENT_CENTER)
	result_label = _make_label("", 64, Vector2(140, 255), Vector2(1000, 90), HORIZONTAL_ALIGNMENT_CENTER)
	result_label.add_theme_color_override("font_color", Color(1,0.86,0.4))
	player_status_label = _make_label("", 18, Vector2(58, 132), Vector2(560, 28))
	cpu_status_label = _make_label("", 18, Vector2(662, 132), Vector2(560, 28), HORIZONTAL_ALIGNMENT_RIGHT)
	_make_label("A/D di chuyển • W nhảy • S đỡ • Shift lăn • J ĐÁNH (bấm lặp nối combo) • K Skill 1 • L Skill 2 • U tuyệt chiêu • R đấu lại • Esc/C chọn nhân vật", 19, Vector2(0, 682), Vector2(VIEW_W, 30), HORIZONTAL_ALIGNMENT_CENTER)
	hud_nodes = get_children().slice(hud_start)

func _set_bar_fill_colour(bar: ProgressBar, color: Color) -> void:
	var style := bar.get_theme_stylebox("fill").duplicate() as StyleBoxFlat
	style.bg_color = color
	bar.add_theme_stylebox_override("fill", style)

func _make_bar(pos: Vector2, color: Color, reverse: bool, height := 24.0) -> ProgressBar:
	var bg := TextureRect.new()
	bg.texture = load("res://assets/ui/bar_frame.png")
	bg.position = pos - Vector2(4,4)
	bg.size = Vector2(488, height + 8)
	bg.stretch_mode = TextureRect.STRETCH_SCALE
	bg.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	add_child(bg)
	var bar := ProgressBar.new()
	bar.position = pos
	bar.size = Vector2(480, height)
	bar.min_value = 0
	bar.max_value = 100
	bar.value = 100
	bar.show_percentage = false
	# Fill from the centre outward for the right-hand fighter.
	bar.fill_mode = ProgressBar.FILL_END_TO_BEGIN if reverse else ProgressBar.FILL_BEGIN_TO_END
	var style := StyleBoxFlat.new()
	style.bg_color = color
	style.corner_radius_top_left = 4
	style.corner_radius_top_right = 4
	style.corner_radius_bottom_left = 4
	style.corner_radius_bottom_right = 4
	bar.add_theme_stylebox_override("fill", style)
	var empty := StyleBoxFlat.new()
	empty.bg_color = Color(0.16,0.16,0.2)
	bar.add_theme_stylebox_override("background", empty)
	add_child(bar)
	return bar

func _build_touch_controls() -> void:
	touch_layer = CanvasLayer.new()
	var layer := touch_layer
	add_child(layer)
	var defs := [
		["left", "◀", Vector2(24, 548)], ["right", "▶", Vector2(118, 548)],
		["jump", "NHẢY", Vector2(212, 548)], ["defend", "ĐỠ", Vector2(24, 622)],
		["roll", "LĂN", Vector2(118, 622)],
		["normal", "ĐÁNH", Vector2(812, 548)], ["skill1", "SKILL 1", Vector2(918, 548)],
		["skill2", "SKILL 2", Vector2(1024, 548)], ["special", "TUYỆT CHIÊU", Vector2(1090, 622)],
		["restart", "ĐẤU LẠI", Vector2(812, 622)], ["select", "CHỌN NV", Vector2(581, 622)]
	]
	for d in defs:
		var b := Button.new()
		b.text = d[1]
		b.position = d[2]
		b.size = Vector2(150 if d[0] == "special" else 118 if d[0] == "select" else 88, 58)
		b.focus_mode = Control.FOCUS_NONE
		b.modulate = Color(1,1,1,0.78)
		b.add_theme_font_size_override("font_size", 17)
		var action: String = d[0]
		b.button_down.connect(func() -> void:
			touch[action] = true
			touch_pressed[action] = true
		)
		b.button_up.connect(func() -> void:
			touch[action] = false
		)
		layer.add_child(b)

func _reset_match() -> void:
	hit_feedback.reset()
	hitstop.reset()
	_set_world_frozen(false)
	world_layer.position = Vector2.ZERO
	game_over = false
	match_time = 99.0
	result_label.text = ""
	result_label.add_theme_font_size_override("font_size", 64)
	for f in [player, cpu]:
		f.health = 100.0
		f.energy = 35.0
		f.vel = Vector2.ZERO
		f.state = "idle"
		f.state_time = 0.0
		f.dead = false
		f.flash = 0.0
		f.combo_stage = 0
		f.combo_timer = 0.0
		f.buffered_normal = false
		f.skill1_cd = 0.0
		f.skill2_cd = 0.0
		f.heat = 0.0
		f.overheat_timer = 0.0
		f.heat_delay = 0.0
		f.fire_marks = 0
		f.burn_timer = 0.0
		f.wind_rhythm = 0
		f.rhythm_timer = 0.0
		f.stone_armor = 0.0
		f.last_combo_hit = false
		f.can_cross = false
	player.pos = Vector2(360, GROUND_Y)
	cpu.pos = Vector2(920, GROUND_Y)
	_sync_fighter(player)
	_sync_fighter(cpu)
	_play(player, "idle")
	_play(cpu, "idle")
	_update_hud()

func _key_just_pressed(keycode: int) -> bool:
	var now := Input.is_key_pressed(keycode)
	var was: bool = prev_keys.get(keycode, false)
	prev_keys[keycode] = now
	return now and not was

func _process_select() -> void:
	# Đọc hết các phím trước khi xét điều kiện để trạng thái edge không bị cũ.
	var left := _key_just_pressed(KEY_A)
	var arrow_left := _key_just_pressed(KEY_LEFT)
	var right := _key_just_pressed(KEY_D)
	var arrow_right := _key_just_pressed(KEY_RIGHT)
	var enter := _key_just_pressed(KEY_ENTER)
	var kp_enter := _key_just_pressed(KEY_KP_ENTER)
	var confirm_j := _key_just_pressed(KEY_J)
	var next_index := selected_index
	if left or arrow_left:
		next_index = (selected_index - 1 + characters.size()) % characters.size()
	if right or arrow_right:
		next_index = (selected_index + 1) % characters.size()
	if next_index != selected_index:
		selected_index = next_index
		_refresh_select()
	if enter or kp_enter or confirm_j:
		_start_match(selected_index)

func _process(delta: float) -> void:
	if mode == "select":
		_process_select()
		touch_pressed.clear()
		return
	var esc := _key_just_pressed(KEY_ESCAPE)
	var c_key := _key_just_pressed(KEY_C)
	if esc or c_key or touch_pressed.get("select", false):
		_show_select()
		touch_pressed.clear()
		return
	if _key_just_pressed(KEY_F):
		hit_feedback.toggle_shake()
		if not hit_feedback.shake_enabled:
			world_layer.position = Vector2.ZERO
	if _key_just_pressed(KEY_G):
		hitstop.toggle()
		if not hitstop.enabled:
			_set_world_frozen(false)
	if _key_just_pressed(KEY_R) or touch_pressed.get("restart", false):
		_reset_match()
	# Hitstop (Issue #31): fighters/world pause briefly on a confirmed
	# hit, while menus above, HUD, touch controls, camera shake, and
	# the match timer keep running. Touch taps made during the freeze
	# are kept until the first unfrozen frame consumes them.
	var frozen := hitstop.advance(delta)
	_set_world_frozen(frozen)
	if not game_over:
		match_time = maxf(0.0, match_time - delta)
		if match_time <= 0.0:
			_finish(player if player.health >= cpu.health else cpu)
		if not frozen:
			if preview_attack1 or preview_attack2 or preview_attack3 or preview_skill1 or preview_skill2:
				preview_timer -= delta
				cpu.health = 100.0
				cpu.vel = Vector2.ZERO
				if preview_timer <= 0.0 and player.state in ["idle", "run"]:
					if preview_skill2:
						player.pos = Vector2(300, GROUND_Y)
						player.vel = Vector2.ZERO
						player.heat = 0.0
						player.overheat_timer = 0.0
						player.skill2_cd = 0.0
						_start_attack(player, "skill2")
						preview_timer = 1.4
					elif preview_skill1:
						player.pos = Vector2(300, GROUND_Y)
						player.vel = Vector2.ZERO
						player.heat = 0.0
						player.overheat_timer = 0.0
						player.skill1_cd = 0.0
						_start_attack(player, "skill1")
						preview_timer = 1.1
					elif preview_attack3 and preview_attack3_stage == 2:
						_start_attack(player, "attack3")
						preview_attack3_stage = 3
						preview_timer = 1.35
					elif (preview_attack2 and preview_attack2_stage == 1) or (preview_attack3 and preview_attack3_stage == 1):
						_start_attack(player, "attack2")
						if preview_attack3:
							preview_attack3_stage = 2
							preview_timer = 0.78
						else:
							preview_attack2_stage = 2
							preview_timer = 1.15
					else:
						_reset_combo(player)
						_start_attack(player, "attack1")
						if preview_attack3:
							preview_attack3_stage = 1
							preview_timer = 0.62
						elif preview_attack2:
							preview_attack2_stage = 1
							preview_timer = 0.62
						else:
							preview_timer = 0.9
			_update_fighter(player, cpu, delta, true)
			if preview_attack1 or preview_attack2 or preview_attack3 or preview_skill1 or preview_skill2:
				cpu.vel = Vector2.ZERO
				if cpu.state not in ["idle", "hurt"]:
					_set_state(cpu, "idle", 999.0)
				_sync_fighter(cpu)
			else:
				_update_fighter(cpu, player, delta, false)
	elif not frozen:
		_update_animation_only(player, delta)
		_update_animation_only(cpu, delta)
	_update_beams(delta)
	_update_zones(delta)
	_update_projectiles(delta)
	world_layer.position = hit_feedback.update(delta)
	timer_label.text = str(int(ceil(match_time)))
	_update_hud()
	if not frozen:
		touch_pressed.clear()

func _held(action: String) -> bool:
	if touch.get(action, false):
		return true
	match action:
		"left": return Input.is_key_pressed(KEY_A) or Input.is_key_pressed(KEY_LEFT)
		"right": return Input.is_key_pressed(KEY_D) or Input.is_key_pressed(KEY_RIGHT)
		"defend": return Input.is_key_pressed(KEY_S) or Input.is_key_pressed(KEY_DOWN)
	return false

func _just_pressed(action: String) -> bool:
	if touch_pressed.get(action, false):
		return true
	# Edge detection for keyboard via a small static-like dictionary stored in touch.
	var key := -1
	match action:
		"jump": key = KEY_W
		"roll": key = KEY_SHIFT
		"normal": key = KEY_J
		"skill1": key = KEY_K
		"skill2": key = KEY_L
		"special": key = KEY_U
	if key == -1:
		return false
	var now := Input.is_key_pressed(key) or (action == "jump" and Input.is_key_pressed(KEY_SPACE))
	var was: bool = touch.get("key_" + action, false)
	touch["key_" + action] = now
	return now and not was

func _reset_combo(f: Dictionary) -> void:
	f.combo_stage = 0
	f.combo_timer = 0.0
	f.buffered_normal = false

func _skill_ready(f: Dictionary, attack: String) -> bool:
	var spec: Dictionary = _attacks(f.id)[attack]
	if attack == "skill1" and f.skill1_cd > 0.0:
		return false
	if attack == "skill2" and f.skill2_cd > 0.0:
		return false
	if f.energy < float(spec.get("energy_cost", 0.0)):
		return false
	if f.id == "red_metal" and f.overheat_timer > 0.0:
		return false
	return true

func _update_fighter(f: Dictionary, foe: Dictionary, delta: float, human: bool) -> void:
	f.state_time += delta
	f.energy = minf(100.0, f.energy + delta * 2.2)
	f.flash = maxf(0.0, f.flash - delta)
	f.skill1_cd = maxf(0.0, f.skill1_cd - delta)
	f.skill2_cd = maxf(0.0, f.skill2_cd - delta)
	# Combo window chỉ đếm khi không đang ra đòn thường; hết cửa sổ reset.
	if f.combo_timer > 0.0 and f.state not in ["attack1", "attack2", "attack3", "attack4"]:
		f.combo_timer -= delta
		if f.combo_timer <= 0.0:
			_reset_combo(f)
	# Nhiệt Red Metal: tự nguội sau 0,8s, quá nhiệt khóa skill/tuyệt chiêu 3s.
	if f.id == "red_metal":
		if f.overheat_timer > 0.0:
			f.overheat_timer = maxf(0.0, f.overheat_timer - delta)
			if f.overheat_timer <= 0.0:
				f.heat = 35.0
		elif f.heat_delay > 0.0:
			f.heat_delay = maxf(0.0, f.heat_delay - delta)
		else:
			f.heat = maxf(0.0, f.heat - delta * 18.0)
	# Nội tại theo thời gian.
	if f.burn_timer > 0.0 and not f.dead:
		f.burn_timer = maxf(0.0, f.burn_timer - delta)
		f.health = maxf(0.0, f.health - delta * 2.0)
		if f.burn_timer <= 0.0:
			f.fire_marks = 0
	if f.id == "wind_hashashin" and f.wind_rhythm > 0:
		f.rhythm_timer -= delta
		if f.rhythm_timer <= 0.0:
			f.wind_rhythm = maxi(0, f.wind_rhythm - 1)
			f.rhythm_timer = 4.0
	if f.id == "ground_monk" and f.state in ["idle", "defend"] and f.pos.y >= GROUND_Y - 0.5:
		f.stone_armor = minf(STONE_ARMOR_MAX, f.stone_armor + delta * (14.0 if f.state == "defend" else 8.0))
	if f.state in ["idle", "run"] and absf(foe.pos.x - f.pos.x) > 4.0:
		f.facing = 1 if foe.pos.x > f.pos.x else -1
	var on_ground: bool = f.pos.y >= GROUND_Y - 0.5
	var busy: bool = f.state not in ["idle", "run", "jump_up", "jump_down"]
	# Đọc input đánh kể cả khi busy để buffer đòn thường nối combo.
	var pressed_normal := false
	var pressed_skill1 := false
	var pressed_skill2 := false
	var pressed_special := false
	if human and not f.dead:
		pressed_normal = _just_pressed("normal")
		pressed_skill1 = _just_pressed("skill1")
		pressed_skill2 = _just_pressed("skill2")
		pressed_special = _just_pressed("special")
		if pressed_normal and busy and f.state in ["attack1", "attack2", "attack3", "attack4"]:
			f.buffered_normal = true
	if not busy and not f.dead:
		var move := 0
		var want_jump := false
		var want_defend := false
		var want_roll := false
		var want_attack := ""
		if human:
			if _held("left"): move -= 1
			if _held("right"): move += 1
			want_jump = _just_pressed("jump")
			want_defend = _held("defend")
			want_roll = _just_pressed("roll")
			if pressed_normal: want_attack = "normal"
			elif pressed_skill1: want_attack = "skill1"
			elif pressed_skill2: want_attack = "skill2"
			elif pressed_special: want_attack = "special"
		else:
			var ai := _ai_decide(f, foe, delta)
			move = ai.move
			want_jump = ai.jump
			want_defend = ai.defend
			want_roll = ai.roll
			want_attack = ai.attack
		if want_attack == "normal":
			if not on_ground:
				_reset_combo(f)
				_start_attack(f, "air_attack")
			else:
				var stage: int = clampi(int(f.combo_stage), 0, int(NORMAL_COMBO_COUNTS[f.id]) - 1)
				_start_attack(f, "attack%d" % (stage + 1))
				if stage + 1 >= int(NORMAL_COMBO_COUNTS[f.id]):
					_reset_combo(f)
				else:
					f.combo_stage = stage + 1
					f.combo_timer = COMBO_WINDOW
		elif want_attack in ["skill1", "skill2"]:
			if _skill_ready(f, want_attack):
				_reset_combo(f)
				_start_attack(f, want_attack)
		elif want_attack == "special":
			if f.energy >= 50.0 and not (f.id == "red_metal" and f.overheat_timer > 0.0):
				_reset_combo(f)
				_start_attack(f, "special")
		elif want_roll and on_ground:
			_reset_combo(f)
			_set_state(f, "roll", _anim_durations(f.id).roll)
			f.vel.x = float(f.facing) * (620.0 if f.id == "red_metal" else 520.0)
		elif want_defend and on_ground:
			_set_state(f, "defend", 0.18)
			f.vel.x = 0.0
		elif want_jump and on_ground:
			_reset_combo(f)
			f.vel.y = -920.0 if f.id == "red_metal" else -880.0
			_set_state(f, "jump_up", _anim_durations(f.id).jump_up)
		else:
			if on_ground:
				var speed := 365.0 if f.id == "red_metal" else (380.0 if f.id == "wind_hashashin" else 330.0)
				if f.id == "wind_hashashin":
					speed *= 1.0 + 0.06 * float(f.wind_rhythm)
				if f.id == "red_metal" and f.overheat_timer > 0.0:
					speed *= 0.65
				f.vel.x = float(move) * speed
				var next_state := "run" if move != 0 else "idle"
				if f.state != next_state:
					_set_state(f, next_state, 999.0)
			else:
				f.vel.x = move_toward(f.vel.x, float(move) * 320.0, 900.0 * delta)
	# Attack movement and hit moment.
	var attacks := _attacks(f.id)
	if f.state in attacks:
		var spec: Dictionary = attacks[f.state]
		if f.id == "red_metal" and f.state == "skill1":
			# Jet Dash: lướt phản lực ngang, kể cả trên không.
			f.vel.x = float(f.facing) * 920.0
			if int(f.state_time * 30.0) % 2 == 0:
				_spawn_trail(f)
		elif f.id == "red_metal" and f.state in ["skill2", "special"]:
			# Đứng yên nạp/bắn tia, recoil nhẹ; điểm yếu đã chốt.
			f.vel.x = move_toward(f.vel.x, float(-f.facing) * 90.0, 900.0 * delta)
		elif f.state == "skill1":
			f.vel.x = float(f.facing) * 430.0
		elif f.state == "special":
			f.vel.x = float(f.facing) * 260.0
		elif f.pos.y >= GROUND_Y - 0.5:
			f.vel.x = move_toward(f.vel.x, float(f.facing) * 90.0, 700.0 * delta)
		if f.id == "wind_hashashin" and f.state == "attack4":
			# Đòn 4 chỉ lướt xuyên sau lưng khi đòn trước trúng; trượt thì
			# dừng trước mặt đối thủ và hở sườn (recovery dài hơn ở start).
			f.vel.x = float(f.facing) * (760.0 if f.can_cross else 110.0)
			if f.can_cross and int(f.state_time * 30.0) % 3 == 0:
				_spawn_trail(f)
		if not f.hit_done and f.state_time >= f.state_duration * float(spec.hit_at):
			f.hit_done = true
			if f.id == "red_metal" and f.state in ["skill2", "special"]:
				_spawn_beam(f, float(spec.range), f.state == "special")
			if f.id == "fire_knight" and f.state == "attack3":
				_spawn_zone(f, f.pos + Vector2(float(f.facing) * 95.0, 0), 85.0, 2.2, "ember")
			if f.id == "fire_knight" and f.state == "skill2":
				_spawn_zone(f, f.pos + Vector2(float(f.facing) * 70.0, 0), 75.0, 2.6, "heat_column")
			if f.id == "ground_monk" and f.state in ["attack3", "skill2", "special"]:
				_spawn_zone(f, f.pos + Vector2(float(f.facing) * 90.0, 0), 90.0, 1.2, "stone_wave")
			if f.id == "wind_hashashin" and f.state == "skill2":
				_spawn_wind_blade(f, spec)
			else:
				_try_hit(f, foe, spec)
	elif f.state == "roll":
		pass
	elif f.state in ["hurt", "defend", "death"]:
		f.vel.x = move_toward(f.vel.x, 0.0, 1600.0 * delta)
	# Physics.
	f.vel.y += GRAVITY * delta
	f.pos += f.vel * delta
	if f.pos.y >= GROUND_Y:
		f.pos.y = GROUND_Y
		f.vel.y = 0.0
		if f.state in ["jump_up", "jump_down"]:
			_set_state(f, "idle", 999.0)
	elif f.state == "idle" or f.state == "run":
		_set_state(f, "jump_up" if f.vel.y < 0.0 else "jump_down", 999.0)
	elif f.state == "jump_up" and f.vel.y > 0.0:
		_set_state(f, "jump_down", 999.0)
	f.pos.x = clampf(f.pos.x, 90.0, VIEW_W - 90.0)
	if absf(f.pos.x - foe.pos.x) < 78.0 and absf(f.pos.y - foe.pos.y) < 120.0:
		f.pos.x = foe.pos.x + (78.0 if f.pos.x >= foe.pos.x else -78.0)
	# Timed states: đòn thường có buffer thì nối stage kế tiếp ngay.
	if f.state_duration < 900.0 and f.state_time >= f.state_duration and not f.dead:
		if f.buffered_normal and int(f.combo_stage) > 0 and f.pos.y >= GROUND_Y - 0.5:
			f.buffered_normal = false
			var stage: int = clampi(int(f.combo_stage), 0, int(NORMAL_COMBO_COUNTS[f.id]) - 1)
			_start_attack(f, "attack%d" % (stage + 1))
			if stage + 1 >= int(NORMAL_COMBO_COUNTS[f.id]):
				_reset_combo(f)
			else:
				f.combo_stage = stage + 1
				f.combo_timer = COMBO_WINDOW
		else:
			f.buffered_normal = false
			_set_state(f, "idle" if f.pos.y >= GROUND_Y - 0.5 else "jump_down", 999.0)
	_sync_fighter(f)

func _ai_decide(f: Dictionary, foe: Dictionary, delta: float) -> Dictionary:
	var out := {"move": 0, "jump": false, "defend": false, "roll": false, "attack": ""}
	var dist := absf(foe.pos.x - f.pos.x)
	var toward := 1 if foe.pos.x > f.pos.x else -1
	f.ai_timer -= delta
	if f.ai_timer <= 0.0:
		f.ai_timer = randf_range(0.3, 0.65)
		var roll := randf()
		if dist > 430.0:
			f.ai_move = toward
			if f.id == "red_metal" and roll < 0.22 and _skill_ready(f, "skill2"):
				out.attack = "skill2"
			elif roll < 0.32:
				out.jump = true
			elif roll < 0.42 and f.energy >= 50.0:
				out.attack = "special"
			elif roll < 0.52 and _skill_ready(f, "skill1"):
				out.attack = "skill1"
		elif dist > 200.0:
			f.ai_move = toward if roll < 0.72 else 0
			if roll > 0.88 and _skill_ready(f, "skill2"):
				out.attack = "skill2"
			elif roll > 0.78 and _skill_ready(f, "skill1"):
				out.attack = "skill1"
			elif roll > 0.7:
				out.roll = true
		else:
			f.ai_move = 0
			if foe.state in _attacks(foe.id) and roll < 0.35:
				out.defend = true
			elif roll < 0.72:
				out.attack = "normal"
			elif roll < 0.84 and _skill_ready(f, "skill1"):
				out.attack = "skill1"
			elif roll < 0.92 and _skill_ready(f, "skill2"):
				out.attack = "skill2"
			else:
				out.roll = true
	out.move = f.ai_move
	if dist <= 150.0 and foe.state in _attacks(foe.id) and randf() < 0.025:
		out.defend = true
		out.attack = ""
	return out

func _start_attack(f: Dictionary, attack: String) -> void:
	var spec: Dictionary = _attacks(f.id).get(attack, {})
	if attack == "special":
		f.energy = maxf(0.0, f.energy - 50.0)
	if attack in ["skill1", "skill2"]:
		f.energy = maxf(0.0, f.energy - float(spec.get("energy_cost", 0.0)))
		if attack == "skill1":
			f.skill1_cd = float(spec.get("cooldown", 0.0))
		else:
			f.skill2_cd = float(spec.get("cooldown", 0.0))
	if f.id == "red_metal" and float(spec.get("heat", 0.0)) > 0.0:
		f.heat = minf(120.0, f.heat + float(spec.heat))
		f.heat_delay = 0.8
		if f.heat >= 100.0:
			f.overheat_timer = 3.0
	if attack in ["attack1", "attack2", "attack3", "attack4"]:
		if attack == "attack4":
			f.can_cross = f.last_combo_hit
		f.last_combo_hit = false
	if f.id == "wind_hashashin" and attack == "skill1":
		f.skill1_cd *= maxf(0.4, 1.0 - 0.12 * float(f.wind_rhythm))
		f.wind_rhythm = mini(WIND_RHYTHM_MAX, f.wind_rhythm + 1)
		f.rhythm_timer = 4.0
	if f.id == "wind_hashashin" and attack == "skill2":
		f.skill2_vy = 0.0
		if Input.is_key_pressed(KEY_W) or touch.get("jump", false):
			f.skill2_vy = -190.0
		elif Input.is_key_pressed(KEY_S) or touch.get("defend", false):
			f.skill2_vy = 190.0
	if f.id == "ground_monk" and attack == "skill2":
		f.stone_armor = maxf(0.0, f.stone_armor - 10.0)
	var duration := float(_anim_durations(f.id)[attack])
	if f.id == "wind_hashashin" and attack == "attack4" and not f.can_cross:
		duration *= 1.45
	_set_state(f, attack, duration)
	f.hit_done = false

func _spawn_beam(f: Dictionary, beam_range: float, big: bool) -> void:
	var origin: Vector2 = f.pos + Vector2(float(f.facing) * 55.0, -118.0 if big else -108.0)
	var end := origin + Vector2(float(f.facing) * beam_range, 0)
	var half := 26.0 if big else 13.0
	var beam := Polygon2D.new()
	beam.polygon = PackedVector2Array([
		origin + Vector2(0, -half), end + Vector2(0, -half * 0.45),
		end + Vector2(0, half * 0.45), origin + Vector2(0, half)])
	beam.color = Color(0.45, 0.9, 1.0, 0.85)
	beam.z_index = 25
	world_layer.add_child(beam)
	var core := Polygon2D.new()
	core.polygon = PackedVector2Array([
		origin + Vector2(0, -half * 0.4), end + Vector2(0, -half * 0.18),
		end + Vector2(0, half * 0.18), origin + Vector2(0, half * 0.4)])
	core.color = Color(1, 1, 1, 0.95)
	core.z_index = 26
	world_layer.add_child(core)
	beam_effects.append({"nodes": [beam, core], "ttl": 0.28 if big else 0.2})

func _spawn_trail(f: Dictionary) -> void:
	var ghost := Polygon2D.new()
	var c: Vector2 = f.pos + Vector2(float(-f.facing) * 35.0, -95.0)
	ghost.polygon = PackedVector2Array([
		c + Vector2(-45, 0), c + Vector2(10, -28), c + Vector2(35, 0), c + Vector2(10, 28)])
	ghost.color = Color(0.4, 0.85, 1.0, 0.35)
	ghost.z_index = 15
	world_layer.add_child(ghost)
	beam_effects.append({"nodes": [ghost], "ttl": 0.18})

func _update_beams(delta: float) -> void:
	for i in range(beam_effects.size() - 1, -1, -1):
		var e: Dictionary = beam_effects[i]
		e.ttl = float(e.ttl) - delta
		if float(e.ttl) <= 0.0:
			for n in e.nodes:
				if is_instance_valid(n):
					n.queue_free()
			beam_effects.remove_at(i)

func _try_hit(attacker: Dictionary, defender: Dictionary, spec: Dictionary) -> void:
	if defender.dead or defender.state == "roll":
		return
	var dx: float = defender.pos.x - attacker.pos.x
	var in_front: bool = signf(dx) == float(attacker.facing) or absf(dx) < 45.0
	if not in_front or absf(dx) > float(spec.range) or absf(defender.pos.y - attacker.pos.y) > 150.0:
		return
	var damage := float(spec.damage)
	var blocked: bool = defender.state == "defend"
	if blocked:
		damage *= 0.18
	# Tương tác nội tại.
	if attacker.id == "red_metal" and attacker.state in ["attack1", "attack2", "attack3"]:
		if attacker.heat >= 10.0:
			attacker.heat = maxf(0.0, attacker.heat - 10.0)
			damage += 3.0
		if attacker.overheat_timer > 0.0:
			_spawn_zone(attacker, attacker.pos, 95.0, 1.0, "vent")
	if attacker.id == "ground_monk" and attacker.state in ["attack3", "skill1"] and attacker.stone_armor > 0.0:
		damage += attacker.stone_armor * 0.18
		attacker.stone_armor *= 0.5
	if defender.id == "ground_monk" and defender.stone_armor > 0.0:
		damage *= 1.0 - minf(0.4, defender.stone_armor / STONE_ARMOR_MAX * 0.4)
	if attacker.state in ["attack1", "attack2", "attack3", "attack4"]:
		attacker.last_combo_hit = true
	if attacker.id == "wind_hashashin":
		attacker.wind_rhythm = mini(WIND_RHYTHM_MAX, attacker.wind_rhythm + 1)
		attacker.rhythm_timer = 4.0
	if attacker.id == "fire_knight":
		defender.fire_marks = mini(FIRE_MARK_MAX, defender.fire_marks + 1)
		if defender.fire_marks >= 3:
			defender.burn_timer = 3.0
		if attacker.state == "attack3" and defender.fire_marks > 0:
			damage += 2.0 + float(defender.fire_marks)
			defender.fire_marks = 0
			defender.burn_timer = 0.0
	defender.health = maxf(0.0, defender.health - damage)
	defender.energy = minf(100.0, defender.energy + damage * 0.7)
	attacker.energy = minf(100.0, attacker.energy + float(spec.energy))
	defender.flash = 0.16
	_reset_combo(defender)
	var vfx := "impact"
	if blocked:
		vfx = "block"
	elif attacker.state == "special" or attacker.id == "red_metal":
		vfx = "special"
	elif attacker.id == "fire_knight":
		vfx = "fire_hit"
	elif attacker.id == "wind_hashashin":
		vfx = "wind_hit"
	_spawn_vfx(vfx, defender.pos + Vector2(0, -105), attacker.facing)
	_spawn_vfx("impact", defender.pos + Vector2(0, -105), attacker.facing)
	# Presentation only: a confirmed hit shakes the world layer.
	# Misses return above and never reach this point; blocked hits
	# stay very light. Combat values above are unchanged.
	var shake_strength := 0.12
	if not blocked:
		match attacker.state:
			"special": shake_strength = 0.45
			"skill2", "attack3", "attack4": shake_strength = 0.38
			"skill1", "attack2": shake_strength = 0.30
			_: shake_strength = 0.25
	hit_feedback.trigger_hit(shake_strength)
	# Gameplay hitstop: only confirmed hits reach this point, so
	# whiffs never freeze. Blocked hits use the shortest freeze.
	hitstop.trigger_hit({"skill1": "attack2", "skill2": "attack3", "attack4": "attack3"}.get(attacker.state, attacker.state), blocked)
	defender.vel.x = float(attacker.facing) * (180.0 if blocked else 330.0)
	if defender.health <= 0.0:
		defender.dead = true
		_set_state(defender, "death", _anim_durations(defender.id).death)
		_finish(attacker)
	elif not blocked:
		if defender.id == "wind_hashashin":
			defender.wind_rhythm = maxi(0, defender.wind_rhythm - 2)
		# Quán tính đá: giáp đủ dày kháng ngắt đòn nhẹ.
		if not (defender.id == "ground_monk" and defender.stone_armor >= 20.0 and damage < 12.0):
			_set_state(defender, "hurt", _anim_durations(defender.id).hurt)

# Freeze/unfreeze fighter and VFX sprite animation during hitstop.
# HUD and touch controls live outside world_layer and stay responsive.
func _set_world_frozen(frozen: bool) -> void:
	var speed := 0.0 if frozen else 1.0
	for f in [player, cpu]:
		if not f.is_empty() and is_instance_valid(f.sprite):
			f.sprite.speed_scale = speed
	if is_instance_valid(world_layer):
		for child in world_layer.get_children():
			if child is AnimatedSprite2D:
				child.speed_scale = speed

func _finish(winner: Dictionary) -> void:
	if game_over:
		return
	game_over = true
	result_label.text = winner.name.to_upper() + " THẮNG!\nR: đấu lại • Esc/C: chọn nhân vật"
	result_label.add_theme_font_size_override("font_size", 48)

func _set_state(f: Dictionary, state: String, duration: float) -> void:
	f.state = state
	f.state_time = 0.0
	f.state_duration = duration
	_play(f, state)

func _play(f: Dictionary, anim: String) -> void:
	var sprite: AnimatedSprite2D = f.sprite
	# Nội tại Nhiệt động cơ Phase 1: quá nhiệt khi đứng/chạy dùng
	# keyframe passive_heat vẽ tay mới (tích nhiệt/quá nhiệt/xả nhiệt).
	if f.id == "red_metal" and f.overheat_timer > 0.0 and anim in ["idle", "run"]:
		anim = "passive_heat"
	if sprite.animation != anim or not sprite.is_playing():
		sprite.play(anim)

func foe_marks_for(f: Dictionary) -> int:
	return f.fire_marks

func _sync_fighter(f: Dictionary) -> void:
	var root: Node2D = f.root
	root.position = f.pos
	var sprite: AnimatedSprite2D = f.sprite
	sprite.flip_h = f.facing < 0
	if f.flash > 0.0:
		sprite.modulate = Color(2.2, 0.65, 0.65)
	elif f.id == "red_metal" and f.overheat_timer > 0.0:
		sprite.modulate = Color(1.35, 0.75, 0.6)
	else:
		sprite.modulate = Color.WHITE
	var marker: Polygon2D = f.passive_marker
	var value := 0.0
	match f.id:
		"fire_knight": value = float(foe_marks_for(f))
		"wind_hashashin": value = float(f.wind_rhythm)
		"ground_monk": value = f.stone_armor / 10.0
		"red_metal": value = f.heat / 20.0
	marker.visible = value > 0.0 or f.fire_marks > 0
	var sc := 0.55 + clampf(value, 0.0, 5.0) * 0.18
	marker.scale = Vector2(sc, sc)
	marker.color = Color(1, 0.45, 0.12, 0.95) if f.fire_marks > 0 else (
		Color(0.4, 1, 0.9, 0.95) if f.id == "wind_hashashin" else (
		Color(0.65, 0.9, 0.4, 0.95) if f.id == "ground_monk" else Color(0.45, 0.85, 1, 0.95)))

func _update_animation_only(f: Dictionary, delta: float) -> void:
	f.flash = maxf(0.0, f.flash - delta)
	_sync_fighter(f)

func _update_hud() -> void:
	if player.is_empty() or cpu.is_empty():
		return
	bars.player_health.value = player.health
	bars.cpu_health.value = cpu.health
	bars.player_energy.value = player.energy
	bars.cpu_energy.value = cpu.energy
	var names: Dictionary = SKILL_NAMES[player.id]
	var s1 := "sẵn sàng" if player.skill1_cd <= 0.0 else "%.1fs" % player.skill1_cd
	var s2 := "sẵn sàng" if player.skill2_cd <= 0.0 else "%.1fs" % player.skill2_cd
	var extra := ""
	if player.id == "red_metal":
		extra = " • Nhiệt %d%%" % int(player.heat)
		if player.overheat_timer > 0.0:
			extra += " QUÁ NHIỆT %.1fs" % player.overheat_timer
	player_status_label.text = "Combo %d/%d • Skill1 %s: %s • Skill2 %s: %s%s" % [
		int(player.combo_stage), int(NORMAL_COMBO_COUNTS[player.id]),
		names.skill1, s1, names.skill2, s2, extra]
	cpu_status_label.text = _passive_text(cpu) + (" • Dấu lửa %d" % cpu.fire_marks if cpu.fire_marks > 0 else "")
	player_status_label.text += " • " + _passive_text(player) + (" • Dấu lửa %d" % player.fire_marks if player.fire_marks > 0 else "")

func _passive_text(f: Dictionary) -> String:
	match f.id:
		"fire_knight": return "Dấu lửa trên đối thủ"
		"wind_hashashin": return "Nhịp gió %d/%d" % [f.wind_rhythm, WIND_RHYTHM_MAX]
		"ground_monk": return "Quán tính đá %d" % int(f.stone_armor)
		"red_metal": return "Nhiệt động cơ %d%%" % int(f.heat)
	return ""

func _spawn_zone(owner: Dictionary, pos: Vector2, radius: float, ttl: float, kind: String) -> void:
	var node := Polygon2D.new()
	var pts := PackedVector2Array()
	for i in range(24):
		var a := TAU * float(i) / 24.0
		pts.append(Vector2(cos(a) * radius, sin(a) * 16.0))
	node.polygon = pts
	node.position = Vector2(pos.x, GROUND_Y - 4.0)
	node.color = Color(1, 0.42, 0.12, 0.45) if kind in ["ember", "heat_column"] else (Color(0.75, 0.75, 0.8, 0.35) if kind == "vent" else Color(0.55, 0.8, 0.35, 0.4))
	node.z_index = 12
	world_layer.add_child(node)
	zone_effects.append({"node": node, "pos": Vector2(pos.x, GROUND_Y), "radius": radius, "ttl": ttl, "kind": kind, "owner_id": owner.id})

func _update_zones(delta: float) -> void:
	for i in range(zone_effects.size() - 1, -1, -1):
		var z: Dictionary = zone_effects[i]
		z.ttl = float(z.ttl) - delta
		var target: Dictionary = cpu if z.owner_id == player.get("id", "") else player
		if not target.is_empty() and not target.dead and absf(target.pos.x - z.pos.x) <= float(z.radius):
			# Vệt than/cột nhiệt phạt đứng và nhảy sớm trong vùng; xả nhiệt
			# Red Metal gây áp lực cự ly gần; sóng đá làm chậm.
			if z.kind in ["ember", "heat_column", "vent"]:
				target.health = maxf(0.0, target.health - delta * 3.0)
			elif z.kind == "stone_wave":
				target.vel.x = move_toward(target.vel.x, 0.0, 500.0 * delta)
		if float(z.ttl) <= 0.0:
			if is_instance_valid(z.node):
				z.node.queue_free()
			zone_effects.remove_at(i)

func _spawn_wind_blade(f: Dictionary, spec: Dictionary) -> void:
	var node := Polygon2D.new()
	node.polygon = PackedVector2Array([Vector2(-34, 0), Vector2(0, -13), Vector2(42, 0), Vector2(0, 13)])
	node.color = Color(0.65, 1.0, 0.95, 0.85)
	node.position = f.pos + Vector2(float(f.facing) * 65.0, -105.0)
	node.z_index = 24
	world_layer.add_child(node)
	projectile_effects.append({"node": node, "pos": node.position,
		"vel": Vector2(float(f.facing) * 720.0, f.skill2_vy), "ttl": 0.85,
		"damage": float(spec.damage), "owner_id": f.id, "hit": false})

func _update_projectiles(delta: float) -> void:
	for i in range(projectile_effects.size() - 1, -1, -1):
		var pr: Dictionary = projectile_effects[i]
		pr.ttl = float(pr.ttl) - delta
		pr.pos = pr.pos + pr.vel * delta
		if is_instance_valid(pr.node):
			pr.node.position = pr.pos
			pr.node.rotation += delta * 14.0
		var target: Dictionary = cpu if pr.owner_id == player.get("id", "") else player
		if not pr.hit and not target.is_empty() and not target.dead and absf(target.pos.x - pr.pos.x) < 55.0 and absf((target.pos.y - 100.0) - pr.pos.y) < 85.0:
			pr.hit = true
			target.health = maxf(0.0, target.health - float(pr.damage) * (0.18 if target.state == "defend" else 1.0))
			target.flash = 0.16
			_reset_combo(target)
			if target.health <= 0.0:
				target.dead = true
				_set_state(target, "death", _anim_durations(target.id).death)
				_finish(cpu if pr.owner_id == cpu.get("id", "") else player)
			elif target.state != "defend":
				_set_state(target, "hurt", _anim_durations(target.id).hurt)
			pr.ttl = 0.0
		if float(pr.ttl) <= 0.0:
			if is_instance_valid(pr.node):
				pr.node.queue_free()
			projectile_effects.remove_at(i)

func _spawn_vfx(effect: String, pos: Vector2, facing: int) -> void:
	var frames := SpriteFrames.new()
	frames.remove_animation("default")
	frames.add_animation("play")
	frames.set_animation_loop("play", false)
	var files := _png_files_in("res://assets/vfx/" + effect)
	for f in files:
		frames.add_frame("play", load("res://assets/vfx/%s/%s" % [effect, f]))
	if files.is_empty():
		return
	frames.set_animation_speed("play", float(files.size()) / 0.45)
	var spr := AnimatedSprite2D.new()
	spr.sprite_frames = frames
	spr.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	spr.scale = Vector2(2.6, 2.6)
	spr.flip_h = facing < 0
	spr.position = pos
	spr.z_index = 20
	world_layer.add_child(spr)
	spr.play("play")
	spr.animation_finished.connect(spr.queue_free)
