# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Build a tapered housing with a waist and flared foot. Check the side silhouette.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

sections = [(0,1.2),(0.15,1.2),(0.3,1),(1.6,0.82)]

# Square sections share their index order. Connect like corners to avoid a twist.
vertices = [(x*r,y*r,z) for z,r in sections for x,y in [(-1,-1),(1,-1),(1,1),(-1,1)]]
faces = [(3,2,1,0)]
for ring in range(len(sections)-1):
    for i in range(4):
        a = ring*4+i
        b = ring*4+(i+1)%4
        faces.append((a,b,b+4,a+4))
last = (len(sections)-1)*4
faces.append((last,last+1,last+2,last+3))

mesh = bpy.data.meshes.new("Shell")
# Winding is counterclockwise from outside. Shared indices give adjacent sides a common edge.
mesh.from_pydata(vertices, [], faces)
obj = bpy.data.objects.new("Shell", mesh)
bpy.context.collection.objects.link(obj)
# Measure the built top and bottom widths. A face count would also pass for a straight-sided box.
points = [v.co for v in mesh.vertices]
widths = []
for z in (min([p.z for p in points]), max([p.z for p in points])):
    xs = [p.x for p in points if abs(p.z - z) < 0.00001]
    widths.append(max(xs) - min(xs))
print("Base and top widths", widths)
assert abs(widths[0] - 2*sections[0][1]) < 0.0001 and abs(widths[1] - 2*sections[-1][1]) < 0.0001, "Inspect the end rings."

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/shape_tapered_housing.m3d")
