# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Add a broad, weak camera-side fill. Look for detail in the contact-side shadow.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
bpy.ops.object.light_add(type="AREA", location=(0.08, -0.13, 0.09))
lamp = bpy.context.object
lamp.name = "Fill"
# A panel emits toward its local minus Z. Aim it after setting its position.
lamp.rotation_euler = (subject.location-lamp.location).to_track_quat("-Z","Y").to_euler()
lamp.data.size = 0.12
lamp.data.energy = 0.13
lamp.data.color = (1, 0.96, 0.9)

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/fill_a_shadow_without_flattening.m3d")
