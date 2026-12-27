# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Inspect a restored feature stack and choose a face for the next dedicated CAD edit.
# run_python_file • packages="ThreeD" • inputs: source = readable path to extrude_dimensioned_profile.m3d (or a CAD part named part)
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

target = "part"
# Verify the previous operations survived serialization before choosing the face.
print(m3d.stack(target))
for face in m3d.faces(target):
    if "extrude.end" in face["tags"]:
        publish_result("get_object_info: scene=<source attachment>, object_name=", target, "face=", face["name"])
# Query that basis, then pass the SAME source and face to cad_hole with verified local centres.
