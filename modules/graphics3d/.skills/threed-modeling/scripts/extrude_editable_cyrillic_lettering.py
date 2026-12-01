# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Create editable raised text; inspect the counters, the two dots and the sidewalls.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

# Text remains a FONT object. Keep the string editable for spelling or font substitutions.
bpy.ops.object.text_add()
label = bpy.context.object
label.name = "Raised lettering"
label.data.body = "ОБЪЁМ"
label.data.size = 0.03
# Blender-compatible extrude is HALF the total depth: 0.0015 gives 3 mm.
label.data.extrude = 0.0015
print(label.type, label.data.body, label.data.extrude * 2)

# Save a new revision so the input remains available.
m3d.save(destination + "/extrude_editable_cyrillic_lettering.m3d")
