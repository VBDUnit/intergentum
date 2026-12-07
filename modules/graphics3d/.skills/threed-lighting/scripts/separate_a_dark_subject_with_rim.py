# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Lift the silhouette on the right with a narrow edge light; retain the shadow side.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
from mathutils import Vector
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
# Offsets and panel sizes below are in metres. The new lamp is at scene root.
unit = bpy.context.scene.unit_settings.scale_length
target = subject.matrix_world.to_translation()
position = target + Vector((0.06, 0.08, 0.04)) / unit
bpy.ops.object.light_add(type="AREA", location=position.to_tuple())
lamp = bpy.context.object
lamp.name = "Rim"
# Track the subject origin in world space, including its parent transform.
lamp.constraints.new(type="TRACK_TO").target = subject
lamp.data.size = 0.05 / unit
lamp.data.energy = 0.55
lamp.data.color = (0.83, 0.91, 1)

lamp.data.shape = "RECTANGLE"
lamp.data.size_y = 0.015 / unit

# Compare the same camera at fixed exposure. Inspect the intended silhouette edge and the
# adjacent background. A panel can brighten the floor while leaving that edge dark.
m3d.save(destination + "/separate_a_dark_subject_with_rim.m3d")
