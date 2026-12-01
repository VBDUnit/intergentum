# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Add two locating feet to the sides of the subject using one shared finish.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
finish = bpy.data.materials.get("Feet finish")
if finish is None:
    finish = bpy.data.materials.new("Feet finish")
    finish.diffuse_color = (0.12,0.15,0.18,1)
# Positions use the subject diameter as the reference dimension.
radius = subject.dimensions.x/2
for sign in [-1,1]:
    bpy.ops.mesh.primitive_uv_sphere_add(radius=radius/3, location=(sign*radius,0,radius/3))
    foot = bpy.context.object
    foot.name = "Foot" + str(sign)
    foot.active_material = finish

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/add_parts_to_existing_assembly.m3d")
