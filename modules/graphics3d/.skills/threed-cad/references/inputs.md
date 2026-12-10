# Sketches, faces and chamfers

Give `entities` as one YAML list in the text argument. Each item has a `type` and its parameters.
A 2D point is `[u, v]` in the sketch plane. `construction: true` keeps a guide out of the contour.

| Type | Required fields and options |
| --- | --- |
| `line` | `a`, `b` |
| `arc` | `a`, `b`, `c` in traversal order, or `center`, `radius`, `start`, `end` in degrees |
| `circle` | `center`, `radius` |
| `rect` | `center`, `width`, `height` |
| `polygon` | `points` for a closed polygon, or `center`, `sides`, `radius`, optional `start` in degrees |
| `polyline` | `points`, optional `closed: true` to join last to first |
| `slot` | endpoints `a`, `b` and full `width` |
| `linear_array` | `entities`, `count`, two-component `step` |
| `polar_array` | `entities`, `center`, `count`, optional `angle` in degrees |
| `mirror` | `entities`, optional `axis` (`x` or `y`) and `at` offset |

A flange profile in its sketch plane:

```yaml
- type: polygon
  points: [[0, 0], [80, 0], [80, 3], [3, 3], [3, 50], [0, 50]]
```

For nested cutouts, put the inner closed contour in the same sketch. `cad_extrude` numbers only the outer
contours in the sketch report and includes their holes. The holes are through cuts in the new solid.

Give `face` as a feature tag such as `base.end` or a YAML mapping in the CAD part's coordinates:

```yaml
name: base.end
surface: plane
```

Other criteria include `normal: [0, 0, 1]`, `at_max: z`, `at_min: x`, `radius` and `contains: [x, y, z]`.
Criteria in one mapping are combined together. Use a nested `and` or `or` mapping for an additional query.

For holes, use the center of the selected face as the origin. Its outward normal fixes the frame.
The library projects the part's X direction into the face for `u`, or uses the part's Y direction when
the normal is nearly parallel to X. The `v` direction is the outward normal crossed with `u`.
For example, on a face with O=(0,40,40), U=(0,1,0), V=(0,0,-1), the part-local point (0,52,32) has UV (12,8). Convert world points into part coordinates first, including when the part is rotated. Use u=(P−O)·U and v=(P−O)·V. A changed contour can shift O. Read the frame again on the new version. UV ranges enclose the trimmed face and may include voids.
When changing to a different face, write the axes and the signs of the offsets before drilling.

## Resume a tool-built part in a saved script

Pass the exact scene attachment in `attachments`, and the same full ID as the string input `source`.
For a workspace copy, pass its permitted disk path as `source`, omit `attachments`, and load `source` directly.

```python
import m3d
print(m3d.load(feed_attachments_dir + "/" + attachment_filenames[source], replace=True))
# Inspect the loaded part or make the script-side edit here.
m3d.save(feed_attachments_dir + "/checked.m3d")
```

Continue with the full returned attachment ID and the original part name. For instance, inspect its
planar tag with `get_object_info(scene=returned_name, object_name=part_name, face=tag)` and pass that
same revision, part and tag to `cad_hole`. A script can round-trip the scene without rebuilding its CAD stack.

## Specify the bevel in a section

1. Identify the physical edge, its two adjacent faces and the material to keep. Mark a section perpendicular to
   the edge tangent. For a circular rim, use a section through the bore or cylinder axis.
2. Locate the endpoints of the bevel on the two face traces. Specify two setbacks measured from the original edge,
   or specify a setback on a named reference face and the angle from that face toward the new bevel.
   Preserve the drawing's datum and tolerance. On a curved face, use the specified reference direction or tangent
   at the dimensioned location.
3. Check that both setbacks fit on the faces and clear neighboring features. On a variable edge, check several
   sections and the end transitions before committing to a construction.

For two straight face traces around a convex material corner, let `β` be the angle through the material, `a`
the setback on the reference face, and `θ` the bevel angle from that face. The second setback
is `b = a × sin(θ) / sin(β + θ)` when `0 < θ < 180° − β`. At a right angle this is `b = a × tan(θ)`.
Equal setbacks give 45° at a 90° corner and 30° at a 120° corner. For curved or concave sections,
draw the actual traces and check which side of the new segment is material.

## Choose a construction

- **New round bore with a 90° included cone.** Use `cad_hole` with `countersink="D 90"` or
  ThreeD `Workplane.cskHole(diameter, cskDiameter)`. This shapes the entrance during drilling. For bore diameter
  `d`, mouth diameter `D` and included angle `α`, the axial depth is `(D − d) / (2 × tan(α / 2))`.
  Check that there is enough material below it.
- **Existing edge with equal setbacks.** In a `cadquery.Workplane` construction, select the edge and apply
  `chamfer(length)`. It works on certain straight and circular-arc edges and on closed circular rims
  between a plane and a cylinder. A second length must equal the first. For the script tools load `threed-modeling`
  and read `describe_package(package="ThreeD", section="cq_edit")`. Check that the part is addressable through
  the chosen API before switching from scene tools to a script.
- **Custom section or unsupported edge.** Put the slope into the profile itself. For a straight edge with
  constant section, extrude the section along the edge. For a rotationally symmetric feature, lay out the section
  through the axis and use a supported revolve. An explicit shaped cutter is another option when the resulting
  Boolean is supported. If the exact shape remains unsupported, preserve the checked scene and report the
  blocked feature and its required dimensions.

## Worked cases

These examples use millimetres as scene units. Choose positions and selectors from the current part.

**New bore.** With the 30 × 20 × 6 mm plate from the skill, call
`cad_hole(scene="<scene attachment ID>", part="plate", face="base.end", points="0 0", diameter="10", countersink="12 90")`.
A section through the axis should show a Ø10 bore, a Ø12 mouth on the selected face and a 1 mm deep cone.
Its wall lies at 45° to the bore axis.

**Existing round rim.** On this Workplane-built disc the point on the Ø10 rim selects just the drilled entrance.
The cylindrical bore wall and the top planar face should become adjacent to the new conical face.

```python
import cadquery as cq

disc = cq.Workplane("XY").circle(100).extrude(10)
disc = disc.faces(">Z").workplane().pushPoints([(75, 0)]).hole(10)
edge = cq.selectors.NearestToPointSelector((80, 0, 10))
disc = disc.faces(">Z").edges(edge).chamfer(1)
```

**Straight edge.** The same operation on the midpoint of a top edge of a centered block adds a planar bevel.
For this right-angle corner the setbacks on the top and side should each be 1 mm.

```python
import cadquery as cq

block = cq.Workplane("XY").box(30, 20, 6)
edge = cq.selectors.NearestToPointSelector((15, 0, 3))
block = block.edges(edge).chamfer(1)
```

**30° bevel along a straight edge.** A 1 mm setback on the top face at 30° to that face needs
`tan(30°) ≈ 0.57735 mm` down the side of a right-angle section. The two points on either side of the original
corner `(20, 6)` encode that slope before extrusion.

```python
import cadquery as cq
from math import radians, tan

b = tan(radians(30))
section = [(0, 0), (20, 0), (20, 6 - b), (19, 6), (0, 6)]
part = cq.Workplane("XZ").polyline(section).close().extrude(30)
```

The same section can be a polygon in an XZ `cad_sketch`, then extruded along its normal. When modifying an
existing design through a revised base profile, keep the previous version and replay and check downstream features.

## Read a Boolean refusal

- Decide whether the intended cutter already has the required surface. A straight cut from an annular sketch
  can make a flat-bottomed recess with cylindrical walls. Its depth changes the step height. A conical cut
  needs a sloped section.
- Compare the entry face, far cap and sides of the cutter with the body. Read the sketch origin and normal,
  then check whether the cut points into the solid. A finite `CUT` with `direction="1"` goes against the sketch normal.
  With the plane and direction fixed, changing depth moves the far cap. A coincident entry face still needs
  a change to placement, direction or construction.
- Keep the latest checked scene. For a retry choose a supported path that preserves the intended dimensions.
  For a planar pocket, check whether its footprint can sit strictly inside the host face. For a shaped cutter,
  extend it into air only where the extension preserves the intended cut. For a constant-section part, consider
  putting the slope into the base profile. Test the relevant change on one edge or cut.
- Check the new faces and their dimensions in section, confirm that the solid is closed, and check that a cut
  removed the expected volume. Save the verified version before applying the operation to the remaining edges.

## SAT exchange details

- Export the checked solid with `export_model(scene="<scene attachment ID>", object_name="part", format="sat", name="part")`.
  SAT 7.0 carries geometry in millimetres. It supports planar faces, cylindrical walls and full circular conical
  bands. A round countersink or chamfer transfers as a cone when both rims are complete circles on the same axis.
  A cone ending at an apex or trimmed to a sector can cause the whole body to be skipped. Read the report and
  identify the bodies actually transferred before sending the file. For a requested faceted substitute, keep the
  analytic `.m3d` and export a checked `ToPoly` copy.
- To bring in a SAT file, load `threed-modeling` for `import_model(filepath="part.sat")`. Read the import report,
  verify dimensions and closure on the returned `.m3d`, and use the imported body as the base for subsequent features.
  The original CAD history stays in its source document.
- For scripts, use ThreeD. Use `m3d.import_file("part.sat")` followed by `m3d.report()`
  to read a file, or `m3d.export("part.sat")` to write an exchange file and get its report. To export a specific
  CadQuery workplane or shape, use `cq.exporters.export(part, "part.sat")` and read its returned report.
