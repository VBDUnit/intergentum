# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Compare local lamp power at its distance from the subject; preserve scene units.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject = bpy.data.objects["Subject"]
unit = bpy.context.scene.unit_settings.scale_length
for lamp in bpy.context.scene.objects:
    if lamp.type == "LIGHT":
        if lamp.data.type == "SUN":
            print(lamp.name,lamp.data.energy,"W/m2")
        else:
            metres = (lamp.location-subject.location).length*unit
            print(lamp.name,lamp.data.energy,"W at",metres,"m")
