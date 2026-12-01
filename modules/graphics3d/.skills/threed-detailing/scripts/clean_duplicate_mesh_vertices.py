# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Weld a split seam on a two-triangle panel. Expect four vertices and two faces.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

vertices = [(0,0,0),(1,0,0),(1,1,0),(0,0,0),(1,1,0),(0,1,0)]
faces = [(0,1,2),(3,4,5)]

mesh = bpy.data.meshes.new("Shell")
# Winding is counterclockwise from outside. Shared indices give adjacent sides a common edge.
mesh.from_pydata(vertices, [], faces)
obj = bpy.data.objects.new("Shell", mesh)
bpy.context.collection.objects.link(obj)
print("Vertices / faces:", len(mesh.vertices), len(mesh.polygons))

bpy.context.view_layer.objects.active = obj
# Use a distance well below the smallest intended feature.
bpy.ops.mesh.remove_doubles(threshold=0.00001)
print("After weld:",len(obj.data.vertices),len(obj.data.polygons))

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/clean_duplicate_mesh_vertices.m3d")
