# Multiple views and vector output

For a camera and two standard angles in one result, use
`render_scene(scene="<scene attachment ID>", camera="Cam", views="front, iso", resolution_x="480", resolution_y="270")`.
Each PNG is 480×270. Finished frames are attached to the same answer and are kept if a later frame times out.
For standard views alone, `views="quad"` gives a contact sheet with front, right, top and iso. Add
`layout="frames"` to get four separate files. Use `views='front, camera:"Detail, close", iso'` for a specific order
and camera names containing commas.

## SVG line drawings

Use `m3d.svg()` in `run_python_file` with `packages="ThreeD"`. Use `describe_package(package="ThreeD", section="bpy_view")` for the method.
Load the scene first. `edges="feature"` selects shape edges, `hard` selects sharp edges, `silhouette`
selects outlines, and `all` includes the mesh edges. `hidden_line=True` (the default) removes occluded parts
of the selected edges. `False` draws the selected edges through the geometry. Pass `path` to save the SVG.

On a small draft, compare explicit values at the same camera, size and edge selection.

```python
import m3d

# With the scene loaded and a camera named Cam.
through = m3d.svg(camera="Cam", size=(400, 300), edges="all", hidden_line=False)
visible = m3d.svg(camera="Cam", size=(400, 300), edges="all", hidden_line=True)
print("SVGs match:", through == visible)
```

If they match, inspect the drawing and compare one other angle where you expect an edge to be occluded.
Report which scene and views you checked and which produced a difference.

The built-in SVG output is line art. Filled vector faces and a dashed layer for occluded edges are unavailable.
If a brief asks for those features, show the closest built-in result and ask the requester to choose between a
vector line drawing and a shaded raster frame. When delegating, pass on the requested format and the same
choice. Agree on the scope with the requester before assigning or writing a custom exporter.
