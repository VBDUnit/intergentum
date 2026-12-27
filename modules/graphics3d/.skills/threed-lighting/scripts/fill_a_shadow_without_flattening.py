# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Add a broad, weak camera-side fill. Look for detail in the contact-side shadow.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
from mathutils import Vector
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
# Offsets and panel sizes below are in metres. The new lamp is at scene root.
unit = bpy.context.scene.unit_settings.scale_length
target = subject.matrix_world.to_translation()
position = target + Vector((0.08, -0.13, 0.06)) / unit
bpy.ops.object.light_add(type="AREA", location=position.to_tuple())
lamp = bpy.context.object
lamp.name = "Fill"
# Track the subject origin in world space, including its parent transform.
lamp.constraints.new(type="TRACK_TO").target = subject
lamp.data.size = 0.12 / unit
lamp.data.energy = 0.13
lamp.data.color = (1, 0.96, 0.9)

revision = destination + "/fill_a_shadow_without_flattening.m3d"
m3d.save(revision)
# Check the saved rig with threed-looking. A tracked lamp's stored Euler angles can differ
# from its evaluated direction. Read Fill's distance and angle to the subject in the report.
camera = bpy.context.scene.camera
if camera:
    publish_result(f"analyze_model(scene={revision!r}, camera={camera.name!r}, object_name={subject.name!r})")
# At fixed exposure compare the shadow side with the control. Foreground geometry can block a well-aimed fill.
