# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Read the handle opening and the lid by changing only the azimuth.
# run_python_file • packages="ThreeD" • inputs: source = readable path to teapot_studio.m3d (or your compatible scene)
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
m3d.load(source, replace=True)

import math
from mathutils import Vector
hero = bpy.data.objects["Hero"]
# The teapot is grounded at its base. Aim above the origin at the middle of its body.
subject = bpy.data.objects["Subject"]
unit = bpy.context.scene.unit_settings.scale_length
target_point = subject.matrix_world @ Vector((0, 0, 0.025 / unit))
bpy.ops.object.empty_add(location=target_point.to_tuple())
pivot = bpy.context.object
pivot.name = "Camera orbit"
radius = 0.29 / unit
elevation = math.radians(18)
# Both cameras use the same height, target, distance, lens, light and materials.
for name, degrees in [("EndOn", 0), ("Hero", -65)]:
    if name == "Hero":
        camera = hero
    else:
        bpy.ops.object.camera_add()
        camera = bpy.context.object
        camera.name = name
    azimuth = math.radians(degrees)
    direction = Vector((math.cos(elevation)*math.cos(azimuth), math.cos(elevation)*math.sin(azimuth), math.sin(elevation)))
    # The orbit has world-aligned axes and unit scale. Both offsets use that same frame.
    camera.parent = pivot
    camera.location = direction * radius
    camera.constraints.new(type="TRACK_TO").target = pivot
    camera.data.lens = 45
    camera.data.clip_start = 0.001
bpy.context.scene.camera = hero

# Inspect both named views of this version at the same aspect. Check where the handle
# opening is visible and whether the lid overlaps it before adopting one viewpoint.
m3d.save(destination + "/choose_three_quarter_view.m3d")
