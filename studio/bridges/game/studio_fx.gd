extends RefCounted
## Map IDs to live Node3D instances and character IDs to Skeleton3D nodes.
## World, object and bone attachments all keep offsets in target-local metres.

const PRESETS := ["fireflies", "sparks", "aura"]
const MAX_EFFECTS := 48

static func read_configs(path: String = "res://effects.json") -> Array:
	if not FileAccess.file_exists(path):
		return []
	var decoded: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not decoded is Dictionary or decoded.get("schema") != 1 or not decoded.get("effects") is Array:
		push_warning("Не вдалося прочитати effects.json.")
		return []
	return decoded.effects

static func attach_all(configs: Array, targets: Dictionary, skeletons: Dictionary) -> Array[Node3D]:
	var added: Array[Node3D] = []
	for item: Variant in configs.slice(0, MAX_EFFECTS):
		if not item is Dictionary:
			continue
		var effect := attach(item, targets, skeletons)
		if effect != null:
			added.append(effect)
	return added

static func attach(config: Dictionary, targets: Dictionary, skeletons: Dictionary) -> Node3D:
	if config.get("enabled", true) != true or not config.get("preset") in PRESETS:
		return null
	var target_id := str(config.get("instance", ""))
	var parent := targets.get(target_id) as Node3D
	if parent == null:
		push_warning("Не знайдено ціль ефекту: " + target_id)
		return null
	var offset: Variant = config.get("offset")
	if not offset is Array or offset.size() != 3:
		return null
	for component: Variant in offset:
		if not (component is float or component is int) or not is_finite(float(component)):
			return null
	var scale_value: Variant = config.get("size")
	var rate: Variant = config.get("rate")
	if not (scale_value is float or scale_value is int) or not (rate is float or rate is int):
		return null
	if config.get("bone") != null:
		var skeleton := skeletons.get(target_id) as Skeleton3D
		var bone_name := str(config["bone"])
		if skeleton == null or skeleton.find_bone(bone_name) < 0:
			push_warning("Не знайдено кістку ефекту: " + target_id + "/" + bone_name)
			return null
		var socket := BoneAttachment3D.new()
		socket.name = "EffectSocket"
		skeleton.add_child(socket, true)
		socket.bone_name = bone_name
		parent = socket
	var placement := Node3D.new()
	placement.name = "StudioEffect"
	placement.set_meta("effect_name", config.get("name", ""))
	placement.set_meta("target_id", target_id)
	parent.add_child(placement, true)
	placement.position = Vector3(clampf(float(offset[0]), -5, 5), clampf(float(offset[1]), -5, 5), clampf(float(offset[2]), -5, 5))
	var color := Color.from_string(str(config.get("color", "#ffd96e")), Color.GOLD)
	var size := clampf(float(scale_value), 0.1, 3.0)
	var particles := create_particles(config.preset, color, size, clampi(int(rate), 1, 100))
	placement.add_child(particles)
	if config.preset == "aura":
		var torus := TorusMesh.new()
		torus.inner_radius = 0.26 * size
		torus.outer_radius = 0.29 * size
		var ring := MeshInstance3D.new()
		ring.mesh = torus
		ring.material_override = luminous(color)
		placement.add_child(ring)
	return placement

static func luminous(color: Color) -> StandardMaterial3D:
	var paint := StandardMaterial3D.new()
	paint.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	paint.albedo_color = color
	paint.emission_enabled = true
	paint.emission = color
	paint.emission_energy_multiplier = 1.5
	return paint

static func create_particles(preset: String, color: Color, size: float, amount: int) -> CPUParticles3D:
	var particles := CPUParticles3D.new()
	particles.name = "Частинки"
	particles.local_coords = true
	particles.amount = amount
	particles.lifetime = 1.8 if preset == "sparks" else 3.1
	particles.preprocess = particles.lifetime
	particles.emission_shape = CPUParticles3D.EMISSION_SHAPE_SPHERE
	particles.emission_sphere_radius = size * (0.09 if preset == "sparks" else 0.42)
	particles.direction = Vector3.UP
	particles.spread = 37.0 if preset == "sparks" else 150.0
	particles.gravity = Vector3.DOWN * 2.2 if preset == "sparks" else Vector3.UP * 0.035
	particles.initial_velocity_min = size * (1.6 if preset == "sparks" else 0.07)
	particles.initial_velocity_max = size * (2.8 if preset == "sparks" else 0.23)
	particles.scale_amount_min = 0.35
	particles.scale_amount_max = 1.0
	var envelope := Curve.new()
	envelope.add_point(Vector2(0, 0))
	envelope.add_point(Vector2(0.2, 1))
	envelope.add_point(Vector2(0.75, 0.7))
	envelope.add_point(Vector2(1, 0))
	particles.scale_amount_curve = envelope
	var bead := SphereMesh.new()
	bead.radius = size * (0.033 if preset == "sparks" else 0.04)
	bead.height = bead.radius * 2.0
	bead.radial_segments = 6
	bead.rings = 3
	bead.material = luminous(color)
	particles.mesh = bead
	return particles
