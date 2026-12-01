# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Smooth a cylindrical wall while keeping the flat end caps separate.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

from math import radians
bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=1, depth=1.2)
# Neighbouring wall faces meet at 7.5 degrees. A cap meets the wall at 90.
bpy.ops.object.shade_smooth_by_angle(angle=radians(30))
print(m3d.text(bpy.context.object, faces=False))

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/smooth_curves_keep_hard_rims.m3d")
