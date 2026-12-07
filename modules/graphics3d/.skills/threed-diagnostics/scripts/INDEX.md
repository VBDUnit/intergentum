<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Runnable threed-diagnostics examples

For a missing subject, use `analyze_model` from `threed-looking` with the subject and camera before changing the scene.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The key-isolation example starts from the lit copy produced by threed-lighting/scripts/fill_a_shadow_without_flattening.py. The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. The plate comes from `threed-cad/scripts/extrude_dimensioned_profile.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [check_ground_contact.py](check_ground_contact.py) — Measure the vertical gap at a horizontal supporting plane. A positive gap means separation.
- [compare_scene_revisions.py](compare_scene_revisions.py) — Compare a named lamp in two supplied revisions under the same camera.
- [inspect_light_power_and_distance.py](inspect_light_power_and_distance.py) — Compare local lamp power at its distance from the subject; preserve scene units.
- [isolate_key_for_test_frame.py](isolate_key_for_test_frame.py) — Save a manual-exposure control and a matching key-only revision. Compare their shadows with the same renderer.
- [locate_subject_in_camera_frame.py](locate_subject_in_camera_frame.py) — Read world position and camera clip settings. Check the evaluated camera for OFF_FRAME findings. Use analyze_model for signed depth and whole-object coverage.

## Visual comparison

![Rendered examples](../assets/comparison.png)

Left shows key with fill. The middle shows the same setup with only the key contributing lamp power. The right uses the narrow key from shape_a_metal_highlight for the revision comparison.

In reading order, the corresponding scripts are [fill_a_shadow_without_flattening](../../threed-lighting/scripts/fill_a_shadow_without_flattening.py), [isolate_key_for_test_frame](isolate_key_for_test_frame.py), [compare_scene_revisions](compare_scene_revisions.py).
