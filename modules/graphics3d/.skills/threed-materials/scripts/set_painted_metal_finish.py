# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Set the outer paint layer on a machined metal substrate.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your compatible scene)
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
paint = bpy.data.materials.new("Enamel")
paint.use_nodes = True
surface = paint.node_tree.nodes.get("Principled BSDF")
# The visible surface is a dielectric coating; retain the neutral specular reflection of paint.
surface.inputs["Metallic"].default_value = 0
surface.inputs["Base Color"].default_value = (0.025, 0.19, 0.14, 1)
surface.inputs["Roughness"].default_value = 0.22
subject.active_material = paint

# Inspect the shader actually bound to the visible surface before adjusting the studio.
assigned = subject.active_material
metallic = assigned.node_tree.nodes.get("Principled BSDF").inputs["Metallic"].default_value
print(subject.name, "coating", assigned.name, "metallic", metallic)
assert metallic == 0, "Inspect the assigned coating before adjusting the light."
m3d.save(destination + "/set_painted_metal_finish.m3d")
