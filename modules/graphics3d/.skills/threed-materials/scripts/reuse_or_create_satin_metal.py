# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Apply a named satin finish to the subject. Compare the width of the key reflection.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

obj = bpy.data.objects["Subject"]
finish = bpy.data.materials.get("Brushed satin")
if finish is None:
    finish = bpy.data.materials.new("Brushed satin")
    finish.use_nodes = True
    bsdf = finish.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (0.43,0.32,0.22,1)
    bsdf.inputs["Metallic"].default_value = 0.92
    bsdf.inputs["Roughness"].default_value = 0.34
obj.active_material = finish

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/reuse_or_create_satin_metal.m3d")
