# Sketch and face inputs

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
When changing to a different face, write the axes and the signs of the offsets before drilling.
