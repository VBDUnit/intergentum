# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Add two locating feet to the sides of the subject using one shared finish.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
from mathutils import Vector
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
finish = bpy.data.materials.get("Feet finish")
if finish is None:
    finish = bpy.data.materials.new("Feet finish")
    finish.diffuse_color = (0.12,0.15,0.18,1)
# These feet belong to a round subject centred on its local origin. Work in that frame
# so moving, rotating or scaling the assembly also carries both feet.
radius = max([v.co.x for v in subject.data.vertices])
feet = []
foot_height = -radius + radius/3
for sign in [-1,1]:
    # Parenting preserves the local coordinates. Set them at creation to avoid
    # an extra scene check with the foot centred inside its parent.
    local_position = (sign * radius, 0, foot_height)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=radius/3, location=local_position)
    foot = bpy.context.object
    foot.name = "Foot" + str(sign)
    foot.parent = subject
    foot.active_material = finish
    feet.append(foot)

# Compare the midpoint and span in world space, including any parent transforms.
left, right = [foot.matrix_world.to_translation() for foot in feet]
pose = subject.matrix_world
datum = pose @ Vector((0, 0, foot_height))
half_span = (pose @ Vector((radius, 0, foot_height)) - datum).length
offset = ((left + right) / 2 - datum).length
span = (right - left).length
print("Foot span", span, "expected", 2 * half_span, "midpoint offset", offset)
assert half_span > 0 and max(offset, abs(span - 2*half_span)) < half_span * 0.0001, "Inspect the feet in the assembly frame."
m3d.save(destination + "/add_parts_to_existing_assembly.m3d")
