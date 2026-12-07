# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Locate a subject with the evaluated camera, including live tracking and parent transforms.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject, hero = bpy.data.objects["Subject"], bpy.data.objects["Hero"]

# Use the evaluated camera for the mechanical check. A tracked camera can aim
# somewhere different from the Euler rotation stored on its object.
bpy.context.scene.camera = hero
print("Camera", hero.name, "clip interval", hero.data.clip_start, hero.data.clip_end)
print("Subject world origin", subject.matrix_world.to_translation().to_tuple())
for item in m3d.check_findings():
    if item["code"] == "OFF_FRAME" and subject.name in [ref["node"] for ref in item["objects"]]:
        print(item["text"])
# For signed depth and clipping of the full bounds at the delivery aspect, use
# analyze_model(scene=source, camera="Hero", object_name="Subject", resolution_x=…, resolution_y=…).
# A bound can be in frame and occluded. OBJECT markup measures its visible pixels.
