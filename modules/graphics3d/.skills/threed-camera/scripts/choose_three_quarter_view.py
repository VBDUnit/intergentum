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
target = Vector((0, 0, 0.025))
radius = 0.29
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
    camera.location = target + direction * radius
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.lens = 45
    camera.data.clip_start = 0.001
bpy.context.scene.camera = hero

# Save a new revision so the input remains available.
m3d.save(destination + "/choose_three_quarter_view.m3d")
