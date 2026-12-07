# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Extrude an editable symmetric plate. Verify a 30 × 20 × 6 bounding box.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

import cadquery as cq
# Dimensions are in model units; this fixture represents millimetres.
bpy.context.scene.unit_settings.scale_length = 0.001
width, height, thickness = 30, 20, 6
# A centred sketch gives later features a useful symmetric datum.
plate = cq.Workplane("XY").rect(width, height).extrude(thickness)
# Measure the built solid before using its top face as a datum for the next feature.
bounds = plate.val().BoundingBox()
size = (bounds.xlen, bounds.ylen, bounds.zlen)
print("Built plate in mm", size)
assert max([abs(a - b) for a, b in zip(size, (width, height, thickness))]) < 0.001, "Check plate dimensions."
m3d.save(destination + "/extrude_dimensioned_profile.m3d")
print(m3d.report(max_bytes=800))
