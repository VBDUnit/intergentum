# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Drill a symmetric pair in millimetres. Inspect the end face and both cylindrical walls.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.scale_length = 0.001  # Millimetre stock dimensions.

import cadquery as cq
# A fresh XY datum makes the local x direction explicit. For an existing part query get_object_info(face=...).
plate = cq.Workplane("XY").rect(36, 24).extrude(6)
top = plate.faces(">Z").workplane(centerOption="CenterOfMass")
# Give BOTH coordinates in the face basis; each centre leaves 8 mm to the nearest short edge.
plate = top.pushPoints([(-10, 0), (10, 0)]).hole(4)
print(plate.history())

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/place_holes_in_face_coordinates.m3d")
