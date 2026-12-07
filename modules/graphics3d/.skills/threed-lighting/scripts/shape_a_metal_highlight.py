# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Turn a broad panel into a long reflection on metal. Compare the same camera.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

key = bpy.data.objects["Key"]
# Set RECTANGLE first; a square ignores the independent second dimension.
key.data.shape = "RECTANGLE"
unit = bpy.context.scene.unit_settings.scale_length
key.data.size = 0.024 / unit
key.data.size_y = 0.135 / unit
# Hold the previous watts and world fixed to see the effect of redistributing the light.
print(key.name, "strip in metres", key.data.size * unit, key.data.size_y * unit, "watts", key.data.energy)

# From Hero compare the length and width of the panel reflection with the control.
# If only the backdrop changes, check the panel's position in the subject's reflection.
m3d.save(destination + "/shape_a_metal_highlight.m3d")
