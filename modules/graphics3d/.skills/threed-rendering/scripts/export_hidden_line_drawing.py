# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Save a vector workshop drawing with occluded edges removed.
# run_python_file • packages="ThreeD" • inputs: source = readable path to extrude_dimensioned_profile.m3d (or your compatible scene)
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
m3d.load(source, replace=True)

# A small CAD revision supplies straight boundaries; an isometric projection reveals stock thickness.
m3d.svg(view="iso", size=(240, 160), edges="feature", hidden_line=True,
        path=destination + "/export_hidden_line_drawing.svg")
