# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Create a diagnostic revision illuminated only by Key among the scene lamps.
# run_python_file • packages="ThreeD" • inputs: source = readable path to fill_a_shadow_without_flattening.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

# Preserve the camera, environment and materials. Disable other lamps only in the saved copy.
for obj in bpy.context.scene.objects:
    if obj.type == "LIGHT" and obj.name != "Key":
        obj.data.energy = 0
print("Key watts:",bpy.data.objects["Key"].data.energy)
# Compare against the source from Hero using get_viewport_screenshot(markup=false,hardware=false).

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/isolate_key_for_test_frame.m3d")
