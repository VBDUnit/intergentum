# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Save a material-ID view to localise an unexpected finish.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your compatible scene)
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
m3d.load(source, replace=True)

# Material labels use technical colours. Compare assignments with a shaded shot at the same camera.
m3d.render(renderer="projection", camera="Hero", size=(144, 96), mode="materials",
           path=destination + "/proof_material_assignments.png")
