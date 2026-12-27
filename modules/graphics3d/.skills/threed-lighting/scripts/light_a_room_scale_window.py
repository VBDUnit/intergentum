# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Aim a room-scale window panel at a sculpture. Compare the gradient on the gallery casting.
# run_python_file • packages="ThreeD" • inputs: source = readable path to gallery.m3d (seed 3d/gallery.m3d)
# Bind destination to a writable folder. Grant source r and destination w in paths.
import bpy, m3d
from mathutils import Vector
m3d.load(source, replace=True)

window = bpy.data.objects["Window"]
plinth = bpy.data.objects["Stone plinth"]
unit = bpy.context.scene.unit_settings.scale_length
# Target the body above the plinth. The model's mesh origin is at floor level.
focus = plinth.matrix_world.to_translation() + Vector((0, 0, 1.0 / unit))
bpy.ops.object.empty_add(location=focus.to_tuple())
aim = bpy.context.object
aim.name = "Window aim"
window.constraints.new(type="TRACK_TO").target = aim

# Same apparent width as a 10 cm panel at 25 cm. Distance is in physical metres.
distance_m = (window.matrix_world.to_translation() - focus).length * unit
k = distance_m / 0.25
window.data.shape = "SQUARE"
window.data.size = 0.10 * k / unit
window.data.energy = 1.0 * k**2
window.data.color = (0.76, 0.84, 1)
print("Window", distance_m, "m to target,", window.data.size * unit, "m wide,", window.data.energy, "W")
# Check that the casting is on the emitting side, then look for the gradient across it from Gallery.
revision = destination + "/light_a_room_scale_window.m3d"
m3d.save(revision)
publish_result(f'analyze_model(scene={revision!r}, camera="Gallery", object_name="Leaning casting")')
