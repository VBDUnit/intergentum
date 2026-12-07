<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Runnable threed-camera examples

Check the saved camera pose and lens. Compare candidate frames at the same aspect ratio and use a named camera for the render.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. The plate comes from `threed-cad/scripts/extrude_dimensioned_profile.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [choose_three_quarter_view.py](choose_three_quarter_view.py) — Bind `source` to `3d/teapot_studio.m3d` from the seeded workspace. Render EndOn and Hero to see how azimuth separates the spout and handle.
- [compare_ortho_and_perspective.py](compare_ortho_and_perspective.py) — Add an orthographic comparison camera at the Hero pose. Request both named cameras.
- [frame_subject_without_floor.py](frame_subject_without_floor.py) — Fit the lens to the round subject from the existing camera position, with room around its silhouette.
- [place_subject_on_thirds.py](place_subject_on_thirds.py) — Shift the principal point to leave space beside the subject. Inspect its screen position.
- [use_leading_lines_in_a_set.py](use_leading_lines_in_a_set.py) — Aim two thin stage rails toward the subject. Check the rails from the saved Hero camera.

## Visual comparison

![Rendered examples](../assets/comparison.png)

Compare the margin around the subject, its position against the frame edges and the projected directions of lines. The last frame uses the Technical orthographic camera.

In reading order, the corresponding scripts are [prepare_studio_render_scene](../../threed-rendering/scripts/prepare_studio_render_scene.py), [frame_subject_without_floor](frame_subject_without_floor.py), [choose_three_quarter_view](choose_three_quarter_view.py), [place_subject_on_thirds](place_subject_on_thirds.py), [use_leading_lines_in_a_set](use_leading_lines_in_a_set.py), [compare_ortho_and_perspective](compare_ortho_and_perspective.py).

![End-on and three-quarter images of the same Utah teapot](../assets/teapot-azimuth.png)

Left is EndOn. Right is Hero, turned 65° in azimuth. Compare the handle opening and the spout against the background. Elevation, aim point, focal length, distance, material and lights stay fixed.

## Studio studies

Compare the pavilion entrance across framing choices and the silhouette of the casting across angles.

- [shape-and-view.jpg](../assets/shape-and-view.jpg)
- [casting-flank.m3d](../examples/casting-flank.m3d)
- [casting-narrow.m3d](../examples/casting-narrow.m3d)
- [casting-open.m3d](../examples/casting-open.m3d)
- [entrance-thirds.jpg](../assets/entrance-thirds.jpg)
- [pavilion-views.jpg](../assets/pavilion-views.jpg)
- [pavilion-editorial.m3d](../examples/pavilion-editorial.m3d)
- [pavilion-elevation.m3d](../examples/pavilion-elevation.m3d)
- [pavilion-street.m3d](../examples/pavilion-street.m3d)
