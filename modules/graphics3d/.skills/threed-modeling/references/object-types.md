<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Object types and dimensions

Use the card for the type you plan to create. Each key and value goes on its own `key: value` line in `parameters`. Supply pose, parent and name as tool arguments. Lengths use scene units. Z is up. Object rotations are XYZ Euler angles in radians. Radius is measured from the axis, diameter across it. Subdivision counts are integers.

After creation, `get_object_info(scene, object_name)` identifies the actual generator, mesh, curve, lamp or camera and reports its current settings. A live generator can also expose native fields through `modify_object`. Editing its polygon faces can bake it to a mesh. Use the accepted generator revision if a dimension must remain editable.

In a saved ThreeD script use `describe_package` to check the constructor you intend to call. The `bpy_edit` section covers Blender primitives, editable text, lights and cameras. The `trimesh_edit` section covers mesh constructors with explicit dimensions. Use `cq_edit` for dimensioned profiles, extrusions and revolutions with history. For a tool-only primitive, create the generator with the tool, load that attachment in your script and continue there.

CUBE — size is the full edge length. For unequal sides modify width (X), depth (Y), height (Z), or set bpy object dimensions.
Create parameters: size=2.0.

PLANE — Square XY surface. size is the full side. Modify width and depth for a rectangle. An open surface has area.
Create parameters: size=2.0.

GRID — Subdivided XY surface. size is the full side. x_subdivisions and y_subdivisions count cells along each axis.
Create parameters: x_subdivisions=10, y_subdivisions=10, size=2.0.

UV_SPHERE — radius is centre to surface. Segments run around the equator and ring_count from pole to pole. For a partial revolution, modify sector in degrees after creation.
Create parameters: segments=32, ring_count=16, radius=1.0.

ICO_SPHERE — At subdivisions=1 the result is an icosahedron. Higher settings build a UV sphere. Inspect the resulting type before editing.
Create parameters: subdivisions=2, radius=1.0.

CYLINDER — radius is half the diameter. depth is the full axial length along local Z. vertices counts sides. For a partial revolution, modify sector in degrees after creation.
Create parameters: vertices=32, radius=1.0, depth=2.0.

CONE — radius1 and radius2 are the lower and upper end radii. Use radius2=0 for a point. depth is full axial length. For a partial revolution, modify sector in degrees after creation.
Create parameters: vertices=32, radius1=1.0, radius2=0.0, depth=2.0.

TORUS — major_radius reaches the centre of the round cross-section. minor_radius is its radius. Outer radius is their sum. For a partial revolution, modify sector in degrees after creation.
Create parameters: major_segments=48, minor_segments=12, major_radius=1.0, minor_radius=0.25.

CIRCLE — XY outline (NOTHING) or planar polygon (NGON or TRIFAN). The result is a curve or mesh. Choose radius and vertices at creation.
Create parameters: vertices=32, radius=1.0, fill_type='NOTHING'.

PYRAMID — width and depth span the base. height is axial. top_scale is the ratio of top to base width, zero for an apex.
Create parameters: width=2.0, depth=2.0, height=2.0, top_scale=0.0.

TUBE — Straight hollow cylinder. Use the larger radius for the outside and the smaller for the bore. height is axial. Script alternative: trimesh.creation.annulus(r_min, r_max, height). For a partial revolution, modify sector in degrees after creation.
Create parameters: radius1=1.0, radius2=0.6, height=2.0, segments=32.

CISTERN — Round cylinder with domed ends. height spans the straight section. Each dome adds cap_height to the axial extent. For a partial revolution, modify sector in degrees after creation.
Create parameters: radius=1.0, height=2.0, cap_height=0.5, segments=32.

SPINDLE — Round cylinder with pointed ends. height spans the straight section. Each point adds cap_height to the axial extent. For a partial revolution, modify sector in degrees after creation.
Create parameters: radius=1.0, height=2.0, cap_height=0.7, segments=32.

TORUS_KNOT — Tube swept along a knot. p and q are positive integer windings. segments samples the path, sides the tube cross-section.
Create parameters: radius=1.0, tube_radius=0.15, p=2, q=3, segments=120, sides=12.

HEDRA — Regular polyhedron. kind selects tetra, cube, octa, dodeca or icosa. radius reaches its vertices.
Create parameters: kind='dodeca', radius=1.0.

TEAPOT — Utah teapot. radius sizes the body, segments controls patch subdivision. Modify body, lid, spout and handle as separate flags.
Create parameters: radius=1.0, segments=8.

LOGO — Framed VBD lettering. size is the outer frame width. Modify letters, inner_frame and outer_frame as flags.
Create parameters: size=1.0.

TEXT — Editable lettering. body is the string. size sets type size. Positive extrude gives twice that depth. Scripts can use bpy.ops.object.text_add and the font data.
Create parameters: body='Text', size=1.0, extrude=0.0.

EMPTY — Transform or parent node with no geometry. Set its pose or parent with the tool arguments.
Create parameters: no shape parameters.

LIGHT — Choose light_type at creation, type on edit (POINT, SPOT, AREA, SUN). energy is watts, or W/m² for SUN. color is linear RGB. spot_size and angle are radians.
Create parameters: light_type, energy, color, use_shadow, shadow_soft_size, spot_size, spot_blend, size, size_y, shape, angle.

CAMERA — Choose camera_type at creation, type on edit (PERSP, ORTHO, PANO). lens and sensor dimensions are mm. ortho_scale and clipping distances are scene lengths.
Create parameters: camera_type, aspect, lens, sensor_width, sensor_height, sensor_fit, shift_x, shift_y, clip_start, clip_end, ortho_scale, panorama_type, fisheye_fov, use_dof, focus_distance, aperture_fstop.
