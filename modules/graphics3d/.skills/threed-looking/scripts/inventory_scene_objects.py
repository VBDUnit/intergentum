# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Read names and types. Use the actual names in later edits.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

# Rooms and imported assemblies can be large. Keep the report bounded.
objects = list(bpy.context.scene.objects)
print("Objects:", len(objects))
for obj in objects[:32]:
    print(obj.name, obj.type)
