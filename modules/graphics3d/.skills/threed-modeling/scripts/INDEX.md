<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Runnable threed-modeling examples

A single primitive can be placed with its creation tool. For a regular pattern, keep spacing, count and orientation together in the script.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. The plate comes from `threed-cad/scripts/extrude_dimensioned_profile.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [add_parts_to_existing_assembly.py](add_parts_to_existing_assembly.py) — Add two locating feet to the sides of the subject using one shared finish.
- [assemble_repeating_bays.py](assemble_repeating_bays.py) — Set out three bays with equal pitch, shared post thickness and level lintels.
- [build_indexed_mesh.py](build_indexed_mesh.py) — Build an indexed tetrahedron; expect four triangular faces and positive signed volume.
- [notch_a_mesh_sector.py](notch_a_mesh_sector.py) — Set a live primitive to a 90° sector and subtract a cutter. Measure the removed volume and check that a ray clears the notch while its neighbour hits solid material.
- [dress_a_small_stage.py](dress_a_small_stage.py) — Frame the studio subject with a low plinth and an offset backdrop; compare Hero.
- [shape_tapered_housing.py](shape_tapered_housing.py) — Build a tapered housing with a waist and flared foot. Check the side silhouette.

## Visual comparison

![Rendered examples](../assets/comparison.png)

Inspect face winding, the taper, repeated bay spacing, the receiving floor and the added assembly part.

In reading order, the corresponding scripts are [build_indexed_mesh](build_indexed_mesh.py), [shape_tapered_housing](shape_tapered_housing.py), [assemble_repeating_bays](assemble_repeating_bays.py), [dress_a_small_stage](dress_a_small_stage.py), [add_parts_to_existing_assembly](add_parts_to_existing_assembly.py).

## Raised lettering

[extrude_editable_cyrillic_lettering.py](extrude_editable_cyrillic_lettering.py) creates an editable FONT object. Check the counters and both dots of Ё from above, then inspect the 3 mm extrusion at an angle.

- [load_font_file_with_fallback.py](load_font_file_with_fallback.py) — apply a specific font file to the saved inscription; fall back to bundled serif if loading fails.
- [select_installed_font_family.py](select_installed_font_family.py) — look up an installed family by name and fall back to bundled sans.

![The same Cyrillic inscription from above and at an angle](../assets/raised-lettering.png)

## Studio studies

Compare the blockout and corrected proportions of a radio.

- [blockout.jpg](../assets/blockout.jpg)
- [radio-block.m3d](../examples/radio-block.m3d)
- [radio-correct.m3d](../examples/radio-correct.m3d)
