# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# example code
# Make a quarter-ring with an open notch on one radial edge. Dimensions are scene units.
# run_python_file • packages="ThreeD" • starts a new fixture
# Bind destination to a writable folder in inputs and grant that folder w in paths.
import math
import bpy, m3d, trimesh
bpy.ops.wm.read_factory_settings(use_empty=True)

# Both facades see the same object. bpy edits the generator and trimesh measures its mesh.
inner, outer, thickness = 2, 5, 2
blank = trimesh.creation.annulus(r_min=inner, r_max=outer, height=thickness, sections=24)
part = bpy.data.objects[blank.metadata["name"]]
part.name = "Notched sector"
part.m3d_params.set(sector=90)  # Degrees, from +X towards +Y about Blender Z.
before = blank.volume
ideal = math.pi * (outer**2 - inner**2) * thickness / 4
assert blank.is_volume and abs(before - ideal) < 0.002 * ideal, "Check the sector angle, axes and caps."

# The cutter straddles the y=0 edge and clears both ends along Z.
width, depth = 0.8, 0.6
centre_x = (inner + outer) / 2
bpy.ops.mesh.primitive_cube_add(size=1, location=(centre_x, 0, 0))
cutter = bpy.context.object
cutter.dimensions = (width, 2 * depth, 1.5 * thickness)
cut = part.modifiers.new(name="Edge notch", type="BOOLEAN")
cut.operation, cut.object = "DIFFERENCE", cutter
bpy.context.view_layer.objects.active = part
bpy.ops.object.modifier_apply(modifier=cut.name)
bpy.data.objects.remove(cutter, do_unlink=True)  # This modifier keeps the original cutter.

# A missed cutter can produce a valid-looking object. Check material loss and where it came from.
removed = before - blank.volume
expected = width * depth * thickness
origins = [[centre_x, y, thickness] for y in (depth / 2, depth * 1.5)]
hits = blank.ray.intersects_any(origins, [[0, 0, -1], [0, 0, -1]])
solid = blank.is_volume
print("Removed", removed, "expected", expected, "solid", solid, "hits in notch and beside it", hits)
assert solid and abs(removed - expected) < expected * 0.001 and hits == [False, True], "Inspect the cut before continuing."
m3d.save(destination + "/notch_a_mesh_sector.m3d")
