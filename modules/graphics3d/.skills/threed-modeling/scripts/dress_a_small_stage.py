# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Frame the studio subject with a low plinth and an offset backdrop; compare Hero.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

# Lift the subject by the thickness of the plinth to preserve contact.
subject = bpy.data.objects["Subject"]
subject.location.z += 0.008
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0.004))
block = bpy.context.object
block.name = "Plinth"
block.dimensions = (0.085, 0.075, 0.008)
plinth_finish = bpy.data.materials.new("Plinth slate")
plinth_finish.diffuse_color = (0.08,0.12,0.15,1)
block.active_material = plinth_finish
# Check actual contact in a shared world frame before adding the backdrop.
subject_pose, plinth_pose = subject.matrix_world, block.matrix_world
bottom = min([(subject_pose @ v.co).z for v in subject.data.vertices])
top = max([(plinth_pose @ v.co).z for v in block.data.vertices])
print("Subject-to-plinth clearance", bottom - top)
assert abs(bottom - top) < 0.00001, "Restore the input and place the subject on the plinth."
# Keep the backdrop behind the subject so it cannot hide the silhouette.
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0.11, 0.075))
block = bpy.context.object
block.name = "Backdrop"
block.dimensions = (0.42, 0.01, 0.15)

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/dress_a_small_stage.m3d")
