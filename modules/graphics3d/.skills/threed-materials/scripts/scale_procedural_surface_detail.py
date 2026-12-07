# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Set the count of checker repeats in generated coordinates; inspect the apparent feature size.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

obj = bpy.data.objects["Subject"]
finish = bpy.data.materials.new("Scale study")
finish.use_nodes = True
tree = finish.node_tree
bsdf = tree.nodes.get("Principled BSDF")
checker = tree.nodes.new("ShaderNodeTexChecker")
# Scale is a frequency: increasing it reduces feature size. Use coloured tints with distinct values.
checker.inputs["Scale"].default_value = 6
checker.inputs["Color1"].default_value = (0.08,0.17,0.19,1)
checker.inputs["Color2"].default_value = (0.38,0.55,0.48,1)
tree.links.new(checker.outputs["Color"],bsdf.inputs["Base Color"])
obj.active_material = finish

# Read back the shader on the assigned object. A disconnected checker has no visible effect.
assigned = obj.active_material.node_tree.nodes.get("Principled BSDF")
linked = assigned.inputs["Base Color"].is_linked
print(obj.name, "checker drives base colour", linked)
assert linked, "Inspect the shader link before tuning the checker scale."
m3d.save(destination + "/scale_procedural_surface_detail.m3d")
