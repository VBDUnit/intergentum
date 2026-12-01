# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Turn a stepped collar from one radial section. Inspect the bore through its axis.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.scale_length = 0.001  # Millimetre stock dimensions.

import cadquery as cq
# Horizontal distance from the local vertical axis is radius. Leave a 4-unit bore radius.
section = [(4, 0), (12, 0), (12, 3), (8, 3), (8, 10), (4, 10)]
profile = cq.Workplane("XZ").polyline(section).close()
collar = profile.revolve(360, (0, 0), (0, 1))
print(collar.history())

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/revolve_stepped_section.m3d")
