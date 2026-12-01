# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Chamfer the edges of a single upper face. Inspect its new narrow reflection.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

bpy.ops.mesh.primitive_cube_add(size=2)
obj = bpy.context.object
# Resolve the upper polygon by its normal rather than guessing a short face name.
upper = [p.m3d_name for p in obj.data.polygons if p.normal.z > 0.99]
assert len(upper) == 1
bpy.ops.mesh.bevel(offset=0.12, segments=1, faces=upper)
print(m3d.report())

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/bevel_selected_edges.m3d")
