# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Write a small scene-lit scanline PNG before the final render.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your compatible scene)
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
m3d.load(source, replace=True)

# Use the delivery camera and lamps. A short side of 96 px keeps the proof cheap.
m3d.render(renderer="projection", camera="Hero", size=(144, 96), mode="shaded",
           path=destination + "/preview_scene_lighting.png")
