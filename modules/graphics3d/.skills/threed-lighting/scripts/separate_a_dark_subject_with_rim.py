# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Lift the silhouette on the right with a narrow edge light; retain the shadow side.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
bpy.ops.object.light_add(type="AREA", location=(0.06, 0.08, 0.07))
lamp = bpy.context.object
lamp.name = "Rim"
# A panel emits toward its local minus Z. Aim it after setting its position.
lamp.rotation_euler = (subject.location-lamp.location).to_track_quat("-Z","Y").to_euler()
lamp.data.size = 0.05
lamp.data.energy = 0.55
lamp.data.color = (0.83, 0.91, 1)

lamp.data.shape = "RECTANGLE"
lamp.data.size_y = 0.015

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/separate_a_dark_subject_with_rim.m3d")
