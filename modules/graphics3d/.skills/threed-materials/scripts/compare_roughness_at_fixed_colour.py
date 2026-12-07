# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Compare roughness on two samples under one unchanged camera and key.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your compatible scene)
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
for x, roughness in [(-0.027, 0.13), (0.027, 0.52)]:
    if x < 0:
        sample = subject
        sample.dimensions = (0.044, 0.044, 0.044)
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.022)
        sample = bpy.context.object
    sample.location = (x, 0, 0.022)
    metal = bpy.data.materials.new("Nickel " + str(roughness))
    metal.use_nodes = True
    surface = metal.node_tree.nodes.get("Principled BSDF")
    # Keep both the conductor colour and scene illumination fixed; compare highlight width.
    surface.inputs["Base Color"].default_value = (0.52, 0.54, 0.56, 1)
    surface.inputs["Metallic"].default_value = 1
    surface.inputs["Roughness"].default_value = roughness
    sample.active_material = metal
    assigned = sample.active_material.node_tree.nodes.get("Principled BSDF")
    print(sample.name, sample.active_material.name, "roughness", assigned.inputs["Roughness"].default_value)

# In a small render_scene frame from Hero, compare the widths of the two reflected panels.
# Keep both swatches in the same frame so the exposure and source shape are shared.
m3d.save(destination + "/compare_roughness_at_fixed_colour.m3d")
