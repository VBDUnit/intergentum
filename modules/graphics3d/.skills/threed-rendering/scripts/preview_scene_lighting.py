# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Write a small scene-lit PNG when a downstream script needs the pixels.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your compatible scene)
# Bind destination to a writable workspace folder in inputs; give source read access when supplied.
import bpy, m3d
m3d.load(source, replace=True)

# For visual inspection use get_viewport_screenshot. For delivery use render_scene on the saved camera.
# This file-based check uses the delivery camera and lamps at thumbnail size.
m3d.render(renderer="projection", camera="Hero", size=(144, 96), mode="shaded",
           path=destination + "/preview_scene_lighting.png")
