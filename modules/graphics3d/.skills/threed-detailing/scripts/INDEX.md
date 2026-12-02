# Runnable threed-detailing examples

For one bevel, open the accepted scene and adjust its modifier in a saved ThreeD script. Inspect the silhouette before choosing a new width.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. The plate comes from `threed-cad/scripts/extrude_dimensioned_profile.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [bevel_selected_edges.py](bevel_selected_edges.py) — Chamfer the edges of a single upper face. Inspect its new narrow reflection.
- [bridge_two_edge_loops.py](bridge_two_edge_loops.py) — Join two offset square rings with four untwisted quads; keep the two ends open.
- [clean_duplicate_mesh_vertices.py](clean_duplicate_mesh_vertices.py) — Weld a split seam on a two-triangle panel. Expect four vertices and two faces.
- [smooth_curves_keep_hard_rims.py](smooth_curves_keep_hard_rims.py) — Smooth a cylindrical wall while keeping the flat end caps separate.
- [sweep_profile_along_curve.py](sweep_profile_along_curve.py) — Build a bent square rail along three stations with a bevelled elbow.

## Visual comparison

![Rendered examples](../assets/comparison.png)

Look for the thin bevel, the continuous bent section, the walls between loops, the cleaned plane and the hard top rim.

In reading order, the corresponding scripts are [bevel_selected_edges](bevel_selected_edges.py), [sweep_profile_along_curve](sweep_profile_along_curve.py), [bridge_two_edge_loops](bridge_two_edge_loops.py), [clean_duplicate_mesh_vertices](clean_duplicate_mesh_vertices.py), [smooth_curves_keep_hard_rims](smooth_curves_keep_hard_rims.py).

## Studio studies

Compare normals and silhouette segmentation.

- [normals-and-segments.png](../assets/normals-and-segments.png)
