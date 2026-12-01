# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Add an orthographic comparison camera at the Hero pose. Request both named cameras.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject, hero = bpy.data.objects["Subject"], bpy.data.objects["Hero"]

bpy.ops.object.camera_add(location=hero.location.to_tuple(),rotation=hero.rotation_euler.to_tuple())
technical = bpy.context.object
technical.name = "Technical"
technical.data.type = "ORTHO"
technical.data.ortho_scale = subject.dimensions.x*1.65
technical.data.clip_start = 0.001
# Keep the original as the active delivery camera. Inspect camera="Hero, Technical", layout="frames".
bpy.context.scene.camera = hero

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/compare_ortho_and_perspective.m3d")
