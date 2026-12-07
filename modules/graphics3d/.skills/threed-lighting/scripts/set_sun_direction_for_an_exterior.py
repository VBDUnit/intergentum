# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Read afternoon shadow direction on the pavilion while keeping the existing sky fill.
# run_python_file • packages="ThreeD" • inputs: source = readable path to street-pavilion.m3d (seed 3d/street-pavilion.m3d)
# Bind destination to a writable folder. Grant source r and destination w in paths.
import math
import bpy, m3d
m3d.load(source, replace=True)

sun = bpy.data.objects["Sun"]
entry = bpy.data.objects["Door"]
# The line from the sun node to the entrance defines a direction for the whole site.
# All incoming rays are parallel. Moving farther along that line gives the same light.
sun.constraints.new(type="TRACK_TO").target = entry
sun.data.energy = 3.0
sun.data.angle = math.radians(0.53)
sun.data.color = (1, 0.92, 0.8)
# W/m² sets direct light. The angular diameter controls the edge of a cast shadow.
# Start with the existing world for skylight and check the shaded side of the entrance.
print("Sun", sun.data.energy, "W/m², angular diameter", math.degrees(sun.data.angle), "degrees")

# Use render_scene on the saved Street camera. For an overcast comparison, lock the
# exposure on a separate control before reducing direct sun and adjusting the sky.
m3d.save(destination + "/set_sun_direction_for_an_exterior.m3d")
