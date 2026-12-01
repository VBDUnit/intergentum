# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Measure the vertical gap at a horizontal supporting plane. A positive gap means separation.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
floor = bpy.data.objects["Ground"]
# Transform mesh vertices: the origin need not lie on the bottom of the object.
bottom = min([(subject.matrix_world @ v.co).z for v in subject.data.vertices])
surface = (floor.matrix_world @ floor.data.vertices[0].co).z
print("Vertical clearance in scene units:", bottom-surface)
