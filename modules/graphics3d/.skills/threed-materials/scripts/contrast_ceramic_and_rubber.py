# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Compare two dielectric surfaces under the same key; inspect highlight size and colour.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

for x,label,rgb,rough in [(-0.027,"Porcelain",(0.55,0.62,0.64,1),0.16),(0.027,"Rubber",(0.025,0.032,0.034,1),0.72)]:
    if x < 0:
        sample = bpy.data.objects["Subject"]
        sample.dimensions = (0.048, 0.048, 0.048)
        sample.location = (x, 0, 0.024)
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.024,location=(x,0,0.024))
        sample = bpy.context.object
    finish = bpy.data.materials.new(label)
    finish.use_nodes = True
    bsdf = finish.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = rgb
    bsdf.inputs["Roughness"].default_value = rough
    sample.active_material = finish
# Compare the two swatches in one frame at the same exposure.

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/contrast_ceramic_and_rubber.m3d")
