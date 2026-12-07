# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Advanced — leave two parallel stiffening webs connected to a foot and upright.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

import cadquery as cq
bpy.context.scene.unit_settings.scale_length = 0.001
# Make a 40 × 32 × 4 mm base. Centre the sketch so dimensions can change about its datum.
base = cq.Workplane("XY").rect(40, 32).extrude(4)
datum = base.faces(">Z").workplane(centerOption="CenterOfMass")
# This U footprint joins two 3 mm webs to the 4 mm back wall in a single sketch.
# Keep the entire footprint inside the base and leave the middle open for access.
footprint = [(-16, -10), (-13, -10), (-13, 8), (13, 8),
             (13, -10), (16, -10), (16, 12), (-16, 12)]
part = datum.polyline(footprint).close().extrude(18)
# The finished solid should contain the base, back wall and both webs exactly once.
expected = 40 * 32 * 4 + (32 * 4 + 2 * 3 * 18) * 18
volume = part.val().Volume()
print("Support volume in mm³", volume, "expected", expected)
assert abs(volume - expected) < 0.01, "Inspect the webs and their joint with the base."

# Save a new revision so the input remains available.
m3d.save(destination + "/advanced_twin_rib_support.m3d")
