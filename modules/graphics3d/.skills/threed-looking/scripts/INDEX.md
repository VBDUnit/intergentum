# Runnable threed-looking examples

Use `get_viewport_screenshot` with a comma-separated view list for a contact sheet. Use `get_object_info` for dimensions.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. The plate comes from `threed-cad/scripts/extrude_dimensioned_profile.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [identify_surfaces_for_next_edit.py](identify_surfaces_for_next_edit.py) — Find planar candidates and their generating operations for a face-specific edit.
- [inspect_cad_feature_history.py](inspect_cad_feature_history.py) — Read the body stack and size before deciding which feature to edit.
- [inventory_scene_objects.py](inventory_scene_objects.py) — Read names and types. Use the actual names in later edits.
- [measure_world_bounds.py](measure_world_bounds.py) — Measure the world-aligned extents of the subject after object transforms.
- [report_contacts_between_parts.py](report_contacts_between_parts.py) — Look up mechanical contact warnings and distinguish them from verified touching.

## Visual comparison

![Rendered examples](../assets/comparison.png)

The overview includes the whole studio floor. The Hero shot shows the subject at working size. On the separate CAD sample inspect the top face and the two hole walls.

In reading order, the corresponding scripts are [inventory_scene_objects](inventory_scene_objects.py), [measure_world_bounds](measure_world_bounds.py), [identify_surfaces_for_next_edit](identify_surfaces_for_next_edit.py).

## Studio studies

Compare the contact gap across two versions.

- [gap-after.png](../assets/gap-after.png)
- [gap-before.png](../assets/gap-before.png)
- [gap-v1.m3d](../examples/gap-v1.m3d)
- [gap-v2.m3d](../examples/gap-v2.m3d)
