# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Double distance and panel size while preserving incident light on the subject.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject, key = bpy.data.objects["Subject"], bpy.data.objects["Key"]
# Measure the original throw in the shared world frame.
offset = key.matrix_world.to_translation() - subject.matrix_world.to_translation()
unit = bpy.context.scene.unit_settings.scale_length
before_m = offset.length * unit
assert before_m > 0, "Choose a key at a nonzero distance from the subject."
# Reparent the key about the subject while keeping its current world placement.
bpy.ops.object.select_all(action="DESELECT")
key.select_set(True)
bpy.context.view_layer.objects.active = subject
bpy.ops.object.parent_set(type="OBJECT", keep_transform=True)

# The subject is now the pivot. Doubling a local offset doubles the world
# distance about that pivot even when the subject belongs to a transformed group.
factor = 2
key.location = key.location * factor
key.data.size *= factor
if key.data.shape == "RECTANGLE":
    key.data.size_y *= factor
key.data.energy *= factor**2
offset = key.matrix_world.to_translation() - subject.matrix_world.to_translation()
after_m = offset.length * unit
print("Key distance in metres", before_m, "to", after_m, "panel width in metres", key.data.size * unit, "watts", key.data.energy)
assert abs(after_m / before_m - factor) < 0.001, "Inspect the parent transform before comparing brightness."
# Compare two revisions from the same camera at a fixed manual exposure.

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/size_area_key_by_distance.m3d")
