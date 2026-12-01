# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Read the body stack and size before deciding which feature to edit.
# run_python_file • packages="ThreeD" • inputs: source = readable path to extrude_dimensioned_profile.m3d (or a CAD part named part)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

target = "part"
print(m3d.stack(target))
print(m3d.text(target, faces=False))
