# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Find planar candidates and their generating operations for a face-specific edit.
# run_python_file • packages="ThreeD" • inputs: source = readable path to extrude_dimensioned_profile.m3d (or a CAD part named part)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

target = "part"
for face in m3d.faces(target):
    # Feature tags distinguish an extrusion end from a wall of the same colour.
    if face["surface"] == "plane":
        print(face["name"], face["tags"])
