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

# A child with an identity local pose shares Hero's evaluated pose, including a rig or TRACK_TO.
bpy.ops.object.camera_add()
technical = bpy.context.object
technical.name = "Technical"
technical.parent = hero
technical.data.type = "ORTHO"
pose = subject.matrix_world
centre = pose.to_translation()
diameter = 2 * max([(pose @ v.co - centre).length for v in subject.data.vertices])
technical.data.ortho_scale = diameter * 1.65
technical.data.clip_start = hero.data.clip_start
technical.data.clip_end = hero.data.clip_end
# Keep the original as the active delivery camera. Inspect camera="Hero, Technical", layout="frames".
bpy.context.scene.camera = hero

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/compare_ortho_and_perspective.m3d")
