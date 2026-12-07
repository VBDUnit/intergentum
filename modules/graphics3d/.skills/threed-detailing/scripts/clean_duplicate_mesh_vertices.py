# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Weld a split seam on a two-triangle panel. Expect four vertices and two faces.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d, trimesh
bpy.ops.wm.read_factory_settings(use_empty=True)

vertices = [(0,0,0),(1,0,0),(1,1,0),(0,0,0),(1,1,0),(0,1,0)]
faces = [(0,1,2),(3,4,5)]

mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
obj = bpy.data.objects[mesh.metadata["name"]]
obj.name = "Shell"
print("Before weld (vertices, triangles)", len(mesh.vertices), len(mesh.faces))

bpy.context.view_layer.objects.active = obj
# Use a distance well below the smallest intended feature.
bpy.ops.mesh.remove_doubles(threshold=0.00001)
# Read the indexed triangles. Welding can change the underlying mesh representation.
counts = (len(mesh.vertices), len(mesh.faces))
print("After weld (vertices, triangles)", counts)
assert counts == (4, 2), "Inspect the seam and weld distance before using the panel."

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/clean_duplicate_mesh_vertices.m3d")
