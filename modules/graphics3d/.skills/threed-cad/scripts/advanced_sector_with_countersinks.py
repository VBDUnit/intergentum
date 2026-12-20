# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Advanced — revolve a 120-degree ring sector and drill two seated through holes.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

import math
import cadquery as cq
bpy.context.scene.unit_settings.scale_length = 0.001
# In an axial section the first coordinate is the part radius and the second is height.
profile = [(20, 0), (40, 0), (40, 8), (20, 8)]
part = cq.Workplane("XZ").polyline(profile).close().revolve(120, (0, 0), (0, 1))
# Project the rotation axis onto the upper face to keep a stable polar datum.
top = part.faces(">Z").workplane(origin=(0, 0, 0))
# Positive rotation about +Z starts at +X. Keep both seats inside the 0–120° sweep.
centres = [(30 * math.cos(math.radians(a)), 30 * math.sin(math.radians(a))) for a in (30, 90)]
# Ø8 over Ø4 with a 90° cone cuts 2 mm axially; 6 mm of cylindrical wall remains.
part = top.pushPoints(centres).cskHole(4, 8, 90)
# Count the conical seats in the solid before assigning the next feature to a face.
seats = part.faces("%CONE").size()
print("Countersink seats", seats)
assert seats == len(centres), "Inspect the top datum and both hole centres."

# Save a new revision so the input remains available.
m3d.save(destination + "/advanced_sector_with_countersinks.m3d")
