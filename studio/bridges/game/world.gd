extends Node3D

const FX := preload("res://studio_fx.gd")

var hero := MeshInstance3D.new()
var beacon := MeshInstance3D.new()
var caption := Label.new()
var finished := false
var elapsed := 0.0
var ambience := 0.0
var effect_targets: Dictionary = {}
var effect_skeletons: Dictionary = {}
var attached_effects: Array[Node3D] = []

func material(color: Color) -> StandardMaterial3D:
	var paint := StandardMaterial3D.new()
	paint.albedo_color = color
	return paint

func _ready() -> void:
	var camera := Camera3D.new()
	add_child(camera)
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 8.8
	camera.position = Vector3(5.5, 8.5, 10.5)
	camera.look_at(Vector3(0.0, 0.65, 0.0))
	camera.current = true
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-60, -30, 0)
	sun.light_energy = 1.2
	add_child(sun)
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color("#a3c9db")
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color.WHITE
	environment.ambient_light_energy = 0.65
	var sky := WorldEnvironment.new()
	sky.environment = environment
	add_child(sky)
	var body := CapsuleMesh.new()
	body.radius = 0.23
	body.height = 0.73
	hero.mesh = body
	hero.material_override = material(Color("#dd563f"))
	add_child(hero)
	var ring := TorusMesh.new()
	ring.inner_radius = 0.20
	ring.outer_radius = 0.32
	beacon.mesh = ring
	beacon.rotation.x = PI / 2.0
	beacon.material_override = material(Color("#f8c03d"))
	beacon.position = Vector3(3.1, 1.25, 0.1)
	add_child(beacon)
	var hud := CanvasLayer.new()
	add_child(hud)
	hud.add_child(caption)
	caption.position = Vector2(22, 18)
	caption.add_theme_font_size_override("font_size", 22)
	caption.add_theme_constant_override("outline_size", 6)
	caption.add_theme_color_override("font_outline_color", Color("#243641"))
	reset_game()
	setup_effect_targets()

func anchor(parent: Node3D, node_name: String, at: Vector3) -> Node3D:
	var target := Node3D.new()
	target.name = node_name
	parent.add_child(target)
	target.position = at
	return target

func lantern(label: String, at: Vector3, color: Color) -> Node3D:
	var socket := anchor(self, label, at)
	var hull := MeshInstance3D.new()
	var shape := CylinderMesh.new()
	shape.top_radius = 0.16
	shape.bottom_radius = 0.14
	shape.height = 0.30
	hull.mesh = shape
	hull.material_override = material(color)
	socket.add_child(hull)
	return socket

func character_skeleton(parent: Node3D, color: Color) -> Skeleton3D:
	var rig := Skeleton3D.new()
	parent.add_child(rig)
	rig.add_bone("root")
	rig.add_bone("head")
	rig.add_bone("right_hand")
	rig.set_bone_parent(1, 0)
	rig.set_bone_parent(2, 0)
	rig.set_bone_rest(1, Transform3D(Basis.IDENTITY, Vector3(0, 0.45, 0)))
	rig.set_bone_rest(2, Transform3D(Basis.IDENTITY, Vector3(0.28, 0.08, 0.02)))
	rig.reset_bone_poses()
	for tracked_bone in ["head", "right_hand"]:
		var attachment := BoneAttachment3D.new()
		rig.add_child(attachment, true)
		attachment.bone_name = tracked_bone
		var sphere := SphereMesh.new()
		sphere.radius = 0.17 if tracked_bone == "head" else 0.09
		sphere.height = 2.0 * sphere.radius
		var detail := MeshInstance3D.new()
		detail.mesh = sphere
		detail.material_override = material(color)
		attachment.add_child(detail)
	return rig

func bridge_instance() -> Node3D:
	var bridge := anchor(self, "BridgeInstance", Vector3(0.05, 1.25, 0))
	var decoration := get_node_or_null("Декорації")
	if decoration != null:
		for part: Node in decoration.find_children("*", "MeshInstance3D", true, false):
			var label := str(part.name).to_lower().replace(" ", "").replace("_", "")
			if label.begins_with("bridgeplank") or label.begins_with("handrail") or label.begins_with("post"):
				part.reparent(bridge, true)
	return bridge

func setup_effect_targets() -> void:
	effect_targets["map"] = anchor(self, "MapAnchor", Vector3(0, 0.72, -1.7))
	effect_targets["bridge"] = bridge_instance()
	effect_targets["lantern-a"] = lantern("LanternA", Vector3(-2.55, 0.98, -0.89), Color("#efb541"))
	effect_targets["lantern-b"] = lantern("LanternB", Vector3(2.55, 0.98, -0.89), Color("#8fc7ed"))
	effect_targets["hero-a"] = hero
	effect_skeletons["hero-a"] = character_skeleton(hero, Color("#ffc1a0"))
	var friend := MeshInstance3D.new()
	friend.name = "Friend"
	friend.mesh = hero.mesh
	friend.material_override = material(Color("#796dc7"))
	add_child(friend)
	friend.position = Vector3(2.7, 0.94, 1.65)
	effect_targets["hero-b"] = friend
	effect_skeletons["hero-b"] = character_skeleton(friend, Color("#ffd7b0"))
	attached_effects = FX.attach_all(FX.read_configs(), effect_targets, effect_skeletons)

func _process(delta: float) -> void:
	ambience += delta
	for id in effect_skeletons.keys():
		var rig := effect_skeletons[id] as Skeleton3D
		var phase := ambience * 2.5 + (0.0 if id == "hero-a" else PI / 2.0)
		rig.set_bone_pose_position(1, Vector3(0, 0.45 + 0.028 * sin(phase), 0))
		rig.set_bone_pose_position(2, Vector3(0.28 + 0.07 * cos(phase), 0.08 + 0.22 * sin(phase), 0.03))
		rig.set_bone_pose_rotation(2, Quaternion(Vector3.FORWARD, 0.36 * sin(phase)))
	var lantern_a := effect_targets.get("lantern-a") as Node3D
	if lantern_a != null:
		lantern_a.position.y = 0.98 + 0.12 * sin(ambience * 1.7)
		lantern_a.rotation.y = ambience * 0.45

func reset_game() -> void:
	hero.position = Vector3(-3.0, 0.94, 0.05)
	finished = false
	beacon.visible = true
	elapsed = 0.0
	caption.text = "Дістанься золотого маячка   •   Рух — стрілки"

func _unhandled_key_input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and event.physical_keycode == KEY_R:
		reset_game()

func _physics_process(delta: float) -> void:
	if finished:
		return
	elapsed += delta
	beacon.rotate_y(delta * 1.8)
	var axis := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
	var next := hero.position + Vector3(axis.x, 0, axis.y) * delta * 2.35
	next.x = clampf(next.x, -4.45, 4.45)
	next.z = clampf(next.z, -2.9, 2.9)
	if absf(next.x) < 1.58 and absf(next.z) > 0.49:
		return
	var bridge_height := 0.66 + 0.28 * (1.0 - pow(next.x / 2.0, 2))
	next.y = (maxf(0.55, bridge_height + 0.09) if absf(next.z) < 0.62 and absf(next.x) < 1.98 else 0.55) + 0.365
	hero.position = next
	if Vector2(next.x - beacon.position.x, next.z - beacon.position.z).length() < 0.48:
		finished = true
		beacon.visible = false
		caption.text = "Міст пройдено за %.1f с!   •   R — зіграти знову" % elapsed
