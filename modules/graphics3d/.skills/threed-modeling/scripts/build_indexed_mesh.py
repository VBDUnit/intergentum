# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Build an indexed tetrahedron; expect four triangular faces and positive signed volume.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

vertices = [(0,0,0), (2,0,0), (0,2,0), (0,0,2)]
faces = [(0,2,1), (0,1,3), (1,2,3), (2,0,3)]

mesh = bpy.data.meshes.new("Shell")
# Winding is counterclockwise from outside. Shared indices give adjacent sides a common edge.
mesh.from_pydata(vertices, [], faces)
obj = bpy.data.objects.new("Shell", mesh)
bpy.context.collection.objects.link(obj)
print("Vertices / faces:", len(mesh.vertices), len(mesh.polygons))

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/build_indexed_mesh.m3d")
