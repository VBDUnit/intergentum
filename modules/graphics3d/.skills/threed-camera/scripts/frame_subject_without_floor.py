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

from mathutils import Vector
# For a round subject the vertical field of view is the limiting axis of this landscape shot.
radius = max(subject.dimensions)/2
distance = radius*1.35*2*hero.data.lens/24 + radius
direction = (hero.location-subject.location).normalized()
hero.location = subject.location + direction*distance
hero.rotation_euler = (subject.location-hero.location).to_track_quat("-Z","Y").to_euler()

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/frame_subject_without_floor.m3d")
