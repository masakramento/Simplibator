# Run in an isolated Godot project containing the Studio GLB as Motion.glb.
extends SceneTree


func _initialize() -> void:
	call_deferred("verify")


func verify() -> void:
	var packed := load("res://Motion.glb") as PackedScene
	if packed == null:
		push_error("Godot did not import the Studio GLB")
		quit(1)
		return
	var scene := packed.instantiate()
	root.add_child(scene)
	var meshes := scene.find_children("*", "MeshInstance3D", true, false)
	var bones := scene.find_children("*", "Skeleton3D", true, false)
	var players := scene.find_children("*", "AnimationPlayer", true, false)
	if bones.size() != 1 or meshes.is_empty() or players.size() != 1:
		push_error("Expected a visible mesh, one skeleton, and one animation player")
		quit(1)
		return
	var mesh := meshes[0] as MeshInstance3D
	var skeleton := bones[0] as Skeleton3D
	var player := players[0] as AnimationPlayer
	var names := player.get_animation_list()
	var arm := skeleton.find_bone("Arm")
	if mesh.skin == null or skeleton.get_bone_count() != 2 or names.size() != 1 or arm < 0:
		push_error("The mesh, bone hierarchy, or clip was lost")
		quit(1)
		return
	var duration := player.get_animation(names[0]).length
	if absf(duration - 2.002) > 0.015:
		push_error("Clip speed did not survive export: %.4f seconds" % duration)
		quit(1)
		return
	player.play(names[0])
	player.seek(0, true)
	var first := skeleton.get_bone_pose_rotation(arm)
	var initial_vertices := posed_vertices(mesh, skeleton)
	player.seek(duration * .5, true)
	var middle := skeleton.get_bone_pose_rotation(arm)
	var final_vertices := posed_vertices(mesh, skeleton)
	var deform := 0.0
	for index in initial_vertices.size():
		deform = maxf(deform, initial_vertices[index].distance_to(final_vertices[index]))
	if first.angle_to(middle) < .15 or deform < .05:
		push_error("The imported clip did not move the arm and its weighted vertices")
		quit(1)
		return
	print("Godot imported and played %s (%.3f s). Skin deformation %.3f m." % [names[0], duration, deform])
	quit(0)


func posed_vertices(model: MeshInstance3D, skeleton: Skeleton3D) -> PackedVector3Array:
	var arrays := model.mesh.surface_get_arrays(0)
	var coordinates: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
	var bind_ids: PackedInt32Array = arrays[Mesh.ARRAY_BONES]
	var weights: PackedFloat32Array = arrays[Mesh.ARRAY_WEIGHTS]
	var stride := bind_ids.size() / coordinates.size()
	var points := PackedVector3Array()
	for index in coordinates.size():
		var point := Vector3.ZERO
		for slot in stride:
			var influence := index * stride + slot
			if weights[influence] <= 0.0:
				continue
			var bind_id := bind_ids[influence]
			var b := model.skin.get_bind_bone(bind_id)
			if b < 0:
				b = skeleton.find_bone(model.skin.get_bind_name(bind_id))
			var pose := skeleton.get_bone_global_pose(b)
			point += (pose * model.skin.get_bind_pose(bind_id) * coordinates[index]) * weights[influence]
		points.append(point)
	return points
