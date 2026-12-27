# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Choose installed lettering by family when the task allows a substitute.
# run_python_file • packages="ThreeD" • inputs: source = readable path to extrude_editable_cyrillic_lettering.m3d (or your scene with a FONT object named Raised lettering)
# Bind destination to a writable folder. Only the scene and output need workspace paths.
import bpy, m3d
m3d.load(source, replace=True)
label = bpy.data.objects["Raised lettering"]

# Use the family name printed by the type designer. File loading is the adjacent
# example when a precise face must be carried over to a different machine.
try:
    face = bpy.data.fonts["DejaVu Sans"]
except ValueError as error:
    publish_result("Installed family unavailable:", error)
    face = bpy.data.fonts["sans"]  # Bundled Noto Sans. "serif" gives STIX Two Text.

label.data.font = face
publish_result("Applied font:", face.name)
m3d.save(destination + "/select_installed_font_family.m3d")
