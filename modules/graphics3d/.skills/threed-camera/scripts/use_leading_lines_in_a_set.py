# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Aim two thin stage rails toward the subject. Check the rails from the saved Hero camera.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

from math import atan2, sqrt
# Converging strips end short of the subject. Work in the XY floor plane.
for sign in [-1,1]:
    start = (0.042*sign,-0.047)
    end = (0.016*sign,-0.016)
    dx,dy = end[0]-start[0],end[1]-start[1]
    bpy.ops.mesh.primitive_cube_add(size=1,location=((start[0]+end[0])/2,(start[1]+end[1])/2,0.0004))
    rail = bpy.context.object
    rail.dimensions = (sqrt(dx*dx+dy*dy),0.0025,0.0008)
    rail.rotation_euler.z = atan2(dy,dx)

# Look through Hero. Both rails should lead toward the subject while their inner tips
# leave its silhouette readable. Inspect a top view to distinguish placement from perspective.
m3d.save(destination + "/use_leading_lines_in_a_set.m3d")
