# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Parameter cards for the object tools and the modeling skill's on-demand reference."""
from modules.graphics3d.lib.micro3d_masks import blender


# The mask owns validation, parameter names and defaults. These notes explain their geometric meaning.
NOTES = {
    'CUBE': 'size is the full edge length. For unequal sides modify width (X), depth (Y), height (Z), or set bpy object dimensions.',
    'PLANE': 'Square XY surface. size is the full side. Modify width and depth for a rectangle. An open surface has area.',
    'GRID': 'Subdivided XY surface. size is the full side. x_subdivisions and y_subdivisions count cells along each axis.',
    'UV_SPHERE': 'radius is centre to surface. Segments run around the equator and ring_count from pole to pole.',
    'ICO_SPHERE': 'At subdivisions=1 the result is an icosahedron. Higher settings build a UV sphere. Inspect the resulting type before editing.',
    'CYLINDER': 'radius is half the diameter. depth is the full axial length along local Z. vertices counts sides.',
    'CONE': 'radius1 and radius2 are the lower and upper end radii. Use radius2=0 for a point. depth is full axial length.',
    'TORUS': 'major_radius reaches the centre of the round cross-section. minor_radius is its radius. Outer radius is their sum.',
    'CIRCLE': 'XY outline (NOTHING) or planar polygon (NGON or TRIFAN). The result is a curve or mesh. Choose radius and vertices at creation.',
    'PYRAMID': 'width and depth span the base. height is axial. top_scale is the ratio of top to base width, zero for an apex.',
    'TUBE': 'Straight hollow cylinder. Use the larger radius for the outside and the smaller for the bore. height is axial. Script alternative: trimesh.creation.annulus(r_min, r_max, height).',
    'CISTERN': 'Round cylinder with domed ends. height spans the straight section. Each dome adds cap_height to the axial extent.',
    'SPINDLE': 'Round cylinder with pointed ends. height spans the straight section. Each point adds cap_height to the axial extent.',
    'TORUS_KNOT': 'Tube swept along a knot. p and q are positive integer windings. segments samples the path, sides the tube cross-section.',
    'HEDRA': 'Regular polyhedron. kind selects tetra, cube, octa, dodeca or icosa. radius reaches its vertices.',
    'TEAPOT': 'Utah teapot. radius sizes the body, segments controls patch subdivision. Modify body, lid, spout and handle as separate flags.',
    'LOGO': 'Framed VBD lettering. size is the outer frame width. Modify letters, inner_frame and outer_frame as flags.',
    'TEXT': 'Editable lettering. body is the string. size sets type size. Positive extrude gives twice that depth. Scripts can use bpy.ops.object.text_add and the font data.',
    'EMPTY': 'Transform or parent node with no geometry. Set its pose or parent with the tool arguments.',
    'LIGHT': 'Choose light_type at creation, type on edit (POINT, SPOT, AREA, SUN). energy is watts, or W/m² for SUN. color is linear RGB. spot_size and angle are radians.',
    'CAMERA': 'Choose camera_type at creation, type on edit (PERSP, ORTHO, PANO). lens and sensor dimensions are mm. ortho_scale and clipping distances are scene lengths.',
}

SECTOR_TYPES = {'UV_SPHERE', 'CYLINDER', 'CONE', 'TORUS', 'TUBE', 'CISTERN', 'SPINDLE'}


def creation_fields(kind):
    if kind in blender.PRIMITIVES:
        return tuple(blender.PRIMITIVES[kind][1])
    if kind == 'LIGHT':
        return ('light_type', *(key for key in blender.LightData.FIELDS if key != 'type'))
    if kind == 'CAMERA':
        return ('camera_type', 'aspect', *(key for key in blender.CameraData.FIELDS if key != 'type'))
    return ()


def shape_note(kind):
    note = NOTES.get(kind, 'Inspect the current geometry and pose with get_object_info.')
    if kind in SECTOR_TYPES:
        note += ' For a partial revolution, modify sector in degrees after creation.'
    return note


def object_card(kind):
    """One type, small enough to include beside a parameter refusal."""
    if kind in blender.PRIMITIVES:
        defaults = blender.PRIMITIVES[kind][1]
        fields = ', '.join(f'{name}={value!r}' for name, value in defaults.items())
    else:
        fields = ', '.join(creation_fields(kind)) or 'no shape parameters'
    return f'{kind} — {shape_note(kind)}\nCreate parameters: {fields}.'
