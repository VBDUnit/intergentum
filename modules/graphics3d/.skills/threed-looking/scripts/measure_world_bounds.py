# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Measure the world-aligned extents of the subject after object transforms.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

obj = bpy.data.objects["Subject"]
# Transform vertices into the same world frame before taking component extrema.
world = [obj.matrix_world @ v.co for v in obj.data.vertices]
for axis in range(3):
    values = [point[axis] for point in world]
    print(axis, min(values), max(values))
