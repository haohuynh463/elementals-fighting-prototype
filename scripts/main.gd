extends Node2D

const VIEW_W := 1280.0
const GROUND_Y := 620.0
const GRAVITY := 2100.0
const HitFeedback := preload("res://scripts/presentation/hit_feedback.gd")
const HudTouch := preload("res://scripts/presentation/hud_touch.gd")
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
var hud_touch := HudTouch.new()
var overload_bars := {}
var overload_labels := {}
var rion_audio_players: Array = []
var rion_sfx_cache := {}
var qa_snapshot_timer := 0.0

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
		"name": "Rion", "id": "rion",
		"desc": "Lõi Đỏ — giáp máy đen, combo 4 đòn,\nlơ lửng và quản lý Quá Tải.",
		"accent": Color(1.0, 0.16, 0.12), "preview_offset": Vector2(0, -112),
		# Frame Rion 256x256, pivot (128,240) lệch tâm (0,112) nên offset
		# (0,-112) đặt pivot đúng vị trí chân; preview nhân 4.25 trong
		# _refresh_select nên preview_scale 0.2 cho tỉ lệ thật ~0.85.
		"preview_scale": 0.2, "sprite_offset": Vector2(0, -112), "sprite_scale": 0.85
	}
]

# Bảng thông số riêng cho từng nhân vật (Issue #3). Giá trị khởi đầu của
# các nhân vật giữ nguyên baseline dùng chung trước đây; các lát cân bằng
# sau chỉnh từng nhân vật độc lập.
const CHARACTER_STATS := {
	"fire_knight": {
		"anim_durations": {
			"idle": 1.0, "run": 0.65, "jump_up": 0.35, "jump_down": 0.35,
			"roll": 0.45, "attack1": 0.55, "attack2": 0.8, "attack3": 1.05,
			"special": 1.15, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4
		},
		"attacks": {
			"attack1": {"damage": 7.0, "range": 150.0, "energy": 12.0, "hit_at": 0.45},
			"attack2": {"damage": 11.0, "range": 175.0, "energy": 16.0, "hit_at": 0.5},
			"attack3": {"damage": 16.0, "range": 205.0, "energy": 20.0, "hit_at": 0.55},
			"air_attack": {"damage": 9.0, "range": 165.0, "energy": 12.0, "hit_at": 0.45},
			"special": {"damage": 24.0, "range": 280.0, "energy": 0.0, "hit_at": 0.6}
		}
	},
	"wind_hashashin": {
		"anim_durations": {
			"idle": 1.0, "run": 0.65, "jump_up": 0.35, "jump_down": 0.35,
			"roll": 0.45, "attack1": 0.55, "attack2": 0.8, "attack3": 1.05,
			"special": 1.15, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4
		},
		"attacks": {
			"attack1": {"damage": 7.0, "range": 150.0, "energy": 12.0, "hit_at": 0.45},
			"attack2": {"damage": 11.0, "range": 175.0, "energy": 16.0, "hit_at": 0.5},
			"attack3": {"damage": 16.0, "range": 205.0, "energy": 20.0, "hit_at": 0.55},
			"air_attack": {"damage": 9.0, "range": 165.0, "energy": 12.0, "hit_at": 0.45},
			"special": {"damage": 24.0, "range": 280.0, "energy": 0.0, "hit_at": 0.6}
		}
	},
	# Ground Monk (Issue #12) khởi đầu bằng đúng baseline chung như hai nhân
	# vật kia; chưa tinh chỉnh cân bằng riêng trong lát tích hợp này.
	"ground_monk": {
		"anim_durations": {
			"idle": 1.0, "run": 0.65, "jump_up": 0.35, "jump_down": 0.35,
			"roll": 0.45, "attack1": 0.55, "attack2": 0.8, "attack3": 1.05,
			"special": 1.15, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4
		},
		"attacks": {
			"attack1": {"damage": 7.0, "range": 150.0, "energy": 12.0, "hit_at": 0.45},
			"attack2": {"damage": 11.0, "range": 175.0, "energy": 16.0, "hit_at": 0.5},
			"attack3": {"damage": 16.0, "range": 205.0, "energy": 20.0, "hit_at": 0.55},
			"air_attack": {"damage": 9.0, "range": 165.0, "energy": 12.0, "hit_at": 0.45},
			"special": {"damage": 24.0, "range": 280.0, "energy": 0.0, "hit_at": 0.6}
		}
	},
	# Rion "Lõi Đỏ": duration theo 12 FPS (số frame/12, jab rút ngắn nhẹ).
	# attack1..4 = combo J; skill1_on/off = K hover; skill2 = L khiên;
	# skill3_* = U phá trần/beam. special/air_attack chỉ là alias dự phòng
	# cho đường generic (Rion không dùng), asset có thể không có thư mục này.
	"rion": {
		"anim_durations": {
			"idle": 0.67, "run": 0.67, "jump_up": 0.33, "jump_down": 0.33,
			"roll": 0.5, "defend": 0.33, "hurt": 0.42, "death": 1.0,
			"attack1": 0.42, "attack2": 0.42, "attack3": 0.58, "attack4": 0.75,
			"skill1_on": 0.5, "skill1_off": 0.5, "skill2": 0.5, "skill2_disappear": 0.5, "walk": 0.67,
			"skill3_transform": 0.83, "skill3_cross1": 0.67, "skill3_cross2": 0.67,
			"skill3_beam": 0.83, "overheat": 0.67, "hover_idle": 0.67,
			"hover_move": 0.67, "intro": 0.83, "victory": 0.83,
			"land": 0.42, "knockback": 0.58,
			"special": 0.92, "air_attack": 0.58
		},
		"attacks": {
			"attack1": {"damage": 5.0, "range": 155.0, "energy": 6.0, "hit_at": 0.45, "knock": 240.0},
			"attack2": {"damage": 5.5, "range": 155.0, "energy": 6.0, "hit_at": 0.45, "knock": 260.0},
			"attack3": {"damage": 8.0, "range": 165.0, "energy": 8.0, "hit_at": 0.5, "knock": 640.0},
			"attack4": {"damage": 7.0, "range": 700.0, "energy": 8.0, "hit_at": 0.55, "knock": 200.0, "stun": 0.25, "pierce": true},
			"skill2": {"damage": 6.0, "range": 190.0, "energy": 0.0, "hit_at": 0.35, "knock": 560.0},
			"skill3_cross1": {"damage": 9.0, "range": 175.0, "energy": 6.0, "hit_at": 0.45, "knock": 520.0},
			"skill3_cross2": {"damage": 9.5, "range": 175.0, "energy": 6.0, "hit_at": 0.45, "knock": 560.0},
			"skill3_beam": {"damage": 26.0, "range": 1100.0, "energy": 0.0, "hit_at": 0.5, "knock": 720.0, "pierce": true},
			"special": {"damage": 24.0, "range": 280.0, "energy": 0.0, "hit_at": 0.6},
			"air_attack": {"damage": 8.0, "range": 165.0, "energy": 6.0, "hit_at": 0.45}
		}
	}
}

func _anim_durations(char_id: String) -> Dictionary:
	return CHARACTER_STATS[char_id]["anim_durations"]

func _attacks(char_id: String) -> Dictionary:
	return CHARACTER_STATS[char_id]["attacks"]

func _ready() -> void:
	# World presentation layer (background, fighters, VFX). Hit shake
	# offsets only this layer, so HUD and touch buttons stay still.
	world_layer = Node2D.new()
	world_layer.name = "WorldLayer"
	add_child(world_layer)
	add_child(hud_touch)
	_build_background()
	_build_hud()
	_build_touch_controls()
	_build_select_screen()
	_show_select()
	# Log marker cho CI/emulator: scene chính đã sẵn sàng (Issue #14).
	print("[SYSTEM_READY]")
	print("[HITSTOP_SELFTEST] PASS" if hitstop.self_test() else "[HITSTOP_SELFTEST] FAIL")
	print("[CAMERA_SHAKE_SELFTEST] PASS" if hit_feedback.self_test() else "[CAMERA_SHAKE_SELFTEST] FAIL")
	print("[HUD_TOUCH_SELFTEST] PASS" if hud_touch.self_test() else "[HUD_TOUCH_SELFTEST] FAIL")
	print("[RION_SELFTEST] PASS" if _rion_self_test() else "[RION_SELFTEST] FAIL")
	# Pool AudioStreamPlayer cho SFX Rion (tạo runtime, thiếu file thì im lặng).
	for i in range(6):
		var player_node := AudioStreamPlayer.new()
		add_child(player_node)
		rion_audio_players.append(player_node)
	var args := OS.get_cmdline_user_args()
	# --screenshot: chụp màn hình chọn nhân vật.
	# --screenshot-fight: tự chọn Wind Hashashin rồi chụp trận đấu (kiểm chứng đổi vai).
	if "--screenshot-fight" in args:
		_start_match(1)
	if "--screenshot-fight-monk" in args:
		_start_match(2)
	if "--screenshot-fight-rion" in args or "--demo-fight-rion" in args:
		_start_match(3)
	if "--screenshot" in args or "--screenshot-fight" in args or "--screenshot-fight-monk" in args or "--screenshot-fight-rion" in args:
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
	var card_gap := 16.0
	var card_w := (VIEW_W - 120.0 - card_gap * float(characters.size() - 1)) / float(characters.size())
	for i in range(characters.size()):
		var idx := i
		var c: Dictionary = characters[i]
		var card_x := 60.0 + float(i) * (card_w + card_gap)
		var card := Button.new()
		card.position = Vector2(card_x, 160)
		card.size = Vector2(card_w, 400)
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
		var marker := _make_label("", 22, Vector2(card_x, 176), Vector2(card_w, 32), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
		select_markers.append(marker)
		# Preview idle dùng chính asset/animation trong trận, không vẽ asset mới.
		var preview := AnimatedSprite2D.new()
		preview.sprite_frames = _load_frames(c.id)
		preview.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
		preview.offset = c.preview_offset
		preview.position = Vector2(card_x + card_w * 0.5, 424)
		preview.flip_h = i == characters.size() - 1
		select_layer.add_child(preview)
		select_previews.append(preview)
		var name_label := _make_label(String(c.name).to_upper(), 28, Vector2(card_x, 434), Vector2(card_w, 44), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
		name_label.add_theme_color_override("font_color", c.accent)
		_make_label(c.desc, 17, Vector2(card_x + 6.0, 482), Vector2(card_w - 12.0, 60), HORIZONTAL_ALIGNMENT_CENTER, select_layer)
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
	print("[QA_EVENT] select_screen")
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
	# Với 3 nhân vật không còn "nhân vật còn lại" duy nhất: CPU luôn là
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
	touch["key_attack1"] = Input.is_key_pressed(KEY_J)
	touch["key_attack2"] = Input.is_key_pressed(KEY_K)
	touch["key_attack3"] = Input.is_key_pressed(KEY_L)
	touch["key_special"] = Input.is_key_pressed(KEY_U)
	prev_keys[KEY_R] = Input.is_key_pressed(KEY_R)
	prev_keys[KEY_ESCAPE] = Input.is_key_pressed(KEY_ESCAPE)
	prev_keys[KEY_C] = Input.is_key_pressed(KEY_C)
	prev_keys[KEY_F] = Input.is_key_pressed(KEY_F)
	prev_keys[KEY_G] = Input.is_key_pressed(KEY_G)
	_reset_match()
	print("[QA_EVENT] match_start player=%s cpu=%s" % [p.id, c.id])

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
		frames.add_animation(anim)
		frames.set_animation_loop(anim, anim in ["idle", "run", "defend", "hover_idle", "hover_move", "overheat", "victory"])
		# Không liệt kê thư mục bằng DirAccess: trong bản export (APK/PCK)
		# file .png nguồn không còn tồn tại, chỉ còn .png.import trỏ tới
		# .ctex đã import, nên lọc ".png" cho ra 0 frame và preview/sprite
		# trống trên Android dù chạy từ source vẫn hiện. Frame đặt tên
		# liên tục 00.png, 01.png, ... nên load theo số thứ tự qua
		# ResourceLoader (đi qua remap .import) cho tới frame đầu tiên thiếu.
		var count := 0
		while count < 128:
			var path := "res://assets/%s/%s/%02d.png" % [char_id, anim, count]
			if not ResourceLoader.exists(path):
				break
			frames.add_frame(anim, load(path))
			count += 1
		if count > 0:
			frames.set_animation_speed(anim, float(count) / float(durations[anim]))
	# Log cho CI/emulator đối chiếu preview đã load frame thật (Issue #14).
	print("[FRAMES_LOADED] %s idle=%d" % [char_id, frames.get_frame_count("idle")])
	return frames

func _make_fighter(display_name: String, char_id: String, pos: Vector2, facing: int, is_player: bool, sprite_offset: Vector2, sprite_scale := 4.0) -> Dictionary:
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
	return {
		"name": display_name, "id": char_id, "root": root, "sprite": sprite,
		"pos": pos, "vel": Vector2.ZERO, "facing": facing, "is_player": is_player,
		"health": 100.0, "energy": 35.0, "state": "idle", "state_time": 0.0,
		"state_duration": 0.0, "hit_done": false, "ai_timer": 0.6, "ai_move": 0,
		"flash": 0.0, "dead": false,
		# Field Rion có mặt ở mọi nhân vật để code dùng chung không lỗi key;
		# nhân vật cũ giữ giá trị mặc định và không bao giờ kích hoạt.
		"overload": 0.0, "hover": false, "shield_hp": 0.0, "shield_cd": 0.0, "shield_timer": 0.0,
		"shield_disappear_pending": false,
		"skill3": false, "combo_step": 0, "combo_timer": 0.0, "combo_buffer": false,
		"overheat_timer": 0.0, "stun_timer": 0.0, "attack_speed_bonus": 0.0,
		"overload_decay_timer": 0.0, "overload_vfx_timer": 0.0, "lunge_speed": 0.0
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
	_make_label("A/D di chuyển • W nhảy • S đỡ • Shift lăn • J ĐÁNH • K SKILL 1 • L SKILL 2 • U TUYỆT CHIÊU / CHIÊU 3 RION • F rung • G hitstop • R đấu lại • Esc/C chọn NV", 18, Vector2(0, 684), Vector2(VIEW_W, 28), HORIZONTAL_ALIGNMENT_CENTER)
	hud_touch.build_passive_readouts(self)
	# Thanh Quá Tải riêng cho phía có Rion (ẩn khi không có Rion).
	# max 160 để hiện phần phá trần của Chiêu 3, mốc 100 ở 62.5% thanh.
	for side in ["player", "cpu"]:
		var reverse: bool = side == "cpu"
		var bar := ProgressBar.new()
		bar.position = Vector2(745, 168) if reverse else Vector2(55, 168)
		bar.size = Vector2(300, 12)
		bar.min_value = 0
		bar.max_value = 160
		bar.value = 0
		bar.show_percentage = false
		bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
		bar.fill_mode = ProgressBar.FILL_END_TO_BEGIN if reverse else ProgressBar.FILL_BEGIN_TO_END
		var fill := StyleBoxFlat.new()
		fill.bg_color = Color(1.0, 0.2, 0.12)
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
		bar.visible = false
		add_child(bar)
		overload_bars[side] = bar
		var label := _make_label("", 17, Vector2(802, 186) if reverse else Vector2(58, 186), Vector2(420, 24), HORIZONTAL_ALIGNMENT_RIGHT if reverse else HORIZONTAL_ALIGNMENT_LEFT)
		label.visible = false
		overload_labels[side] = label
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
	add_child(touch_layer)
	# Button layout/state presentation lives in the presentation
	# module (Issue #141); main only receives press/release edges.
	hud_touch.build_touch_controls(touch_layer, func(action: String, pressed: bool) -> void:
		touch[action] = pressed
		if pressed:
			touch_pressed[action] = true
	)

func _reset_match() -> void:
	hud_touch.reset_combo_indicator()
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
		f.state_duration = 999.0
		f.hit_done = false
		f.dead = false
		f.flash = 0.0
		f.overload = 0.0
		f.hover = false
		f.shield_hp = 0.0
		f.shield_cd = 0.0
		f.shield_timer = 0.0
		f.shield_disappear_pending = false
		f.skill3 = false
		f.combo_step = 0
		f.combo_timer = 0.0
		f.combo_buffer = false
		f.overheat_timer = 0.0
		f.stun_timer = 0.0
		f.attack_speed_bonus = 0.0
		f.overload_decay_timer = 0.0
		f.overload_vfx_timer = 0.0
		f.lunge_speed = 0.0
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
		next_index = maxi(0, selected_index - 1)
	if right or arrow_right:
		next_index = mini(characters.size() - 1, selected_index + 1)
	if next_index != selected_index:
		selected_index = next_index
		_refresh_select()
	if enter or kp_enter or confirm_j:
		_start_match(selected_index)

func _notification(what: int) -> void:
	if what == NOTIFICATION_WM_WINDOW_FOCUS_OUT:
		for action in touch.keys():
			if not String(action).begins_with("key_"):
				touch[action] = false
		touch_pressed.clear()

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
			_update_fighter(player, cpu, delta, true)
			_update_fighter(cpu, player, delta, false)
	elif not frozen:
		_update_animation_only(player, delta)
		_update_animation_only(cpu, delta)
	qa_snapshot_timer -= delta
	if qa_snapshot_timer <= 0.0:
		qa_snapshot_timer = 2.0
		print("[QA_SNAPSHOT] fps=%d player=%s/%s hp=%d overload=%d hover=%s shield=%d skill3=%s cpu=%s/%s hp=%d overload=%d" % [
			Engine.get_frames_per_second(), player.id, player.state, int(round(player.health)),
			int(round(player.overload)), str(player.hover), int(round(player.shield_hp)), str(player.skill3),
			cpu.id, cpu.state, int(round(cpu.health)), int(round(cpu.overload))])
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
		"attack1": key = KEY_J
		"attack2": key = KEY_K
		"attack3": key = KEY_L
		"special": key = KEY_U
	if key == -1:
		return false
	var now := Input.is_key_pressed(key) or (action == "jump" and Input.is_key_pressed(KEY_SPACE))
	var was: bool = touch.get("key_" + action, false)
	touch["key_" + action] = now
	return now and not was

func _update_fighter(f: Dictionary, foe: Dictionary, delta: float, human: bool) -> void:
	f.state_time += delta
	f.energy = minf(100.0, f.energy + delta * 2.2)
	f.flash = maxf(0.0, f.flash - delta)
	if f.id == "rion" and not f.dead:
		_rion_tick(f, foe, delta)
		# Buffer J trong lúc đang ra đòn để nối combo tuần tự.
		if human and f.state in ["attack1", "attack2", "attack3", "attack4", "skill3_cross1", "skill3_cross2"] and _just_pressed("attack1"):
			f.combo_buffer = true
	# Face opponent when free to act.
	if f.state in ["idle", "run", "hover_idle", "hover_move"] and absf(foe.pos.x - f.pos.x) > 4.0:
		f.facing = 1 if foe.pos.x > f.pos.x else -1
	var on_ground: bool = f.pos.y >= GROUND_Y - 0.5 or f.hover
	var busy: bool = f.state not in ["idle", "run", "jump_up", "jump_down", "hover_idle", "hover_move"]
	var incapacitated: bool = f.stun_timer > 0.0 or f.overheat_timer > 0.0
	if not busy and not f.dead and not incapacitated:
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
			for a in ["attack1", "attack2", "attack3", "special"]:
				if _just_pressed(a):
					want_attack = a
		else:
			var ai := _ai_decide(f, foe, delta)
			move = ai.move
			want_jump = ai.jump
			want_defend = ai.defend
			want_roll = ai.roll
			want_attack = ai.attack
		if want_attack != "" and f.id == "rion":
			_rion_action(f, foe, want_attack)
		elif want_attack != "":
			if want_attack == "special" and f.energy < 50.0:
				if human:
					# HUD-5: chưa đủ nộ thì không kích hoạt, không trừ
					# nộ và không tự đổi thành đòn khác; chỉ phản hồi.
					hud_touch.note_unavailable("special")
					want_attack = ""
				else:
					want_attack = "attack2"
			if want_attack != "":
				_start_attack(f, "air_attack" if not on_ground and want_attack != "special" else want_attack)
		elif want_roll and on_ground:
			_set_state(f, "roll", _anim_durations(f.id).roll)
			f.vel.x = float(f.facing) * 520.0
		elif want_defend and on_ground:
			_set_state(f, "defend", 0.18)
			f.vel.x = 0.0
		elif want_jump and on_ground:
			f.hover = false
			f.vel.y = -880.0
			_set_state(f, "jump_up", _anim_durations(f.id).jump_up)
		else:
			if on_ground:
				var speed := 330.0
				if f.hover:
					speed = minf(450.0, 360.0 + minf(f.overload, 100.0) * 0.9)
				f.vel.x = float(move) * speed
				var next_state := "run" if move != 0 else "idle"
				if f.hover:
					next_state = "hover_move" if move != 0 else "hover_idle"
				if f.state != next_state:
					_set_state(f, next_state, 999.0)
			else:
				f.vel.x = move_toward(f.vel.x, float(move) * 300.0, 900.0 * delta)
	# Attack movement and hit moment.
	var attacks := _attacks(f.id)
	if f.state in attacks:
		var spec: Dictionary = attacks[f.state]
		if f.state == "special":
			f.vel.x = float(f.facing) * 260.0
		elif f.id == "rion" and f.lunge_speed > 0.0:
			# Lướt áp sát khi hover / cross phản lực Chiêu 3.
			f.vel.x = float(f.facing) * f.lunge_speed
			f.lunge_speed = move_toward(f.lunge_speed, 0.0, 1400.0 * delta)
		elif f.pos.y >= GROUND_Y - 0.5 or f.hover:
			f.vel.x = move_toward(f.vel.x, float(f.facing) * 90.0, 700.0 * delta)
		if not f.hit_done and f.state_time >= f.state_duration * float(spec.hit_at):
			f.hit_done = true
			_try_hit(f, foe, spec)
	elif f.state == "roll":
		pass
	elif f.state in ["hurt", "knockback", "defend", "death", "overheat", "skill1_on", "skill1_off", "skill3_transform"]:
		f.vel.x = move_toward(f.vel.x, 0.0, 1600.0 * delta)
	# Physics. Hover: giữ độ cao lơ lửng thay trọng lực (trừ khi chết).
	if f.hover and not f.dead:
		var hover_y := GROUND_Y - 46.0
		f.vel.y = clampf((hover_y - f.pos.y) * 9.0, -420.0, 420.0)
	else:
		f.vel.y += GRAVITY * delta
	f.pos += f.vel * delta
	if f.pos.y >= GROUND_Y:
		f.pos.y = GROUND_Y
		f.vel.y = 0.0
		if f.state in ["jump_up", "jump_down"]:
			_set_state(f, "idle", 999.0)
	elif (f.state == "idle" or f.state == "run") and not f.hover:
		_set_state(f, "jump_up" if f.vel.y < 0.0 else "jump_down", 999.0)
	elif f.state == "jump_up" and f.vel.y > 0.0:
		_set_state(f, "jump_down", 999.0)
	f.pos.x = clampf(f.pos.x, 90.0, VIEW_W - 90.0)
	# Keep fighters from occupying the same spot.
	if absf(f.pos.x - foe.pos.x) < 96.0 and absf(f.pos.y - foe.pos.y) < 120.0:
		f.pos.x = foe.pos.x + (96.0 if f.pos.x >= foe.pos.x else -96.0)
	# Timed states return to idle.
	if f.state_duration < 900.0 and f.state_time >= f.state_duration and not f.dead:
		if f.id == "rion" and f.state == "skill3_beam":
			# Bắn lõi xong: tắt Chiêu 3, Quá Tải >=100 thì Quá Nhiệt.
			f.skill3 = false
			f.combo_step = 0
			if f.overload >= 100.0:
				_rion_start_overheat(f)
			else:
				_set_state(f, _rion_free_state(f), 999.0)
		elif f.id == "rion" and f.combo_buffer and f.combo_timer > 0.0 and f.overheat_timer <= 0.0 and f.stun_timer <= 0.0:
			f.combo_buffer = false
			_rion_basic(f, foe)
		elif f.overheat_timer > 0.0:
			_set_state(f, "overheat", maxf(0.1, f.overheat_timer))
		else:
			_set_state(f, _rion_free_state(f) if f.hover else ("idle" if f.pos.y >= GROUND_Y - 0.5 else "jump_down"), 999.0)
	_sync_fighter(f)

func _ai_decide(f: Dictionary, foe: Dictionary, delta: float) -> Dictionary:
	var out := {"move": 0, "jump": false, "defend": false, "roll": false, "attack": ""}
	var dist := absf(foe.pos.x - f.pos.x)
	var toward := 1 if foe.pos.x > f.pos.x else -1
	f.ai_timer -= delta
	if f.ai_timer <= 0.0:
		f.ai_timer = randf_range(0.35, 0.8)
		var roll := randf()
		if f.id == "rion":
			# Map: attack1=J combo, attack2=K hover toggle, attack3=L khiên,
			# special=U Chiêu 3/beam. Toggle chỉ khi trạng thái đích khác
			# hiện tại + quyết định theo nhịp ai_timer nên không spam.
			if f.skill3 and f.overload > 118.0:
				out.attack = "special"
			elif dist > 430.0:
				f.ai_move = toward
				if not f.hover and f.overload < 68.0 and roll < 0.4:
					out.attack = "attack2"
				elif f.combo_step == 3 and roll < 0.65:
					out.attack = "attack1"
				elif not f.skill3 and f.overload >= 58.0 and roll < 0.8:
					out.attack = "special"
			elif dist > 190.0:
				f.ai_move = toward
				if f.shield_cd <= 0.0 and f.shield_hp <= 0.5 and roll < 0.22:
					out.attack = "attack3"
				elif not f.hover and f.overload < 75.0 and roll < 0.45:
					out.attack = "attack2"
				elif f.hover and roll < 0.75:
					out.attack = "attack1"
			else:
				f.ai_move = 0
				if f.hover and f.overload > 86.0 and not f.skill3:
					out.attack = "attack2"
				elif f.shield_cd <= 0.0 and foe.state in _attacks(foe.id) and roll < 0.35:
					out.attack = "attack3"
				elif not f.skill3 and f.overload >= 62.0 and roll < 0.45:
					out.attack = "special"
				elif roll < 0.9:
					out.attack = "attack1"
				else:
					f.ai_move = -toward
			out.move = f.ai_move
			return out
		if dist > 430.0:
			f.ai_move = toward
			if roll < 0.18:
				out.jump = true
			elif roll < 0.3 and f.energy >= 50.0:
				out.attack = "special"
		elif dist > 190.0:
			f.ai_move = toward if roll < 0.78 else 0
			if roll > 0.86:
				out.attack = "attack3"
			elif roll > 0.76:
				out.roll = true
		else:
			f.ai_move = 0
			if foe.state in _attacks(foe.id) and roll < 0.42:
				out.defend = true
			elif roll < 0.48:
				out.attack = "attack1"
			elif roll < 0.72:
				out.attack = "attack2"
			elif roll < 0.84:
				out.attack = "attack3"
			elif roll < 0.92:
				out.roll = true
			else:
				f.ai_move = -toward
	out.move = f.ai_move
	if dist <= 150.0 and foe.state in _attacks(foe.id) and randf() < 0.025:
		out.defend = true
		out.attack = ""
	return out

func _start_attack(f: Dictionary, attack: String) -> void:
	if attack == "special":
		f.energy = maxf(0.0, f.energy - 50.0)
	_set_state(f, attack, _anim_durations(f.id)[attack])
	f.hit_done = false

func _try_hit(attacker: Dictionary, defender: Dictionary, spec: Dictionary) -> void:
	if defender.dead or defender.state == "roll":
		return
	var dx: float = defender.pos.x - attacker.pos.x
	var in_front: bool = signf(dx) == float(attacker.facing) or absf(dx) < 45.0
	if not in_front or absf(dx) > float(spec.range) or absf(defender.pos.y - attacker.pos.y) > 150.0:
		return
	var damage := float(spec.damage)
	if attacker.id == "rion":
		if attacker.state == "skill3_beam":
			damage += maxf(0.0, attacker.overload - 100.0) * 0.35
		damage *= 1.0 + 0.004 * attacker.overload
	if defender.id == "rion":
		damage *= 1.0 + 0.003 * defender.overload
	var blocked: bool = defender.state == "defend"
	var shield_broke := false
	if blocked:
		damage *= 0.18
	elif defender.shield_hp > 0.0:
		# Giáp ảo khiên Chiêu 2 hấp thụ trước HP.
		var absorbed := minf(defender.shield_hp, damage)
		defender.shield_hp -= absorbed
		damage -= absorbed
		shield_broke = defender.shield_hp <= 0.0
		if shield_broke:
			defender.shield_hp = 0.0
		if defender.id == "rion":
			_spawn_rion_vfx("shield", defender.pos + Vector2(0, -105), defender.facing)
			_play_rion_sfx("shield_hit")
	if attacker.id == "rion":
		# Đòn trúng giảm hồi chiêu khiên 0.25s.
		attacker.shield_cd = maxf(0.0, attacker.shield_cd - 0.25)
	var stun := float(spec.get("stun", 0.0))
	if stun > 0.0 and not blocked:
		defender.stun_timer = maxf(defender.stun_timer, stun)
	defender.health = maxf(0.0, defender.health - damage)
	defender.energy = minf(100.0, defender.energy + damage * 0.7)
	attacker.energy = minf(100.0, attacker.energy + float(spec.energy))
	defender.flash = 0.16
	print("[QA_HIT] attacker=%s defender=%s state=%s damage=%.1f defender_health=%d shield_broke=%s" % [
		attacker.id, defender.id, attacker.state, damage,
		int(round(defender.health)), str(shield_broke)])
	if attacker.id == "rion":
		if attacker.state == "attack4":
			_spawn_rion_vfx("laser", attacker.pos + Vector2(float(attacker.facing) * 220.0, -115), attacker.facing)
		elif attacker.state == "skill3_beam":
			_spawn_rion_vfx("core_beam", attacker.pos + Vector2(float(attacker.facing) * 260.0, -115), attacker.facing)
		else:
			_spawn_rion_vfx("fist_trail", attacker.pos + Vector2(float(attacker.facing) * 80.0, -115), attacker.facing)
		if not _spawn_rion_vfx("impact", defender.pos + Vector2(0, -105), attacker.facing):
			_spawn_vfx("impact", defender.pos + Vector2(0, -105), attacker.facing)
		_play_rion_sfx("laser" if attacker.state == "attack4" else ("core_beam" if attacker.state == "skill3_beam" else ("punch_heavy" if attacker.state in ["attack3", "skill3_cross1", "skill3_cross2"] else "punch_light")))
	else:
		_spawn_vfx("block" if blocked else ("special" if attacker.state == "special" else ("fire_hit" if attacker.id == "fire_knight" else ("wind_hit" if attacker.id == "wind_hashashin" else "impact"))), defender.pos + Vector2(0, -105), attacker.facing)
		_spawn_vfx("impact", defender.pos + Vector2(0, -105), attacker.facing)
	# Presentation only: a confirmed hit shakes the world layer.
	# Misses return above and never reach this point; blocked hits
	# stay very light. Combat values above are unchanged.
	var shake_strength := 0.12
	if not blocked:
		match attacker.state:
			"special": shake_strength = 0.45
			"attack3": shake_strength = 0.38
			"attack2": shake_strength = 0.30
			_: shake_strength = 0.25
	hit_feedback.trigger_hit(shake_strength)
	# Gameplay hitstop: only confirmed hits reach this point, so
	# whiffs never freeze. Blocked hits use the shortest freeze.
	hitstop.trigger_hit(attacker.state, blocked)
	var knock := float(spec.get("knock", 330.0))
	defender.vel.x = float(attacker.facing) * (180.0 if blocked else knock)
	if defender.health <= 0.0:
		defender.dead = true
		defender.hover = false
		_set_state(defender, "death", _anim_durations(defender.id).death)
		if defender.id == "rion":
			_play_rion_sfx("death")
		_finish(attacker)
	elif not blocked and defender.overheat_timer <= 0.0:
		if defender.id == "rion" and shield_broke and damage <= 0.0:
			# Khiên hấp thụ hết đòn rồi vỡ: chơi skill2_disappear v2.5.
			_set_state(defender, "skill2_disappear", _anim_durations(defender.id).skill2_disappear)
		elif defender.id == "rion" and knock >= 600.0:
			_set_state(defender, "knockback", _anim_durations(defender.id).knockback)
		else:
			_set_state(defender, "hurt", _anim_durations(defender.id).hurt)
		if defender.id == "rion":
			_play_rion_sfx("hurt")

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
	print("[QA_EVENT] match_finish winner=%s" % winner.id)
	result_label.text = winner.name.to_upper() + " THẮNG!\nR: đấu lại • Esc/C: chọn nhân vật"
	result_label.add_theme_font_size_override("font_size", 48)

func _qa_log(f: Dictionary, event: String) -> void:
	# QA emulator evidence: real state transitions in logcat, no gameplay effect.
	print("[QA_EVENT] %s side=%s id=%s state=%s pos_x=%d pos_y=%d health=%d overload=%d hover=%s shield=%d skill3=%s" % [
		event, "player" if f.is_player else "cpu", f.id, f.state,
		int(round(f.pos.x)), int(round(f.pos.y)), int(round(f.health)),
		int(round(f.overload)), str(f.hover), int(round(f.shield_hp)), str(f.skill3)])

func _set_state(f: Dictionary, state: String, duration: float) -> void:
	var changed: bool = f.state != state
	f.state = state
	if changed:
		_qa_log(f, "state")
	f.state_time = 0.0
	f.state_duration = duration
	_play(f, state)

func _play(f: Dictionary, anim: String) -> void:
	var sprite: AnimatedSprite2D = f.sprite
	# Anim alias/thiếu asset (0 frame) thì rơi về idle thay vì lỗi/trống.
	if sprite.sprite_frames == null or not sprite.sprite_frames.has_animation(anim) or sprite.sprite_frames.get_frame_count(anim) == 0:
		anim = "idle"
	if sprite.animation != anim or not sprite.is_playing():
		sprite.play(anim)

func _sync_fighter(f: Dictionary) -> void:
	var root: Node2D = f.root
	root.position = f.pos
	var sprite: AnimatedSprite2D = f.sprite
	sprite.flip_h = f.facing < 0
	sprite.modulate = Color(2.2, 0.65, 0.65) if f.flash > 0.0 else Color.WHITE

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
	for side in ["player", "cpu"]:
		var f: Dictionary = player if side == "player" else cpu
		var is_rion: bool = f.id == "rion"
		var bar: ProgressBar = overload_bars[side]
		var label: Label = overload_labels[side]
		bar.visible = is_rion
		label.visible = is_rion
		if is_rion:
			bar.value = f.overload
			bar.modulate = Color(2.0, 0.7, 0.5) if f.overheat_timer > 0.0 else (Color(1.8, 1.1, 0.7) if f.skill3 else Color.WHITE)
			var status := "QUÁ TẢI %d%%" % int(round(f.overload))
			if f.overheat_timer > 0.0:
				status += " • QUÁ NHIỆT %.1fs" % f.overheat_timer
			elif f.skill3:
				status += " • CHIÊU 3"
			if f.hover:
				status += " • LƠ LỬNG"
			if f.shield_hp > 0.5:
				status += " • KHIÊN %d" % int(round(f.shield_hp))
			elif f.shield_cd > 0.0:
				status += " • khiên %.1fs" % f.shield_cd
			label.text = status
			label.add_theme_color_override("font_color", Color(1, 0.45, 0.35))
	hud_touch.refresh(player, cpu, bars)

func _spawn_vfx(effect: String, pos: Vector2, facing: int) -> bool:
	var frames := SpriteFrames.new()
	frames.remove_animation("default")
	frames.add_animation("play")
	frames.set_animation_loop("play", false)
	var files := _png_files_in("res://assets/vfx/" + effect)
	for f in files:
		frames.add_frame("play", load("res://assets/vfx/%s/%s" % [effect, f]))
	if files.is_empty():
		return false
	frames.set_animation_speed("play", float(files.size()) / 0.45)
	var spr := AnimatedSprite2D.new()
	spr.sprite_frames = frames
	spr.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	# Old VFX frames are ~80px; Rion VFX frames are 256px (beam/laser
	# 512x256), so the legacy 2.6 scale made Rion shield/beam cover the
	# whole screen (QA emulator screenshot evidence 30/12/2026).
	var vfx_scale := 2.6
	if effect.begins_with("rion_"):
		vfx_scale = 0.85
		match effect:
			"rion_core_beam": vfx_scale = 0.9
			"rion_laser_beam": vfx_scale = 1.3
			"rion_shield_hex": vfx_scale = 0.62
			"rion_transform_burst": vfx_scale = 0.72
			"rion_overload_tier1", "rion_overload_tier2", "rion_overload_tier3", "rion_overload_tier4": vfx_scale = 0.55
			"rion_overheat_smoke_sparks": vfx_scale = 0.5
			"rion_thruster_flame": vfx_scale = 0.55
	spr.scale = Vector2(vfx_scale, vfx_scale)
	# Overload/transform là VFX quanh thân: hạ alpha để không che identity.
	if effect.begins_with("rion_overload_tier"):
		spr.modulate = Color(1, 1, 1, 0.55)
	elif effect == "rion_overheat_smoke_sparks":
		spr.modulate = Color(1, 1, 1, 0.6)
	elif effect in ["rion_transform_burst", "rion_shield_hex"]:
		spr.modulate = Color(1, 1, 1, 0.8)
	spr.flip_h = facing < 0
	spr.position = pos
	spr.z_index = 20
	world_layer.add_child(spr)
	spr.play("play")
	spr.animation_finished.connect(spr.queue_free)
	return true

# ---------------------------------------------------------------------------
# Rion "Lõi Đỏ": combo 4, hover, khiên giáp ảo, Chiêu 3 phá trần, Quá Nhiệt.
# Mọi số là draft cân bằng vòng đầu, cơ chế theo rion-skills.md đã chốt.
# ---------------------------------------------------------------------------

func _rion_combo_anim(step: int, skill3: bool) -> String:
	if skill3:
		return "skill3_cross1" if step % 2 == 0 else "skill3_cross2"
	return String(["attack1", "attack2", "attack3", "attack4"][clampi(step, 0, 3)])

func _rion_overload_cap(skill3: bool) -> float:
	return 160.0 if skill3 else 100.0

const RION_SHIELD_DURATION := 8.0 # draft/tunable, Hào chốt khiên tự tan 15:44 30/12/2026

func _rion_beam_ready(skill3: bool, overload: float) -> bool:
	return skill3 and overload > 100.0

func _rion_free_state(f: Dictionary) -> String:
	return "hover_idle" if f.hover else "idle"

func _rion_self_test() -> bool:
	var seq: Array = []
	for step in range(4):
		seq.append(_rion_combo_anim(step, false))
	if seq != ["attack1", "attack2", "attack3", "attack4"]:
		return false
	if _rion_combo_anim(0, true) != "skill3_cross1" or _rion_combo_anim(1, true) != "skill3_cross2" or _rion_combo_anim(2, true) != "skill3_cross1":
		return false
	if _rion_overload_cap(false) != 100.0 or _rion_overload_cap(true) <= 100.0:
		return false
	if _rion_beam_ready(false, 150.0) or _rion_beam_ready(true, 100.0) or not _rion_beam_ready(true, 100.1):
		return false
	if not _anim_durations("rion").has("skill2_disappear"):
		return false
	if RION_SHIELD_DURATION != 8.0:
		return false
	return true

func _rion_action(f: Dictionary, foe: Dictionary, action: String) -> void:
	match action:
		"attack1":
			_rion_basic(f, foe)
		"attack2":
			# K: bật/tắt hover (Chiêu 1).
			f.hover = not f.hover
			if f.hover:
				f.vel.y = -280.0
				_set_state(f, "skill1_on", _anim_durations(f.id).skill1_on)
				_spawn_rion_vfx("thruster", f.pos + Vector2(0, -30), f.facing)
				_play_rion_sfx("thruster_loop")
			else:
				_set_state(f, "skill1_off", _anim_durations(f.id).skill1_off)
		"attack3":
			# L: khiên giáp ảo + xung đẩy (Chiêu 2).
			if f.shield_cd > 0.0:
				if f.is_player:
					hud_touch.note_unavailable("attack3")
				return
			f.shield_cd = 6.0
			var gain: float = 18.0 * (1.0 + 0.005 * f.overload)
			f.shield_hp = minf(45.0, f.shield_hp + gain)
			# Cast lại cộng dồn giáp ảo và làm mới thời lượng cố định.
			f.shield_timer = RION_SHIELD_DURATION
			f.shield_disappear_pending = false
			f.hit_done = false
			_set_state(f, "skill2", _anim_durations(f.id).skill2)
			_spawn_rion_vfx("shield", f.pos + Vector2(0, -105), f.facing)
			_play_rion_sfx("shield_cast")
		"special":
			# U: Chiêu 3 phá trần / tái kích hoạt bắn lõi / tắt khi <=100.
			if not f.skill3:
				f.skill3 = true
				f.combo_step = 0
				f.combo_buffer = false
				_set_state(f, "skill3_transform", _anim_durations(f.id).skill3_transform)
				_spawn_rion_vfx("transform", f.pos + Vector2(0, -110), f.facing)
				_play_rion_sfx("transform")
			elif _rion_beam_ready(f.skill3, f.overload):
				f.hit_done = false
				f.combo_buffer = false
				_set_state(f, "skill3_beam", _anim_durations(f.id).skill3_beam)
				_spawn_rion_vfx("core_beam", f.pos + Vector2(float(f.facing) * 260.0, -115), f.facing)
				_play_rion_sfx("core_beam")
			else:
				f.skill3 = false
				f.combo_step = 0
				_set_state(f, "skill1_off", _anim_durations(f.id).skill1_off)

func _rion_basic(f: Dictionary, foe: Dictionary) -> void:
	var anim := _rion_combo_anim(f.combo_step, f.skill3)
	var cycle := 2 if f.skill3 else 4
	f.combo_step = (f.combo_step + 1) % cycle
	# Tốc độ đánh tăng khi còn khiên (attack_speed_bonus) rút ngắn duration.
	var duration: float = float(_anim_durations(f.id)[anim]) / (1.0 + f.attack_speed_bonus)
	f.combo_timer = duration + 0.9
	f.hit_done = false
	# Lướt áp sát: hover + đòn cận chiến, hoặc cross phản lực Chiêu 3.
	f.lunge_speed = 0.0
	if anim != "attack4":
		var dist := absf(foe.pos.x - f.pos.x)
		var in_front: bool = signf(foe.pos.x - f.pos.x) == float(f.facing) or dist < 45.0
		if in_front and (f.skill3 or (f.hover and dist > 110.0 and dist < 520.0)):
			var reach := 110.0 + minf(f.overload, 120.0) * 2.2
			f.lunge_speed = clampf((minf(dist, reach) - 98.0) / maxf(duration, 0.1), 0.0, 720.0)
			if f.lunge_speed > 60.0:
				_spawn_rion_vfx("thruster", f.pos + Vector2(-float(f.facing) * 40.0, -60), f.facing)
	_set_state(f, anim, duration)

func _rion_start_overheat(f: Dictionary) -> void:
	f.overheat_timer = 5.0
	f.hover = false
	f.skill3 = false
	f.combo_step = 0
	f.combo_buffer = false
	_set_state(f, "overheat", 5.0)
	_spawn_rion_vfx("overload", f.pos + Vector2(0, -110), f.facing)
	_play_rion_sfx("overheat_alarm")

func _rion_tick(f: Dictionary, foe: Dictionary, delta: float) -> void:
	f.shield_cd = maxf(0.0, f.shield_cd - delta)
	f.stun_timer = maxf(0.0, f.stun_timer - delta)
	if f.combo_timer > 0.0:
		f.combo_timer -= delta
		if f.combo_timer <= 0.0 and f.state not in ["attack1", "attack2", "attack3", "attack4", "skill3_cross1", "skill3_cross2"]:
			f.combo_step = 0
			f.combo_buffer = false
	# Quá Nhiệt đếm ngược, giữ anim overheat.
	if f.overheat_timer > 0.0:
		f.overheat_timer = maxf(0.0, f.overheat_timer - delta)
		if f.overheat_timer > 0.0 and f.state in ["idle", "run", "hover_idle", "hover_move"]:
			_set_state(f, "overheat", f.overheat_timer)
	# Quá Tải tăng khi hover/Chiêu 3, giảm khi ngừng nhận thêm.
	var gaining: bool = f.hover or f.skill3
	if gaining:
		f.overload_decay_timer = 0.0
		var rate := (7.0 if f.hover else 0.0) + (9.0 if f.skill3 else 0.0)
		f.overload = minf(_rion_overload_cap(f.skill3), f.overload + rate * delta)
	elif f.overheat_timer > 0.0:
		f.overload = maxf(0.0, f.overload - 20.0 * delta)
	else:
		f.overload_decay_timer += delta
		if f.overload_decay_timer > 1.5:
			f.overload = maxf(0.0, f.overload - 8.0 * delta)
	# Thường đạt 100% -> Quá Nhiệt 5s không hành động.
	if not f.skill3 and f.overload >= 100.0 and f.overheat_timer <= 0.0 and not f.dead:
		_rion_start_overheat(f)
		return
	# Chiêu 3 từ 100%: rút HP xuyên giáp ảo, có thể tự chết.
	if f.skill3 and f.overload >= 100.0 and not f.dead:
		f.health -= (2.5 + (f.overload - 100.0) * 0.08) * delta
		f.flash = maxf(f.flash, 0.05)
		if f.health <= 0.0:
			f.health = 0.0
			f.dead = true
			f.hover = false
			_set_state(f, "death", _anim_durations(f.id).death)
			_play_rion_sfx("death")
			_finish(foe)
			return
	# Khiên tự tan sau thời lượng cố định kể cả HP đầy + Quá Tải 0%
	# (Hào chốt 15:44 30/12/2026; 8s là draft/tunable).
	if f.shield_hp > 0.0 and not f.dead:
		f.shield_timer = maxf(0.0, f.shield_timer - delta)
		if f.shield_timer <= 0.0:
			f.shield_hp = 0.0
			f.attack_speed_bonus = 0.0
			f.shield_disappear_pending = true
	if f.shield_disappear_pending and not f.dead and f.overheat_timer <= 0.0 and f.state in ["idle", "run", "walk", "hover_idle", "hover_move", "defend"]:
		f.shield_disappear_pending = false
		_set_state(f, "skill2_disappear", _anim_durations(f.id).skill2_disappear)
	# Giáp ảo chuyển hóa thành hồi phục theo % Quá Tải; trong Chiêu 3
	# phần hồi phục quay thành giáp ảo (HP không tăng).
	if f.shield_hp > 0.0 and not f.dead:
		var amount := minf(f.shield_hp, (2.0 + f.overload * 0.06) * delta)
		f.shield_hp -= amount
		if f.shield_hp <= 0.01:
			# Giáp ảo chuyển hóa hết: khiên biến mất bằng anim v2.5 thật,
			# chỉ khi đang rảnh để không cắt đòn/chiêu đang chạy.
			f.shield_hp = 0.0
			f.shield_timer = 0.0
			f.attack_speed_bonus = 0.0
			if not f.skill3 and f.state in ["idle", "run", "walk", "hover_idle", "hover_move", "defend"]:
				_set_state(f, "skill2_disappear", _anim_durations(f.id).skill2_disappear)
		var heal: float = amount * (0.4 + f.overload * 0.006)
		if f.skill3:
			f.shield_hp = minf(45.0, f.shield_hp + heal)
		else:
			f.health = minf(100.0, f.health + heal)
	# Còn khiên thì tăng tốc đánh theo Quá Tải.
	f.attack_speed_bonus = minf(0.6, f.overload * 0.004) if f.shield_hp > 0.5 else 0.0
	# VFX mức Quá Tải quanh người (thưa, guard thiếu asset).
	f.overload_vfx_timer -= delta
	if f.overload >= 25.0 and f.overload_vfx_timer <= 0.0:
		f.overload_vfx_timer = 0.55
		var tier := 1
		if f.overload >= 75.0:
			tier = 4
		elif f.overload >= 50.0:
			tier = 3
		elif f.overload >= 25.0:
			tier = 2
		if not _spawn_rion_vfx("overload_tier%d" % tier, f.pos + Vector2(0, -110), f.facing):
			_spawn_rion_vfx("overload", f.pos + Vector2(0, -110), f.facing)

func _spawn_rion_vfx(effect: String, pos: Vector2, facing: int) -> bool:
	# Asset đặt tên rion_<tên pack> trong assets/vfx/; thiếu thì bỏ qua.
	var aliases := {"laser": "laser_beam", "shield": "shield_hex",
		"thruster": "thruster_flame", "transform": "transform_burst",
		"overload": "overheat_smoke_sparks"}
	var mapped := String(aliases.get(effect, effect))
	if _spawn_vfx("rion_" + mapped, pos, facing):
		return true
	return mapped != effect and _spawn_vfx("rion_" + effect, pos, facing)

func _play_rion_sfx(sfx_name: String) -> void:
	var path := "res://assets/audio/rion/%s.wav" % sfx_name
	if not rion_sfx_cache.has(sfx_name):
		if not ResourceLoader.exists(path):
			rion_sfx_cache[sfx_name] = null
			return
		rion_sfx_cache[sfx_name] = load(path)
	var stream: AudioStream = rion_sfx_cache[sfx_name]
	if stream == null:
		return
	for node in rion_audio_players:
		var player_node: AudioStreamPlayer = node
		if not player_node.playing:
			player_node.stream = stream
			player_node.play()
			print("[QA_SFX] %s" % sfx_name)
			return
