# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Double distance and panel size while preserving incident light on the subject.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject, key = bpy.data.objects["Subject"], bpy.data.objects["Key"]
factor = 2
# Scale about the subject, not the world origin, to preserve direction and angular size.
key.location = subject.location + (key.location-subject.location)*factor
key.data.size *= factor
key.data.size_y *= factor
key.data.energy *= factor*factor
print("Panel width / power:", key.data.size, key.data.energy)

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/size_area_key_by_distance.m3d")
