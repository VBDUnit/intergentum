# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Build an indexed tetrahedron; expect four triangular faces and positive signed volume.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d, trimesh
bpy.ops.wm.read_factory_settings(use_empty=True)

vertices = [(0,0,0), (2,0,0), (0,2,0), (0,0,2)]
faces = [(0,2,1), (0,1,3), (1,2,3), (2,0,3)]

# Winding is counterclockwise from outside. Shared indices give adjacent sides a common edge.
mesh = trimesh.Trimesh(vertices=vertices, faces=faces)
bpy.data.objects[mesh.metadata["name"]].name = "Shell"
# A tetrahedron occupies one sixth of the box spanned by its perpendicular edges.
volume = mesh.volume
solid = mesh.is_volume
print("Outward closed mesh", solid, "volume", volume)
assert solid and abs(volume - 2**3 / 6) < 0.00001, "Check face winding and shared indices."

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/build_indexed_mesh.m3d")
