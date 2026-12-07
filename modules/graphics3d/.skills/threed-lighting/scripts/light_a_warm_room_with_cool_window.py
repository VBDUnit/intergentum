# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Compare a warm practical with daylight from the other side of a tabletop.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
from mathutils import Vector
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

# Match the warm key to a tungsten motivation. Preserve the subject material for comparison.
key = bpy.data.objects["Key"]
key.data.color = (1,0.55,0.2)
subject = bpy.data.objects["Subject"]
# Offsets and panel sizes below are in metres. The new lamp is at scene root.
unit = bpy.context.scene.unit_settings.scale_length
target = subject.matrix_world.to_translation()
position = target + Vector((0.08, 0.07, 0.07)) / unit
bpy.ops.object.light_add(type="AREA", location=position.to_tuple())
lamp = bpy.context.object
lamp.name = "Window"
# Track the subject origin in world space, including its parent transform.
lamp.constraints.new(type="TRACK_TO").target = subject
lamp.data.size = 0.12 / unit
lamp.data.energy = 0.45
lamp.data.color = (0.76, 0.84, 1)

# Inspect both sides of the subject in the same shaded frame. Use a neutral patch on
# the cool side if you need to distinguish a source colour cast from the surface colour.
m3d.save(destination + "/light_a_warm_room_with_cool_window.m3d")
