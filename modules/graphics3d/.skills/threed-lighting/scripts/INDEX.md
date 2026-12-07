<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Runnable threed-lighting examples

Check the directed source against the surface it should reach. The fill and gallery scripts print an `analyze_model` call for the saved revision. Load `threed-looking` and read the named lamp's angle, emitting side or spot coverage. For an indirect source select its intended bounce surface. For SUN inspect the cast shadow. Check the visible change in a small shaded frame from the delivery camera. Save a manual-exposure control before comparing powers and keep the renderer and tone mapping fixed.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [fill_a_shadow_without_flattening.py](fill_a_shadow_without_flattening.py) — Add a broad, weak camera-side fill. Look for detail in the contact-side shadow.
- [light_a_warm_room_with_cool_window.py](light_a_warm_room_with_cool_window.py) — Compare a warm practical with daylight from the other side of a tabletop.
- [separate_a_dark_subject_with_rim.py](separate_a_dark_subject_with_rim.py) — Lift the silhouette on the right with a narrow edge light; retain the shadow side.
- [shape_a_metal_highlight.py](shape_a_metal_highlight.py) — Turn a broad panel into a long reflection on metal. Compare the same camera.
- [size_area_key_by_distance.py](size_area_key_by_distance.py) — Double distance and panel size while preserving incident light on the subject.
- [light_a_room_scale_window.py](light_a_room_scale_window.py) — Reuse the Window in the seeded `3d/gallery.m3d`, calculate size and watts from its throw, and inspect Gallery.
- [set_sun_direction_for_an_exterior.py](set_sun_direction_for_an_exterior.py) — Reuse the directional Sun and sky in `3d/street-pavilion.m3d`. Inspect the entrance shadows from Street.

## Visual comparison

![Rendered examples](../assets/comparison.png)

Compare the outline of the key reflection and the brightness on the shadow side. The last panel keeps the angular size and approximately the brightness of the first.

In reading order, the corresponding scripts are [prepare_studio_render_scene](../../threed-rendering/scripts/prepare_studio_render_scene.py), [shape_a_metal_highlight](shape_a_metal_highlight.py), [fill_a_shadow_without_flattening](fill_a_shadow_without_flattening.py), [light_a_warm_room_with_cool_window](light_a_warm_room_with_cool_window.py), [separate_a_dark_subject_with_rim](separate_a_dark_subject_with_rim.py), [size_area_key_by_distance](size_area_key_by_distance.py).

For the comparison below, run [choose_three_quarter_view.py](../../threed-camera/scripts/choose_three_quarter_view.py) on the seeded `3d/teapot_studio.m3d`. Use that saved revision as the input to [separate_a_dark_subject_with_rim.py](separate_a_dark_subject_with_rim.py). Render Hero in both versions.

![Teapot with the studio key, then with the added rim panel](../assets/teapot-rim.png)

The added panel picks up the right edge of the lid and body. It also lights the floor behind the spout. If that patch draws more attention than the silhouette, narrow or redirect the rim and recheck this camera.

## Studio studies

Compare key position, shadow and colour in the radio studio.

- [key-position.jpg](../assets/key-position.jpg)
- [night-radio.jpg](../assets/night-radio.jpg)
- [radio-flat.m3d](../examples/radio-flat.m3d)
- [radio-hero.m3d](../examples/radio-hero.m3d)
- [radio-night.m3d](../examples/radio-night.m3d)
