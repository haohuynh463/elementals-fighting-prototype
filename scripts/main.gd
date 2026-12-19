extends Node2D

const VIEW_W := 1280.0
const GROUND_Y := 620.0
const GRAVITY := 2100.0

var touch := {}
var touch_pressed := {}
var player: Dictionary
var cpu: Dictionary
var game_over := false
var result_label: Label
var timer_label: Label
var match_time := 99.0
var bars := {}

const ANIM_DURATIONS := {
	"idle": 1.0, "run": 0.65, "jump_up": 0.35, "jump_down": 0.35,
	"roll": 0.45, "attack1": 0.55, "attack2": 0.8, "attack3": 1.05,
	"special": 1.15, "air_attack": 0.55, "defend": 0.6, "hurt": 0.35, "death": 1.4
}
const ATTACKS := {
	"attack1": {"damage": 7.0, "range": 150.0, "energy": 12.0, "hit_at": 0.45},
	"attack2": {"damage": 11.0, "range": 175.0, "energy": 16.0, "hit_at": 0.5},
	"attack3": {"damage": 16.0, "range": 205.0, "energy": 20.0, "hit_at": 0.55},
	"air_attack": {"damage": 9.0, "range": 165.0, "energy": 12.0, "hit_at": 0.45},
	"special": {"damage": 24.0, "range": 280.0, "energy": 0.0, "hit_at": 0.6}
}

func _ready() -> void:
	_build_background()
	player = _make_fighter("Fire Knight", "fire_knight", Vector2(360, GROUND_Y), 1, true)
	cpu = _make_fighter("Wind Hashashin", "wind_hashashin", Vector2(920, GROUND_Y), -1, false)
	_build_hud()
	_build_touch_controls()
	_reset_match()
	if "--screenshot" in OS.get_cmdline_user_args():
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
	add_child(sky)
	var tree_tex: Texture2D = load("res://assets/background/pine_tree.png")
	for i in range(9):
		var tree := Sprite2D.new()
		tree.texture = tree_tex
		tree.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
		var sc := 1.25 + float(i % 3) * 0.28
		tree.scale = Vector2(sc, sc)
		tree.position = Vector2(45.0 + float(i) * 150.0, GROUND_Y - 200.0 * sc + 6.0)
		tree.modulate = Color(0.32, 0.48, 0.42, 0.92) if i % 2 == 0 else Color(0.2, 0.36, 0.32, 0.95)
		add_child(tree)
	_add_poly([Vector2(0,GROUND_Y), Vector2(VIEW_W,GROUND_Y), Vector2(VIEW_W,720), Vector2(0,720)], Color(0.13,0.16,0.12))
	_add_poly([Vector2(0,GROUND_Y), Vector2(VIEW_W,GROUND_Y), Vector2(VIEW_W,GROUND_Y+10), Vector2(0,GROUND_Y+10)], Color(0.35,0.5,0.28))
	for x in range(80, 1280, 160):
		_add_poly([Vector2(x,GROUND_Y+42), Vector2(x+90,GROUND_Y+42), Vector2(x+70,GROUND_Y+58), Vector2(x+20,GROUND_Y+58)], Color(0.2,0.24,0.17))
	var title := _make_label("ELEMENTALS", 30, Vector2(0, 18), Vector2(VIEW_W, 42), HORIZONTAL_ALIGNMENT_CENTER)
	title.add_theme_color_override("font_color", Color(1,0.85,0.55))

func _add_poly(points: Array, color: Color) -> void:
	var p := Polygon2D.new()
	p.polygon = PackedVector2Array(points)
	p.color = color
	add_child(p)

func _make_label(text: String, size: int, pos: Vector2, label_size: Vector2, align := HORIZONTAL_ALIGNMENT_LEFT) -> Label:
	var l := Label.new()
	l.text = text
	l.position = pos
	l.size = label_size
	l.horizontal_alignment = align
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_shadow_color", Color(0,0,0,0.8))
	l.add_theme_constant_override("shadow_offset_x", 2)
	l.add_theme_constant_override("shadow_offset_y", 2)
	add_child(l)
	return l

func _load_frames(char_id: String) -> SpriteFrames:
	var frames := SpriteFrames.new()
	frames.remove_animation("default")
	for anim in ANIM_DURATIONS.keys():
		frames.add_animation(anim)
		frames.set_animation_loop(anim, anim in ["idle", "run", "defend"])
		var dir_path := "res://assets/%s/%s" % [char_id, anim]
		var dir := DirAccess.open(dir_path)
		var files: Array[String] = []
		if dir:
			for f in dir.get_files():
				if f.ends_with(".png"):
					files.append(f)
		files.sort()
		for f in files:
			frames.add_frame(anim, load(dir_path + "/" + f))
		if files.size() > 0:
			frames.set_animation_speed(anim, float(files.size()) / float(ANIM_DURATIONS[anim]))
	return frames

func _make_fighter(display_name: String, char_id: String, pos: Vector2, facing: int, is_player: bool) -> Dictionary:
	var root := Node2D.new()
	root.position = pos
	add_child(root)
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
	sprite.scale = Vector2(4, 4)
	sprite.offset = Vector2(-10, -64)
	sprite.flip_h = facing < 0
	root.add_child(sprite)
	return {
		"name": display_name, "id": char_id, "root": root, "sprite": sprite,
		"pos": pos, "vel": Vector2.ZERO, "facing": facing, "is_player": is_player,
		"health": 100.0, "energy": 35.0, "state": "idle", "state_time": 0.0,
		"state_duration": 0.0, "hit_done": false, "ai_timer": 0.6, "ai_move": 0,
		"flash": 0.0, "dead": false
	}

func _build_hud() -> void:
	bars["player_health"] = _make_bar(Vector2(55, 72), Color(0.95,0.25,0.18), false)
	bars["cpu_health"] = _make_bar(Vector2(745, 72), Color(0.25,0.85,0.75), true)
	bars["player_energy"] = _make_bar(Vector2(55, 112), Color(1,0.72,0.2), false, 14.0)
	bars["cpu_energy"] = _make_bar(Vector2(745, 112), Color(0.45,0.75,1), true, 14.0)
	
	_make_label("FIRE KNIGHT", 24, Vector2(58, 40), Vector2(420, 34))
	_make_label("WIND HASHASHIN", 24, Vector2(802, 40), Vector2(420, 34), HORIZONTAL_ALIGNMENT_RIGHT)
	timer_label = _make_label("99", 42, Vector2(590, 48), Vector2(100, 55), HORIZONTAL_ALIGNMENT_CENTER)
	result_label = _make_label("", 64, Vector2(140, 255), Vector2(1000, 90), HORIZONTAL_ALIGNMENT_CENTER)
	result_label.add_theme_color_override("font_color", Color(1,0.86,0.4))
	_make_label("A/D di chuyển • W nhảy • S đỡ • Shift lăn • J/K/L đánh 1/2/3 • U tuyệt chiêu • R đấu lại", 19, Vector2(0, 682), Vector2(VIEW_W, 30), HORIZONTAL_ALIGNMENT_CENTER)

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
	var layer := CanvasLayer.new()
	add_child(layer)
	var defs := [
		["left", "◀", Vector2(24, 548)], ["right", "▶", Vector2(118, 548)],
		["jump", "NHẢY", Vector2(212, 548)], ["defend", "ĐỠ", Vector2(24, 622)],
		["roll", "LĂN", Vector2(118, 622)],
		["attack1", "ĐÁNH 1", Vector2(812, 548)], ["attack2", "ĐÁNH 2", Vector2(918, 548)],
		["attack3", "ĐÁNH 3", Vector2(1024, 548)], ["special", "TUYỆT CHIÊU", Vector2(1090, 622)],
		["restart", "ĐẤU LẠI", Vector2(812, 622)]
	]
	for d in defs:
		var b := Button.new()
		b.text = d[1]
		b.position = d[2]
		b.size = Vector2(150 if d[0] == "special" else 88, 58)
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
	game_over = false
	match_time = 99.0
	result_label.text = ""
	for f in [player, cpu]:
		f.health = 100.0
		f.energy = 35.0
		f.vel = Vector2.ZERO
		f.state = "idle"
		f.state_time = 0.0
		f.dead = false
		f.flash = 0.0
	player.pos = Vector2(360, GROUND_Y)
	cpu.pos = Vector2(920, GROUND_Y)
	_sync_fighter(player)
	_sync_fighter(cpu)
	_play(player, "idle")
	_play(cpu, "idle")
	_update_hud()

func _process(delta: float) -> void:
	if Input.is_key_pressed(KEY_R) or touch_pressed.get("restart", false):
		_reset_match()
	if not game_over:
		match_time = maxf(0.0, match_time - delta)
		if match_time <= 0.0:
			_finish(player if player.health >= cpu.health else cpu)
		_update_fighter(player, cpu, delta, true)
		_update_fighter(cpu, player, delta, false)
	else:
		_update_animation_only(player, delta)
		_update_animation_only(cpu, delta)
	timer_label.text = str(int(ceil(match_time)))
	_update_hud()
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
	# Face opponent when free to act.
	if f.state in ["idle", "run"] and absf(foe.pos.x - f.pos.x) > 4.0:
		f.facing = 1 if foe.pos.x > f.pos.x else -1
	var on_ground: bool = f.pos.y >= GROUND_Y - 0.5
	var busy: bool = f.state not in ["idle", "run", "jump_up", "jump_down"]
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
		if want_attack != "":
			if want_attack == "special" and f.energy < 50.0:
				want_attack = "attack2"
			_start_attack(f, "air_attack" if not on_ground and want_attack != "special" else want_attack)
		elif want_roll and on_ground:
			_set_state(f, "roll", ANIM_DURATIONS.roll)
			f.vel.x = float(f.facing) * 520.0
		elif want_defend and on_ground:
			_set_state(f, "defend", 0.18)
			f.vel.x = 0.0
		elif want_jump and on_ground:
			f.vel.y = -880.0
			_set_state(f, "jump_up", ANIM_DURATIONS.jump_up)
		else:
			if on_ground:
				f.vel.x = float(move) * 330.0
				var next_state := "run" if move != 0 else "idle"
				if f.state != next_state:
					_set_state(f, next_state, 999.0)
			else:
				f.vel.x = move_toward(f.vel.x, float(move) * 300.0, 900.0 * delta)
	# Attack movement and hit moment.
	if f.state in ATTACKS:
		var spec: Dictionary = ATTACKS[f.state]
		if f.state == "special":
			f.vel.x = float(f.facing) * 260.0
		elif f.pos.y >= GROUND_Y - 0.5:
			f.vel.x = move_toward(f.vel.x, float(f.facing) * 90.0, 700.0 * delta)
		if not f.hit_done and f.state_time >= f.state_duration * float(spec.hit_at):
			f.hit_done = true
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
	# Keep fighters from occupying the same spot.
	if absf(f.pos.x - foe.pos.x) < 78.0 and absf(f.pos.y - foe.pos.y) < 120.0:
		f.pos.x = foe.pos.x + (78.0 if f.pos.x >= foe.pos.x else -78.0)
	# Timed states return to idle.
	if f.state_duration < 900.0 and f.state_time >= f.state_duration and not f.dead:
		_set_state(f, "idle" if f.pos.y >= GROUND_Y - 0.5 else "jump_down", 999.0)
	_sync_fighter(f)

func _ai_decide(f: Dictionary, foe: Dictionary, delta: float) -> Dictionary:
	var out := {"move": 0, "jump": false, "defend": false, "roll": false, "attack": ""}
	var dist := absf(foe.pos.x - f.pos.x)
	var toward := 1 if foe.pos.x > f.pos.x else -1
	f.ai_timer -= delta
	if f.ai_timer <= 0.0:
		f.ai_timer = randf_range(0.35, 0.8)
		var roll := randf()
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
			if foe.state in ATTACKS and roll < 0.42:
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
	if dist <= 150.0 and foe.state in ATTACKS and randf() < 0.025:
		out.defend = true
		out.attack = ""
	return out

func _start_attack(f: Dictionary, attack: String) -> void:
	if attack == "special":
		f.energy = maxf(0.0, f.energy - 50.0)
	_set_state(f, attack, ANIM_DURATIONS[attack])
	f.hit_done = false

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
	defender.health = maxf(0.0, defender.health - damage)
	defender.energy = minf(100.0, defender.energy + damage * 0.7)
	attacker.energy = minf(100.0, attacker.energy + float(spec.energy))
	defender.flash = 0.16
	_spawn_vfx("block" if blocked else ("special" if attacker.state == "special" else ("fire_hit" if attacker.id == "fire_knight" else "wind_hit")), defender.pos + Vector2(0, -105), attacker.facing)
	_spawn_vfx("impact", defender.pos + Vector2(0, -105), attacker.facing)
	defender.vel.x = float(attacker.facing) * (180.0 if blocked else 330.0)
	if defender.health <= 0.0:
		defender.dead = true
		_set_state(defender, "death", ANIM_DURATIONS.death)
		_finish(attacker)
	elif not blocked:
		_set_state(defender, "hurt", ANIM_DURATIONS.hurt)

func _finish(winner: Dictionary) -> void:
	if game_over:
		return
	game_over = true
	result_label.text = winner.name.to_upper() + " THẮNG!\nNhấn R hoặc ĐẤU LẠI"
	result_label.add_theme_font_size_override("font_size", 52)

func _set_state(f: Dictionary, state: String, duration: float) -> void:
	f.state = state
	f.state_time = 0.0
	f.state_duration = duration
	_play(f, state)

func _play(f: Dictionary, anim: String) -> void:
	var sprite: AnimatedSprite2D = f.sprite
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
	bars.player_health.value = player.health
	bars.cpu_health.value = cpu.health
	bars.player_energy.value = player.energy
	bars.cpu_energy.value = cpu.energy

func _spawn_vfx(effect: String, pos: Vector2, facing: int) -> void:
	var frames := SpriteFrames.new()
	frames.remove_animation("default")
	frames.add_animation("play")
	frames.set_animation_loop("play", false)
	var dir := DirAccess.open("res://assets/vfx/" + effect)
	var files: Array[String] = []
	if dir:
		for f in dir.get_files():
			if f.ends_with(".png"):
				files.append(f)
	files.sort()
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
	add_child(spr)
	spr.play("play")
	spr.animation_finished.connect(spr.queue_free)
