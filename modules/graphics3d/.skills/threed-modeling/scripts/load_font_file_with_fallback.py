# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Apply a specific font file to existing lettering. Keep its placement, depth and text.
# run_python_file • packages="ThreeD" • inputs: source = readable path to extrude_editable_cyrillic_lettering.m3d (or your scene with a FONT object named Raised lettering)
# Bind font_path to the actual font FILE in inputs, and destination to your output folder.
# Linux example: font_path: /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf
# Windows example: font_path: C:\Windows\Fonts\arial.ttf (use the actual Windows folder).
# macOS example: font_path: /System/Library/Fonts/Helvetica.ttc
# The runtime already permits reading its system font directory. Pass only your workspace
# permissions in paths, e.g. /work/project rw if that is your actual workspace. For a font
# supplied in your workspace, give its source folder r and the output folder w.
import bpy, m3d
m3d.load(source, replace=True)
label = bpy.data.objects["Raised lettering"]

try:
    # A full filename selects this face even when several fonts share a family name.
    # For a TTC collection, load(font_path, index=1) selects its second face.
    face = bpy.data.fonts.load(font_path)
except ValueError as error:
    # Missing, unreadable or unsupported file. Both built-ins ship with micro3d:
    # serif is STIX Two Text; choose "sans" for Noto Sans. Neither needs a disk path.
    publish_result("Could not load the requested font:", error)
    face = bpy.data.fonts["serif"]

# One loaded face can be assigned to several labels. Its bytes travel with the saved M3D.
label.data.font = face
publish_result("Applied font:", label.data.font.name)
m3d.save(destination + "/load_font_file_with_fallback.m3d")
