# Runnable threed-rendering examples

Use `frame_objects` to fit the subject. Save linked studio edits in a short ThreeD script, then call `render_scene` separately with the saved scene and e.g. `camera="Hero,Top"` for both frames.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. The plate comes from `threed-cad/scripts/extrude_dimensioned_profile.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [export_hidden_line_drawing.py](export_hidden_line_drawing.py) — Export an isometric CAD plate to a hidden-line SVG.
- [prepare_repeatable_render_pair.py](prepare_repeatable_render_pair.py) — Save a fixed camera and seed for one-variable comparisons.
- [prepare_studio_render_scene.py](prepare_studio_render_scene.py) — Build the editable sphere, ground, Hero camera and area lights used by the studio exercises.
- [preview_scene_lighting.py](preview_scene_lighting.py) — Write a small shaded PNG with the delivery camera and lamps.
- [proof_material_assignments.py](proof_material_assignments.py) — Write a flat material-ID proof from the same camera. Check the boundary of each assignment.

![Shaded preview and material-ID proof of the same view](../assets/comparison.png)

Left shows studio lighting. Right identifies the assigned surfaces, independent of the light. For constructing finishes load `threed-materials`.

For the studio fixture example, bind `destination` to a writable folder. The script saves
`prepare_studio_render_scene.m3d` inside it. With `destination=out`, the next call is
`render_scene(scene="out/prepare_studio_render_scene.m3d", camera="Hero", engine="EEVEE")`.
When rendering an existing subject, start from its verified scene and reuse only the setup you need.

## Studio studies

Compare a radio overview and detail at delivery scale.

- [output-scale.jpg](../assets/output-scale.jpg)
- [overview-and-detail.jpg](../assets/overview-and-detail.jpg)
- [radio-detail.m3d](../examples/radio-detail.m3d)
- [radio-hero.m3d](../examples/radio-hero.m3d)
