extends Node

# This scene lives only in the managed local checkout. All changes are in memory.
var command_file: String
var lights: Array[Light3D] = []
var overlay := Label.new()
var generation := 0
var last_read := 0
var last_heartbeat := 0
var last_report := 0
var frames := 0
var level: Node
var caption := ""
var status := "Loading TPS…"

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	var args := OS.get_cmdline_user_args()
	if args.size() != 1 or DisplayServer.get_name() == "headless":
		get_tree().quit(2)
		return
	command_file = args[0]
	get_window().title = "ForkOS  /  Godot TPS"
	get_window().unresizable = true
	get_window().content_scale_size = Vector2i(960, 540)
	var layer := CanvasLayer.new()
	layer.layer = 100
	add_child(layer)
	var panel := PanelContainer.new()
	panel.position = Vector2(12, 12)
	var box := StyleBoxFlat.new()
	box.bg_color = Color(0.065, 0.08, 0.10, 0.9)
	box.set_content_margin_all(10)
	box.set_corner_radius_all(6)
	panel.add_theme_stylebox_override("panel", box)
	layer.add_child(panel)
	overlay.add_theme_font_size_override("font_size", 15)
	panel.add_child(overlay)
	overlay.text = "ForkOS    /    Loading TPS…"
	var config: ConfigFile = get_node("/root/Settings").config_file
	config.set_value("video", "display_mode", Window.MODE_WINDOWED)
	config.set_value("video", "vsync", DisplayServer.VSYNC_DISABLED)
	config.set_value("video", "scale_filter", Viewport.SCALING_3D_MODE_BILINEAR)
	config.set_value("video", "resolution_scale", 1.0)
	config.set_value("rendering", "shadow_mapping", true)
	config.set_value("rendering", "gi_type", 1)
	config.set_value("rendering", "gi_quality", 0)
	config.set_value("rendering", "volumetric_fog", false)
	await RenderingServer.frame_post_draw
	var scene := load("res://level/level.tscn") as PackedScene
	if not scene:
		get_tree().quit(3)
		return
	level = scene.instantiate()
	add_child(level)
	level.quit.connect(func(): _finish("level quit"))
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	for light in level.find_children("*", "Light3D", true, false):
		if light.shadow_enabled:
			lights.append(light)
	last_heartbeat = Time.get_ticks_msec()
	RenderingServer.frame_post_draw.connect(_on_draw)

func _input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_F8:
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE if Input.mouse_mode == Input.MOUSE_MODE_CAPTURED else Input.MOUSE_MODE_CAPTURED
		get_viewport().set_input_as_handled()

func _apply(data: Dictionary) -> void:
	var window := get_window()
	window.scaling_3d_mode = Viewport.SCALING_3D_MODE_BILINEAR
	window.scaling_3d_scale = float(data.scale) / 100.0
	window.msaa_3d = [Viewport.MSAA_DISABLED, Viewport.MSAA_2X, Viewport.MSAA_4X][int(data.aa)]
	Engine.max_fps = int(data.cap)
	var shadows_enabled := 0
	for light in lights:
		if is_instance_valid(light):
			light.shadow_enabled = data.shadows
			if light.shadow_enabled:
				shadows_enabled += 1
	generation = int(data.generation)
	caption = "%d%% scale    Shadows %s    MSAA %s    Cap %d" % [
		roundi(window.scaling_3d_scale * 100), "on" if data.shadows else "off",
		["off", "2x", "4x"][window.msaa_3d], Engine.max_fps]
	frames = 0
	last_report = Time.get_ticks_usec()
	print("FORKOS " + JSON.stringify({"generation": generation, "scale": roundi(window.scaling_3d_scale * 100),
		"aa": window.msaa_3d, "shadows": shadows_enabled > 0, "cap": Engine.max_fps,
		"lights": lights.size(), "gpu": RenderingServer.get_video_adapter_name(),
		"renderer": RenderingServer.get_current_rendering_method()}))

func _finish(reason: String) -> void:
	print("ForkOS exit: " + reason)
	get_tree().quit()

func _notification(what: int) -> void:
	if what == NOTIFICATION_WM_CLOSE_REQUEST:
		print("ForkOS exit: window close requested")

func _process(_delta: float) -> void:
	var now := Time.get_ticks_msec()
	if not level or now - last_read < 200:
		return
	last_read = now
	# A shader compilation or slow frame can block polling while the host is still writing.
	var data = JSON.parse_string(FileAccess.get_file_as_string(command_file))
	if data is Dictionary and data.get("stop", false):
		_finish("controller stop")
		return
	if not data is Dictionary or abs(Time.get_unix_time_from_system() - float(data.get("timestamp", 0))) >= 90:
		if now - last_heartbeat > 90000:
			_finish("controller heartbeat timeout")
		return
	last_heartbeat = now
	if int(data.generation) > generation:
		_apply(data)
	status = data.status
	var goal: Dictionary = data.goal
	overlay.text = "ForkOS    /    %s\n%s\nGoal    ≥ %d FPS     ≤ %d%% CPU     ≤ %d MiB    ·    F8 mouse" % [
		status, caption, goal.min_fps, goal.max_cpu, goal.max_mib]

func _on_draw() -> void:
	if generation == 0:
		return
	frames += 1
	var now := Time.get_ticks_usec()
	if now - last_report >= 400000:
		var valid := is_instance_valid(get_viewport().get_camera_3d()) and not get_tree().paused and get_window().mode != Window.MODE_MINIMIZED
		print("FRAME %d %d %d %d" % [generation, now, frames, int(valid)])
		frames = 0
		last_report = now
