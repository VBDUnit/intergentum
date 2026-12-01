# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Set out three bays with equal pitch, shared post thickness and level lintels.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

pitch, height, thickness = 1.8, 2.4, 0.12
for i in range(4):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(i*pitch,0,height/2))
    post = bpy.context.object
    post.name = "Post" + str(i+1)
    post.dimensions = (thickness,thickness,height)
# Place the beam on the post tops and include both end half-widths.
bpy.ops.mesh.primitive_cube_add(size=1,location=(1.5*pitch,0,height+thickness/2))
bpy.context.object.dimensions = (3*pitch+thickness,thickness,thickness)

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/assemble_repeating_bays.m3d")
