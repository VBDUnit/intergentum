# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Shift the principal point to leave space beside the subject. Inspect its screen position.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

subject, hero = bpy.data.objects["Subject"], bpy.data.objects["Hero"]

# A shift in the lens changes framing without rotating the camera or altering convergence.
desired_fraction = 1/3
hero.data.shift_x = 0.5-desired_fraction
# Try 0.382 for the golden section; keep the side with contextual detail open.

# Check the centre of the marked subject in Hero at the delivery aspect. Lens shift
# and visible subject position can differ if the subject was off-axis to begin with.
m3d.save(destination + "/place_subject_on_thirds.m3d")
