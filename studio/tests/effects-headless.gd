# Run against the extracted Godot effect bundle.
extends SceneTree

var failures := 0

func _initialize() -> void:
	call_deferred("verify")

func check(condition: bool, label: String) -> void:
	if not condition:
		failures += 1
		push_error(label)

func verify() -> void:
	var packed := load("res://World.tscn") as PackedScene
	if packed == null:
		quit(1)
		return
	var world := packed.instantiate()
	root.add_child(world)
	await process_frame
	await process_frame
	world.set_process(false)
	world.set_physics_process(false)
	check(world.attached_effects.size() == 5, "Enabled map, bridge, two lanterns and hero effects should be present.")
	if failures:
		quit(1)
		return
	var placements: Dictionary = {}
	for effect: Node3D in world.attached_effects:
		placements[effect.get_meta("target_id")] = effect
	var map: Node3D = placements["map"]
	var lamp_a: Node3D = placements["lantern-a"]
	var lamp_b: Node3D = placements["lantern-b"]
	var bridge: Node3D = placements["bridge"].get_parent()
	var hand: Node3D = placements["hero-a"]
	var socket := hand.get_parent() as BoneAttachment3D
	var rig: Skeleton3D = world.effect_skeletons["hero-a"]
	check(map.get_parent() == world.effect_targets["map"], "Map effect is not on the map anchor.")
	check(lamp_a.get_parent() == world.effect_targets["lantern-a"], "Lantern A wrong parent.")
	check(lamp_b.get_parent() == world.effect_targets["lantern-b"], "Lantern B wrong parent.")
	check(bridge.get_children().filter(func(part: Node) -> bool: return part is MeshInstance3D).size() == 19,
		"Bridge geometry and effect are not on the same object.")
	check(socket != null and socket.bone_name == "right_hand" and socket.get_parent() == rig, "Hero effect did not use BoneAttachment3D.")
	var a_pos := lamp_a.global_position
	var b_pos := lamp_b.global_position
	var map_pos := map.global_position
	var hand_pos := hand.global_position
	var bridge_pos: Vector3 = placements["bridge"].global_position
	world.effect_targets["lantern-a"].position.x += 1.0
	bridge.position.y += .62
	world.effect_targets["hero-a"].position.z += 0.8
	await process_frame
	check(is_equal_approx(lamp_a.global_position.x, a_pos.x + 1), "Lantern effect does not follow its object.")
	check(lamp_b.global_position.is_equal_approx(b_pos), "Lantern B moved with Lantern A.")
	check(map.global_position.is_equal_approx(map_pos), "Map effect moved with Lantern A.")
	check(is_equal_approx(placements["bridge"].global_position.y, bridge_pos.y + .62), "Bridge effect does not follow the bridge.")
	check(is_equal_approx(hand.global_position.z, hand_pos.z + .8), "Hand effect did not move with the hero.")
	hand_pos = hand.global_position
	var hand_index := rig.find_bone("right_hand")
	rig.set_bone_pose_position(hand_index, rig.get_bone_pose_position(hand_index) + Vector3.UP * .34)
	await process_frame
	await process_frame
	check(is_equal_approx(hand.global_position.y, hand_pos.y + .34), "Hand effect did not move with the animated bone.")
	var a_particles := lamp_a.get_child(0) as CPUParticles3D
	var b_particles := lamp_b.get_child(0) as CPUParticles3D
	a_particles.amount = 17
	a_particles.mesh.material.albedo_color = Color.RED
	check(b_particles.amount == 39, "Particle count leaked between instances.")
	check(b_particles.mesh.material.albedo_color != Color.RED, "Particle material leaked between instances.")
	if not failures:
		print("Effects followed map, individual lanterns and an animated hero bone. Resource isolation OK.")
	quit(1 if failures else 0)
