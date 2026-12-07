# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Create a diagnostic revision illuminated only by Key among the scene lamps.
# run_python_file • packages="ThreeD" • inputs: source = readable path to fill_a_shadow_without_flattening.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

# The source may have auto exposure on. Make both test frames from the same manual
# gain so the meter cannot brighten the key-only variant and conceal the fill.
key = bpy.data.objects["Key"]
bpy.context.scene.view_settings.auto_exposure = False
m3d.save(destination + "/isolate_key_baseline.m3d")
# Preserve camera, environment, material and key power. Only mute the other lamps.
for obj in bpy.context.scene.objects:
    if obj.type == "LIGHT" and obj.name != "Key":
        obj.data.energy = 0
print("Key watts:", key.data.energy)
# Compare the two saved revisions from Hero with the same renderer and crop.

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/isolate_key_for_test_frame.m3d")
