# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Build a bent square rail along three stations with a bevelled elbow.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

# At the elbow use the miter intersection so the outer and inner rail have constant width.
vertices = []
for cx,cy,nx,ny in [(0,0,0,1),(2,0,-1,1),(2,2,-1,0)]:
    for side,z in [(1,-0.1),(-1,-0.1),(-1,0.1),(1,0.1)]:
        vertices.append((cx+0.12*side*nx,cy+0.12*side*ny,z))
faces = [(0,1,2,3),(11,10,9,8)]
for ring in [0,4]:
    for j in range(4):
        a,b = ring+j,ring+(j+1)%4
        faces.append((b,a,a+4,b+4))

mesh = bpy.data.meshes.new("Shell")
# Winding is counterclockwise from outside. Shared indices give adjacent sides a common edge.
mesh.from_pydata(vertices, [], faces)
obj = bpy.data.objects.new("Shell", mesh)
bpy.context.collection.objects.link(obj)
print("Vertices / faces:", len(mesh.vertices), len(mesh.polygons))

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/sweep_profile_along_curve.m3d")
