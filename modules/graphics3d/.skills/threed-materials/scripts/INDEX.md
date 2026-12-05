# Runnable threed-materials examples

Use the material tool for a single supported assignment or a short saved script for linked finish edits. Inspect the object in a lit view and check its material ID.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

Create the sphere studio once with [prepare_studio_render_scene.py](../../threed-rendering/scripts/prepare_studio_render_scene.py) from `threed-rendering`, or supply a scene with the objects named in the chosen script. Keep the same studio revision for controlled comparisons.

- [compare_roughness_at_fixed_colour.py](compare_roughness_at_fixed_colour.py) — Hold conductor colour and lighting fixed and compare two roughness values.
- [contrast_ceramic_and_rubber.py](contrast_ceramic_and_rubber.py) — Compare two dielectrics in the same studio.
- [reuse_or_create_satin_metal.py](reuse_or_create_satin_metal.py) — Look up the named satin metal before creating and assigning it.
- [scale_procedural_surface_detail.py](scale_procedural_surface_detail.py) — Set checker repeat count in generated coordinates.
- [set_painted_metal_finish.py](set_painted_metal_finish.py) — Model the visible enamel layer as a coloured dielectric.

![Neutral reference, satin metal, contrasting dielectrics, procedural pattern](../assets/comparison.png)

Read left to right, then top to bottom. Start with the neutral sphere, inspect the satin reflection, compare ceramic and rubber, then inspect the pattern scale.

## Studio studies

Compare palette and visual emphasis across two versions of the same radio.

- [palette-and-attention.jpg](../assets/palette-and-attention.jpg)
- [radio-control.m3d](../examples/radio-control.m3d)
- [radio-festival.m3d](../examples/radio-festival.m3d)
