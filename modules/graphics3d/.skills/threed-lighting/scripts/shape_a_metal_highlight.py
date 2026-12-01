# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Turn a broad panel into a long reflection on metal. Compare the same camera.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

key = bpy.data.objects["Key"]
# Set RECTANGLE first; a square ignores the independent second dimension.
key.data.shape = "RECTANGLE"
key.data.size = 0.024
key.data.size_y = 0.135
# Keep the world subdued. The dark region beside the strip describes curvature.
key.data.energy = 0.9
print(key.name, key.data.size, key.data.size_y)

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/shape_a_metal_highlight.m3d")
