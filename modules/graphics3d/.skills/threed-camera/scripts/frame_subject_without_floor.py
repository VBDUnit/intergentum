# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Set a safe subject-only frame for a sphere; the floor size has no influence.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject, hero = bpy.data.objects["Subject"], bpy.data.objects["Hero"]

# Frame the named round mesh from its present camera position. Its origin is the centre.
# Take world-space radii so a scaled or rotated parent is included in the fit.
pose = subject.matrix_world
centre = pose.to_translation()
radius = max([(pose @ v.co - centre).length for v in subject.data.vertices])
distance = (hero.matrix_world.to_translation() - centre).length
if radius <= 0 or distance <= radius:
    raise ValueError("A perspective fit needs a camera outside this subject. Use frame_objects to place it.")

# Keep the viewpoint for perspective. Fit the shorter side with a 35% margin.
aspect = bpy.context.scene.render.resolution_x / bpy.context.scene.render.resolution_y
hero.data.type = "PERSP"
hero.data.sensor_fit = "VERTICAL"
gate = hero.data.sensor_height * min(1, aspect)
hero.data.lens = gate * (distance - radius) / (2 * radius * 1.35)
hero.data.shift_x, hero.data.shift_y = 0, 0
hero.constraints.new(type="TRACK_TO").target = subject

# Read the subject's projected bounds and clip interval at the intended aspect before using this crop.
revision = destination + "/frame_subject_without_floor.m3d"
m3d.save(revision)
render = bpy.context.scene.render
publish_result(f'analyze_model(scene={revision!r}, camera={hero.name!r}, object_name={subject.name!r}, resolution_x="{render.resolution_x}", resolution_y="{render.resolution_y}")')
