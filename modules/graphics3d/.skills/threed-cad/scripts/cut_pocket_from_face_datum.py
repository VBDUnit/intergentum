# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Cut a blind rectangular pocket; the remaining floor should be 3 units thick.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.scale_length = 0.001  # Millimetre stock dimensions.

import cadquery as cq
plate = cq.Workplane("XY").rect(38, 28).extrude(8)
# The outer face normal points OUT of the stock. A negative blind depth goes into it.
datum = plate.faces(">Z").workplane(centerOption="CenterOfMass")
pocket = datum.rect(22, 14).cutBlind(-5)
# For a blind pocket the missing volume gives its mean depth across the footprint.
solid_volume = pocket.val().Volume()
floor = 8 - (38 * 28 * 8 - solid_volume) / (22 * 14)
print("Remaining pocket floor in mm", floor)
assert abs(floor - 3) < 0.001, "Inspect pocket depth and its datum."
m3d.save(destination + "/cut_pocket_from_face_datum.m3d")
