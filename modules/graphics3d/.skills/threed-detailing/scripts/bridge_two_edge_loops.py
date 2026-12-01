# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Join two offset square rings with four untwisted quads; keep the two ends open.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

# Keep the seam at the same corner and use matching winding on both rings.
vertices = [(x+offset,y,z) for z,offset in [(0,0),(2,0.5)] for x,y in [(-1,-1),(1,-1),(1,1),(-1,1)]]
faces = [(i,(i+1)%4,(i+1)%4+4,i+4) for i in range(4)]

mesh = bpy.data.meshes.new("Shell")
# Winding is counterclockwise from outside. Shared indices give adjacent sides a common edge.
mesh.from_pydata(vertices, [], faces)
obj = bpy.data.objects.new("Shell", mesh)
bpy.context.collection.objects.link(obj)
print("Vertices / faces:", len(mesh.vertices), len(mesh.polygons))

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/bridge_two_edge_loops.m3d")
