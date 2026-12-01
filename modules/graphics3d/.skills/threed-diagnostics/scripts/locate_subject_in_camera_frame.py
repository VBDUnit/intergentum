# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Measure subject-centre depth and clip range. Use analyze_model for whole-object coverage.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject, hero = bpy.data.objects["Subject"], bpy.data.objects["Hero"]

# Transform the subject origin into camera space. Forward is the negative camera Z axis.
from mathutils import Vector
origin = hero.matrix_world @ Vector((0,0,0))
forward = ((hero.matrix_world @ Vector((0,0,-1))) - origin).normalized()
depth = (subject.location-origin).dot(forward)
print(subject.name, "centre depth", depth, "clip interval", hero.data.clip_start, hero.data.clip_end)
# For the full extent call analyze_model(scene=<source>, camera="Hero", object_name="Subject").
