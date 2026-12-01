# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Compare a named lamp in two supplied revisions under the same camera.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

# Bind comparison to the readable path of shape_a_metal_highlight.m3d in inputs.
target = "Key"
def readings():
    key = bpy.data.objects[target]
    return (key.data.energy, key.data.size, key.data.size_y)
before = readings()
m3d.load(comparison,replace=True)
print("Power / panel width / height:",before,"->",readings())
