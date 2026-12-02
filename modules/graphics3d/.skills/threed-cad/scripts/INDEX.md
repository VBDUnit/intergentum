# Runnable threed-cad examples

Inspect an unfamiliar face with `get_object_info`. For one hole or a group, use the face-local workplane and the documented CadQuery hole operation in a saved ThreeD script.

Use ThreeD. Bind paths in `inputs` using one `name: path` line per variable. In `paths`, give the destination folder `w`, or `rw` when reading inputs from the same folder. Bind `source` to an existing .m3d or to the mounted path of its attachment. Code runs in a fresh interpreter.

The studio fixture comes from `threed-rendering/scripts/prepare_studio_render_scene.py`. The plate comes from `threed-cad/scripts/extrude_dimensioned_profile.py`. Load the corresponding skill to read its fixture, or use your own named scene as described in the script.

- [cut_pocket_from_face_datum.py](cut_pocket_from_face_datum.py) — Cut a blind rectangular pocket; the remaining floor should be 3 units thick.
- [extrude_dimensioned_profile.py](extrude_dimensioned_profile.py) — Extrude an editable symmetric plate. Verify a 30 × 20 × 6 bounding box.
- [place_holes_in_face_coordinates.py](place_holes_in_face_coordinates.py) — Drill a symmetric pair in millimetres. Inspect the end face and both cylindrical walls.
- [resume_feature_from_verified_scene.py](resume_feature_from_verified_scene.py) — Inspect a restored feature stack and choose a face for the next dedicated CAD edit.
- [revolve_stepped_section.py](revolve_stepped_section.py) — Turn a stepped collar from one radial section. Inspect the bore through its axis.

## Visual comparison

![Rendered examples](../assets/comparison.png)

Check the silhouette, two through openings, revolved shoulder and recessed floor in sequence.

In reading order, the corresponding scripts are [extrude_dimensioned_profile](extrude_dimensioned_profile.py), [place_holes_in_face_coordinates](place_holes_in_face_coordinates.py), [revolve_stepped_section](revolve_stepped_section.py), [cut_pocket_from_face_datum](cut_pocket_from_face_datum.py).

## Advanced editable parts

- [advanced_sector_with_countersinks.py](advanced_sector_with_countersinks.py) — revolve a radial section through 120°, locate two holes on the top face and countersink both.
- [advanced_twin_rib_support.py](advanced_twin_rib_support.py) — extrude a connected upright and two ribs from a dimensioned foot. Inspect the open end and shared wall.

![Partial revolve with two countersinks and a twin-rib support](../assets/advanced-features.png)

## Studio studies

Check real hole clearance and the countersink in section.

- [bbox-hole.png](../assets/bbox-hole.png)
- [countersink-clearance.png](../assets/countersink-clearance.png)
- [plate.m3d](../examples/plate.m3d)
