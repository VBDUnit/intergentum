# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Fix camera, exposure and stochastic sequence before a one-variable A/B test.
# run_python_file • packages="ThreeD" • inputs: source = readable path to prepare_studio_render_scene.m3d (or your scene with the named subjects)
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
# Each run starts fresh. Restore the chosen revision before touching anything.
m3d.load(source, replace=True)

hero = bpy.data.objects["Hero"]

# Choose a usable control EV once. Both A and B inherit this saved manual gain.
# For an automatic delivery, resume from the source or restore its exposure mode.
view = bpy.context.scene.view_settings
view.auto_exposure = False
bpy.context.scene.camera = hero
bpy.context.scene.cycles.seed = 73
# The bpy seed belongs to this interpreter. Pass it explicitly to each final tool call.
# Run render_scene(engine="CYCLES",camera="Hero",samples=1,seed=73) on each revision with identical size.
# Render A from this revision, then derive B from it and change one lighting or surface parameter.
print("Compare", hero.name, "manual compensation", view.exposure, "stops, seed", bpy.context.scene.cycles.seed)

# Keep the input revision available for comparison or recovery.
m3d.save(destination + "/prepare_repeatable_render_pair.m3d")
