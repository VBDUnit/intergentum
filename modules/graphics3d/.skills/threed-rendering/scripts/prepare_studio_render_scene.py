# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Build a small neutral studio fixture. Render from Hero using render_scene.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable workspace folder in inputs; grant that folder w in paths.
import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)

# Work in metres. The three-centimetre radius sets the scale of the entire shot.
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.03, location=(0, 0, 0.03))
subject = bpy.context.object
subject.name = "Subject"
# Use a dim neutral studio surround so its stock reflections cannot compete with the actual key.
world = bpy.data.worlds.new("Studio")
world.color = (0.04, 0.045, 0.05)
bpy.context.scene.world = world
metal = bpy.data.materials.new("Satin")
metal.use_nodes = True
surface = metal.node_tree.nodes.get("Principled BSDF")
surface.inputs["Metallic"].default_value = 0.88
surface.inputs["Roughness"].default_value = 0.24
subject.active_material = metal
# Place the receiver exactly at the bottom of the sphere to anchor the contact shadow.
bpy.ops.mesh.primitive_plane_add(size=4)
floor = bpy.context.object
floor.name = "Ground"
ground = bpy.data.materials.new("Slate")
ground.diffuse_color = (0.055, 0.072, 0.095, 1)
floor.active_material = ground
# The studio aim stays fixed when a material study moves the sphere between samples.
bpy.ops.object.empty_add(location=subject.matrix_world.to_translation().to_tuple())
aim = bpy.context.object
aim.name = "Studio aim"
# Angle the panel across the shot so the reflection runs across the curved surface.
bpy.ops.object.light_add(type="AREA", location=(-0.09, -0.07, 0.15))
key = bpy.context.object
key.name = "Key"
key.constraints.new(type="TRACK_TO").target = aim
key.data.shape = "RECTANGLE"
key.data.size, key.data.size_y, key.data.energy = 0.09, 0.06, 0.9
# Aim the camera after positioning it. Store the active camera for the separate render tool.
bpy.ops.object.camera_add(location=(0.13, -0.195, 0.102))
hero = bpy.context.object
hero.name = "Hero"
hero.constraints.new(type="TRACK_TO").target = aim
hero.data.clip_start = 0.001
hero.data.lens = 50
bpy.context.scene.camera = hero

# Inspect the subject and key from Hero before building a more elaborate rig.
revision = destination + "/prepare_studio_render_scene.m3d"
m3d.save(revision)
publish_result(f'analyze_model(scene={revision!r}, camera={hero.name!r}, object_name={subject.name!r})')
