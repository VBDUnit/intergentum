# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
micro3d — маленький питоновый 3ds Max. Один файл, ноль зависимостей, голый stdlib.

ПАМЯТКА АГЕНТУ (ТЗ_MVP М5). Цикл: действие → отчёт (текст) → картинка разметки → следующее действие.
Закон: у грани ОДНА идентичность — короткое имя и цвет одинаковы в отчёте действия, в `to_text`,
в подписях и заливке разметки, и не меняются от правок вне её узла. Имя из картинки — сразу в дело.

  Сцена и объекты:   Scene(); add_box/add_cylinder/add_sphere/add_tube/…(name=, translation=, rotation=,
                     parent=); add_body(CADBody) — CAD; add(любой объект); group, set_transform, remove_node.
  Оси:               Scene(up="Z") — как Blender/3ds Max: пол XY, верх +Z, вид top смотрит вниз, front — вдоль +Y
                     (по умолчанию «Y»). Направления (top/bottom, «вверх», генераторы стоят, лампы сверху, небо)
                     — за вертикалью сцены; координаты (XY, ось "x", iso_pnp) — буквально.
  Камера и свет:     add_camera(PerspectiveCamera()), frame_object(camera_node=); add_light(…).
  Материалы:         set_material(узел, StandardMaterial(имя, base_color=…)); текстуры — граф материала.
  Правка по именам:  modify(узел, ExtrudeFaces(d) | BevelEdges(r) | MoveVertices(v), faces=["K"] |
                     edges=[("K", "M")] | vertices=[("K", "M", "N")]); boolean(a, b, "union"|"difference"|
                     "intersection") — в мире, результат в a.
  CAD:               body = CADBody(); body.add(SketchFeature("эскиз", plane="XY", entities=rect(0, 0, 2, 1)));
                     body.add(Extrude(depth=1, mode=MODE_NEW, name="плита")); Hole(face=faces(name="плита.end"),
                     points=[(x, y)], d=, through=True), Chamfer(edges(…), d), Revolve, Boolean; add_body(body).
  Обратная связь:    with scene.track() as rep: … → rep.events / rep.warnings / rep.findings / rep.error,
                     rep.text(); to_text(faces=True); check_scene() — механическая проверка (висит,
                     вросло, вывернуто, открыто, вне кадра, крошечное); настройки — scene.check.
  Меры и зазоры:     scene.measure(n) — замкнуто ли, объём, площадь, габарит; scene.gap(a, b) — расстояние,
                     ближайшие грань/ребро/вершина обоих, касается / пересекается (глубина, объём) / внутри;
                     scene.contacts() — все касания и пересечения. Текст отчёта — по-английски.
  Смысл действия:    в отчёте track() — находки: NO_EFFECT, EMPTY_RESULT, DEGENERATE, NOT_TOUCHING (зазор
                     и ближайшие грани — «nothing was cut»), TOUCH_ONLY, SELF_INTERSECT; отношения тела
                     после правки: INTERSECTS, INSIDE_ANOTHER, NEAREST (расстояние); param_changed «X: M → N».
                     Данные — rep.events (code, params); выключатели — scene.check.rule(код).
  Картинка:          render_projection(…, mode=face_markup()) — поверхности (level="polygon" — полигоны,
                     "node" — детали); material_markup(); ProjectionRenderer().render(…).manifest;
                     write_png(путь, кадр). Поверхности — scene.surfaces (угол, вкл/выкл, у узла — своё).
  Сохранить:         save(scene, "x.m3d") / load(…).scene; encode_m3d / decode_m3d(…).scene — без потерь
                     (`ImportResult`: `.scene`, `.root`, `.report`).

ПРИМЕР (исполняется гейтом tests/test_agent_memo.py):

    sc = Scene()
    with sc.track() as rep:
        plate = sc.add_box(name="плита", width=2, height=0.2, depth=1)
        leg = sc.add_cylinder(name="ножка", radius=0.1, height=1, translation=(0.8, -0.6, 0.3))
    report = rep.text()                      # грани: имя, цвет, поверхность, соседи; находки проверки
    scene_txt = sc.to_text(faces=True)       # узлы и поверхности — теми же именами и цветами
    cam = sc.add_camera(PerspectiveCamera(), name="вид")
    sc.frame_object(camera_node=cam)
    frame = render_projection(sc, camera_node=cam, width=320, height=240, mode=face_markup())
    top = sorted(sc.names.node_names(plate).values())[0]       # имя, прочитанное с картинки
    with sc.track() as rep2:
        sc.modify(plate, ExtrudeFaces(0.1), faces=[top])
    report2 = rep2.text()                    # «схлопнут», новые грани и их соседи

Этот файл — ФУНДАМЕНТ (см. PLAN §19): вегетативное ядро безопасности, иерархия
ошибок, 3D-математика, kernel-геометрия (треугольники/линии/точки) с расширяемыми
каналами вершин, сценограф Node с transform tree и раздельной dirty-инвалидацией,
единый API правок (через который ходят и декодер, и пользователь), тест-наблюдатель.

На фундамент дальше ложатся материалы/камеры/свет (черновые здесь), BVH, рендереры,
форматы, источники — отдельными слоями.

Безопасность — ВЕГЕТАТИВНАЯ и ЭМЕРДЖЕНТНАЯ (см. VEGETATIVE_SECURITY_МАСТЕР.md):
не `if x > limit`, а серотонин (интеграл работы, только вниз) и кортизол (пик живой
памяти, в обе стороны). Нормальное проходит с запасом, плохое дохнет само по балансу.

Атрибуции (ТЗ_ЧИСТКА Ч2б, `ЧИСТКА_ОПИСЬ.md`) — чужой КОД в либе не живёт; чужие ДАННЫЕ под своей
лицензией и источники ПРИНЦИПОВ (реализация своя):
  данные: шрифты STIX Two Text и Noto Sans (SIL OFL 1.1, LICENSE-OFL-1.1.txt; уведомления — в
          шапках image/_font_*.py); чайник Юты — патчи Мартина Ньюэлла, 1975 (public domain);
          логотип VBD — Дмитрий Москвин;
  принципы: OKLab — Björn Ottosson, 2020; Khronos PBR Neutral — спецификация Khronos; пересечение
          луча с треугольником — Möller, Trumbore 1997; GGX — Walter et al. 2007, маскирование
          Смита и выборка видимых нормалей — Heitz 2014/2018, многократное рассеяние — Kulla,
          Conty 2017; подгонка кривых Безье — Schneider 1990 (Graphics Gems); отрезание ушей —
          Meisters 1975, мосты к дыркам — Eberly; булеан мешей «разрезать, пометить, выбрать» — Laidlaw,
          Trumbore, Hughes 1986; JPEG/PNG/шрифты — спецификации (ITU T.81,
          RFC 1950/1951, ISO/IEC 14496-22) через microimg Дмитрия.
Лицензия публикации — не выбрана (внутрь берётся только незаразное).
"""

import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from .brep.convert import (polymesh_to_brep, brep_to_polymesh)  # noqa
from .brep.euler import (_euler_addhe, mvfs, lmev, lmef, _loop_ring, kemr, brep_split_edge, sweep_face, lmekr)  # noqa
from .brep.primitives import (_ce_from, _assign_plane_to_face, make_box_brep, make_sphere_brep, make_cone_brep, _last_vertex, make_cylinder_brep)  # noqa
from .brep.query import (_loop_area_extent, _fix_outer_loop, _face_representative_point, _point_outside_hole, _ray_surface_ts, _ray_cone_ts, _point_in_brep_solid, _face_normal_at, _point_in_trimmed_face, _surface_v_period, _point_in_uv_loop, _loop_uv_polygon_spanfix, _loop_uv_polygon, _point_in_polygon_2d, _edge_geom, _find_face_vertex_near, _find_boundary_edge_containing, _point_on_face_boundary, _cyl_face_contains)  # noqa
from .brep.tess import (_tess_dedup, _tess_area2, _tess_cross, _tess_pt_in_tri, _tess_seg_isect, _tess_merge_holes, _tess_ear_clip, _tess_clip_halfplane, _tess_trapezoids, _tess_face, brep_tessellate, brep_edge_polylines)  # noqa
from .brep.topology import (BVertex, BEdge, BCoEdge, BLoop, BFace, BShell, BSolid, BRep, _fwd_coedge, _rev_coedge, brep_translate, _brep_remove_face, brep_rotate)  # noqa
from .brep.validate import (_tol_snap, _enforce_tol_hierarchy, brep_validate)  # noqa
from .core.constants import (_PMC_OUT, _PMC_IN, _PMC_ON, _BOOL_UNION, _BOOL_INTERSECTION, _BOOL_DIFFERENCE, KIND_SPLINE, KIND_POLY, KIND_MESH, KIND_BODY, _KINDS, Payload, StackItem)  # noqa
from .core.errors import (Micro3DError, MalformedError, UnsupportedError, GeometryCoreError, CoreGapError, AbstractMethodError, UsageError, MissingKeyError, StackError, StackWarning, Micro3DWarning, GeometryWarning, ParallelFallbackWarning, GpuFallbackWarning, GpuApproxWarning, GpuLostError, GpuExecutionError, DecodeError, LimitExceededError, EffortExhaustedError, MemoryExceededError, CODE_KIND_MISMATCH, CODE_CONVERTED_DOWN, CODE_FEATURE_AFTER_DOWNGRADE, CODE_DISABLED, CODE_EMPTY_BODY, CODE_NO_SKETCH, CODE_SKETCH_ON_MESH, CODE_PARAMS_IGNORED, CODE_TOBODY_NOT_PLANAR, CODE_SELECTOR_EMPTY, CODE_SELECTOR_AMBIGUOUS, CODE_BOOLEAN_TARGET_EMPTY, CODE_NOT_IMPLEMENTED, Diag)  # noqa
from .core.fmt import (_fmt, _vec3)  # noqa
from .core.ident import (stable_id)  # noqa
from .core.limits import (_INF, _ceil_pos, Limits, DEFAULT, Homeostasis, _Descent, _CortisolScope, Representation, _builder_h, _chk_seg)  # noqa
from .core.linalg import (Vec3, Quat, _IDENTITY16, Mat4, _mat3_to_quat, _mat4_inverse, _mat4_mul, _transform4, _rotate_about_axis, _unproject, _solve_quadratic, _vec3c, _rot_axis_angle)  # noqa
from .core.rational import (_RAT_DEN, _to_rat, _rat_bits)  # noqa
from .geom.conic import (_CONIC_EMPTY, _CONIC_POINT, _CONIC_LINE, _CONIC_CIRCLE, _CONIC_ELLIPSE, Conic, _plane_sphere_conic, _plane_cylinder_conic, _sphere_sphere_conic, _plane_quadric_conic, _plane_plane_line)  # noqa
from .geom.curve import (Curve, Line, Circle, Ellipse, _conic_to_curve, IntersectionCurve, _build_pcurve, _attach_pcurve, _curve_winding_on_cylinder, _curve_sample_points, _circ_phase, _lift_phase)  # noqa
from .geom.march import (_march_newton_correct, _march_tangent)  # noqa
from .geom.ssi import (_march_branch, _turning_system, _find_turning_points, _trace_all_branches, _cylinder_cylinder_intersect, _surface_intersect, _march_quadric_pair)  # noqa
from .geom.surface import (Surface, PlaneSurface, Quadric, CylinderSurface, SphereSurface, ConeSurface, _surface_center, _surface_extent, FreeSurface, _surface_key, _same_surface, _surfaces_tangent_at, _surface_normal_at)  # noqa
from .io.obj import (_obj_ref, decode_obj, encode_obj, encode_obj_files)  # noqa
from .io.ply import (_PLY_TYPE, _PLY_FLOAT, _ply_body_binary, decode_ply, encode_ply)  # noqa
from .io.scene_text import (_node_line, scene_text)  # noqa
from .io.common import (load, save, Report, ImportResult, ExportResult, Resolver, FORMATS)  # noqa
from .io.m3d import (encode_m3d, decode_m3d, dump_object, load_object)  # noqa
from .io.gltf import (encode_gltf, decode_gltf)  # noqa
from .io.three_ds import (decode_3ds)  # noqa
from .io.threemf import (decode_3mf, encode_3mf)  # noqa
from .io.dxf import (decode_dxf, encode_dxf)  # noqa
from .io.sat import decode_sat, encode_sat  # noqa
from .io.stl import (_sniff_stl, _decode_stl_binary, _decode_stl_ascii, decode_stl, encode_stl)  # noqa
from .materials.material import (MaterialInput, _as_input, Material, StandardMaterial, GlassMaterial, MatteShadowMaterial, MultiMaterial, DEFAULT_MATERIAL)  # noqa
from .materials.texture import (Texture, ImageTexture, ProceduralTexture, Checker, Noise, Gradient, build_mips, ColorTexture, CheckerTexture, NoiseTexture, BitmapTexture)  # noqa
from .materials.lightbox import DefaultLightboxTexture  # noqa
from .materials.environment import (Background, Environment)  # noqa
from .materials.graph import (NormalMap)  # noqa
from .materials.mapping import (Coords, Mapping, UVMap, XYZMap, PlanarMap, BoxMap, CylindricalMap, SphericalMap, FieldMap, ScreenMap, DirectionMap)  # noqa
from .mesh.boolean_quadric import (QFace, _tessellate_full_sphere_piece, _body_to_qfaces, _point_in_quadric_body, _classify_piece, _select_piece, _stitch_pieces, _curve_points, _face_intersection_curves, _boolean_quadric, _box_cylindrical_hole)  # noqa
from .mesh.builders import (loft_strip, _cap, _rmf_frames, sweep, _profile_runs, _bit, extrude, _merge_polymeshes, _apply_normal_mode_poly, revolve, to_apex)  # noqa
from .mesh.boolean_exact import (RPlane, _POLY_COPLANAR, _POLY_FRONT, _POLY_BACK, _POLY_SPANNING, _classify_polygon, _split_polygon, _poly_boolean, _poly_union, _poly_intersection, _poly_difference, _point_on_segment, _weld_tjunctions, _plane_key, _cluster_coplanar, _boundary_edges, _trace_loops, _select_edge, _project_2d, _signed_area2, _point_in_poly2d, _classify_loops, _remove_collinear, _bridge_holes, _merge_cluster_faces, _rpolys_to_polymesh)  # noqa
from .mesh.table import (PropertyTable, concat_tables)  # noqa
from .mesh.geometry import (_KernelGeometry, _carry_tris, corner_column, Mesh, PolyMesh, _polymesh_from_faces_list, _poly_to_mesh, weld_vertices, clean_mesh, mesh_to_poly, _pm_add_vertex, split_edge, add_face, _newell_normal, _poly_face_normal, compute_normals, _split_vertices, compute_tangents, _render_ready, _render_ready_already, auto_smooth)  # noqa
from .mesh.sets import (LineSet, PointSet)  # noqa
from .mesh.selection import (SEL_FACES, SEL_EDGES, SEL_VERTICES, _SEL_KINDS, Selection)  # noqa
from .mesh.corners import (transfer_corners, transfer_faces)  # noqa
from .mesh.faceid import (BORN_FROM, ensure_face_ids, face_ids)  # noqa
from .mesh.polyops import (PolyOperation, MoveVertices, move_vertices, _edge_offset_line, _line_line_meet, _BEVEL_COLLINEAR_SIN, _BEVEL_D_CAP, _poly_edge_dihedral, select_edges_by_angle, _bevel_edge_fvertex, _bevel_corner_vertex, _rebuild_poly_compact, _free_smoothing_bit, BevelEdges, _bevel_replace_corner, _pm_adopt, bevel_edges, InsetFaces, inset_faces, ExtrudeFaces, extrude_faces, BridgeFaces, bridge_faces)  # noqa
from .mesh.quadric_tess import (_tessellate_cone_between, _tessellate_sphere_cap, _curve_to_ztheta, _tessellate_cylinder_between, _project_to_plane2d, _split_plane_face_by_loop, _tessellate_conic, _tessellate_trimmed_cylinder, _tessellate_capped_cylinder, _circle_segs, _polymesh_to_piece)  # noqa
from .mesh.triangulate import (NORMAL_MODES, _signed_area2d, _fit_plane, _project_to_plane, _polygon_is_convex_2d, _triangulate_face_indices, ring_points, drop_degenerate, _point_in_triangle, _point_in_triangle_strict, _seg_intersect, _point_in_polygon, _diagonal_ok, _bridge_hole, _ear_clip_loop, ear_clip, _incircle_sign, _orient2d_sign, _lawson_flip, _resolve_normal_mode, _accum_add, _to_mesh_arrays)  # noqa
from .ops.boolean import (_brep_face_intersections, _brep_classify_and_merge, brep_cut_cylinder_hole, _TEE_WIP, _imprint_tee_jobs, brep_boolean, _pairs_for_boolean)  # noqa
from .ops.classify import (_classify_brep_face, _brep_body_quadrics, _classify_face_vs_body, _check_degenerate_pairs, _check_seam_conflict, _check_curve_crosses_rim)  # noqa
from .ops.crossings import (_cross_line_line, _cross_line_circle, _cross_circle_circle, _cross_conic_conic, _cross_line_conic, _cross_march_edge, _curve_edge_crossings, _curve_geom_desc, _face_boundary_crossings)  # noqa
from .ops.imprint import (_closed_polyline, _imprint_ring, _arc_z_span, _seam_piece_containing, _imprint_seam_circles, _seam_edge_containing_point, _circle_seam_point, _axis_arc_span, _ring_split_params, _ring_split_from_seam, _imprint_closed_curve_as_ring, _imprint_circles_into_barrel, _circle_inside_planar_face, _circle_on_barrel_face, _curve_crosses_trimmed, _steinmetz_saddles, _imprint_boundary_vertex, _face_coedge_at, _IMPRINT_SIDE_CHECK, _imprint_path_into_face, _locate_face_for_path, _locate_face_for_point, _segments_to_paths, _imprint_closed_path_into_face, _collect_open_segments, _imprint_networks, _split_paths_cycles, _redistribute_holes, _coedge_dir_at, _path_dir_at, _seam_uside_of_chain, _face_coedge_at_geo, _check_imprint_sides)  # noqa
from .ops.sew import (_brep_sew_edges, _brep_weld_vertices, _edges_coincident, _brep_sew_coincident)  # noqa
from .render.cube import (CubeFallbackWarning, DofAccumulationWarning, render_cube, render_dof_stack, face_side, needs_overlays)  # noqa
from .render.views import (View, ViewSet, ViewSetResult, render_views)  # noqa
from .render.api import (render_projection, render_ssaa, render_ascii, render_raycast, render_svg, render_pathtrace, render_raytrace)  # noqa
from .render.progressive import (render_progressive)  # noqa
from .render.progress import (RenderProgress)  # noqa
from .io.view import (encode_view, view_image, viewer_html)  # noqa
from .render.camera import (Ray, CameraFrame, ScreenFrame, NonlinearFrame, ThinLens, lens_of, camera_pv, camera_matrices, project, unproject, bounding_sphere, _frame_points, frame_object, resolve_camera, default_view_rotation)  # noqa
from .image.model import (Image)  # noqa
from .image.decode import (decode_image, sniff_image)  # noqa
from .image.font import (FontLibrary)  # noqa
from .render.framebuffer import (_linear_to_srgb8, Framebuffer, _png_chunk, write_png, apply_fxaa)  # noqa
from .render.parallel import (_tiles, _MP_FALLBACK_ERRORS, TileRunner, _mp_fallback_warn)  # noqa
from .core.errors import (WorkerLostError)  # noqa
from .render.prepare import (translate_scene, _translate_impl)  # noqa
from .render.projection import (_ProjJob, _bake_projection, _raster_visibility, _render_projection_impl)  # noqa
from .render.raster import (_project_world, _collect_line_segments, _bias_cam_params, _line_put, _dda_line, _wu_line, _stroke_segment, _splat_point, _GBUFFER_CHANNELS, _apply_image_edges, _make_mask)  # noqa
from .render.overlay import (OverlayGenerator, OverlayStyle, UserPoints, UserLines, Edges, Wire, VertexPoints, VertexNormals, FaceNormals, mesh_edges, _collect_mesh_edges)  # noqa
from .render.post import (PostProcessor, Display, FXAA, ImageEdges, Composite, NormalsToColor, DepthToGray, VisibleComposite)  # noqa
from .render.trace import (_ray_tri, _raycast_bvh, _occluded_bvh, ShadowTest, SHADOW_EPS, SHADOW_FAR)  # noqa
from .render.raycast import (Hit, BVH, build_bvh, raycast, _RaycastJob, _bake_raycast, _ray_visibility, _render_raycast_impl)  # noqa
from .render.renderer import (Renderer, RasterRenderer, ProjectionRenderer, RaycastRenderer, PathtraceRenderer, RaytraceRenderer)  # noqa
from .render.native import (FastNativeAcceleratedRenderer)  # noqa
from .render.post_output import (Resample, Ascii, to_ascii)  # noqa
from .render.post_denoise import (Fireflies, Denoise)  # noqa
from .render.post_light import (SSAO, ApplyAO, Bloom, Glare, Fog)  # noqa
from .render.post_grade import (WhiteBalance, AutoExposure, Vignette, Curves, Levels, Saturation, Contrast, LUT, parse_cube, identity_cube, ChromaticAberration, Grain, Sharpen)  # noqa
from .core.colorspace import (kelvin_rgb)  # noqa
from .render.elements import (Element, ElementBuffer, element)  # noqa
from .render.shading import (bake_lights, light_sample_cost, RenderJob, _render_tile, _shade_samples, _light_vector)  # noqa
from .render.hit import (Hit as ShadingHit)  # noqa
from .render.prepare import (RenderPackage, build_render_package)  # noqa
from .render.assign import (Assigner, Rule, Select, Selector, EXCLUDE, geometry_faces)  # noqa
from .render.display import (tonemap, apply_display_transform, resolve_exposure, TONEMAPS)  # noqa
from .render.svg import (_merge_polylines2d, _fit_beziers, _simplify_polyline, _svg_visible_spans, SVGRenderer)  # noqa
from .scene.context import (RenderContext, CameraContext, _need_camera)  # noqa
from .scene.cameras import (Camera, PerspectiveCamera, OrthographicCamera, PanoramaCamera, FisheyeCamera, view_rotation, view_direction, SIDE_VIEWS, CORNER_VIEWS, FILM_HEIGHT_MM)  # noqa
from .scene.lights import (Light, PointLight, SpotLight, DirectionalLight, AreaLight, SkyLight, DEFAULT_LIGHT_DIRS, DEFAULT_LIGHT_INTENSITY, DEFAULT_LIGHT_SAMPLES, default_lights)  # noqa
from .scene.entity import (Entity, Attachable, SceneObject, MeshFacade, GEOMETRY_KINDS, _KIND_TO_CHANNEL, _CHANNEL_TO_KIND, HelperObject, Empty, Constraint, LookAtConstraint, Node, _NODE_BYTES, _scene_op, _proc_fn, _op_replace_payload, is_geometry, _geom_nodes)  # noqa
from .scene.factory import (_body_to_rpolys, _boolean, _corner_source, boolean_union, boolean_difference, boolean_intersection, _add_box, _add_plane, _add_text, _add_teapot, _add_logo, _add_torus_knot, _add_hedra, _add_pyramid, _add_generated, _add_sphere, _add_cylinder, _add_cone, _add_tube, _add_torus, _add_cistern, _add_spindle, _convert_to_mesh, _geom_arrays, _geom_bytes, _op_replace, _scene_weld, _scene_to_poly, _scene_clean, _scene_compute_normals, _scene_auto_smooth, _scene_auto_smooth)  # noqa
from .scene.modifiers import (_payload_kind_of, _brep_to_mesh, _convert_body_to_poly, _convert_poly_to_mesh, CONVERTERS, _DOWNCHAIN, _downgrade_path, Modifier, AutoSmooth, BevelModifier, _Deformer, Bend, Twist, Taper, ModifiedObject, _scene_add_modifier)  # noqa
from .scene.multi import (MultiObject, _scene_add_multi, _scene_attach_to_multi)  # noqa
from .scene.package import (RenderCorePackage)  # noqa
from .scene.primitives.base import (GeneratedObject)  # noqa
from .scene.primitives.basic import (TorusKnot, Box, Pyramid, Plane)  # noqa
from .scene.primitives.hedra import (HEDRA_KINDS, _PHI, _platonic_verts, _hedra_faces, Hedra)  # noqa
from .scene.primitives.revolve import (_RevolvePrimitive, Sphere, Cylinder, Cone, Tube, Torus, Cistern, Spindle)  # noqa
from .scene.primitives.logo import (_LOGO_B85, LOGO_PARTS, _logo_data, logo_material, Logo)  # noqa
from .scene.primitives.teapot import (_TEAPOT_B85, TEAPOT_PARTS, _TEAPOT_GROUPS, _TEAPOT_BODY_R, _teapot_control, _bez, _dbez, _patch_point, Teapot)  # noqa
from .scene.primitives.text import (FONT_VARIANTS, _tan_start, _tan_end, _collinear, _cubic, _glyph_contour, _group_contours, Text)  # noqa
from .scene.scene import (Scene)  # noqa
from .scene.changes_text import ChangesText  # noqa
from .scene.track import ActionReport, ReportText  # noqa
# CAD — видимость средств агенту (ТЗ_MVP М5): фичи, режимы, выбор граней/рёбер, эскиз
from .cad.features import (Feature, SketchFeature, Extrude, Revolve, Hole, Chamfer, Boolean, ToBody, ToPoly,  # noqa
                                  PlaneFeature, AxisFeature, PointFeature, MODE_NEW, MODE_ADD, MODE_CUT, MODE_INTERSECT)
from .cad.select import faces, edges  # noqa
from .cad.sketch2d import Sketch, Seg2, Arc2, Circle2, rect, rect_corners, slot, polygon, linear_array, polar_array  # noqa
from .cad.imported import ImportedSolid  # noqa
from .scene.check import (CheckWarning, FloatingPartWarning, InterpenetrationWarning, InsideOutWarning, OpenMeshWarning, OffFrameWarning, TinyNodeWarning, Finding, CheckSettings, SceneCheck, CHECK_RULES)  # noqa
from .scene.spline import (_rect_contour, VERTEX_TYPES, SplineVertex, Spline, Shape, _as_contour)  # noqa

__all__ = [
    # CAD (ТЗ_MVP М5)
    "Feature", "SketchFeature", "Extrude", "Revolve", "Hole", "Chamfer", "Boolean", "ToBody", "ToPoly",
    "PlaneFeature", "AxisFeature", "PointFeature", "MODE_NEW", "MODE_ADD", "MODE_CUT", "MODE_INTERSECT",
    "faces", "edges", "Sketch", "Seg2", "Arc2", "Circle2", "rect", "rect_corners", "slot", "polygon",
    "linear_array", "polar_array",
    # ошибки
    "Micro3DError", "MalformedError", "UnsupportedError", "GeometryCoreError", "CoreGapError", "AbstractMethodError",
    "UsageError", "MissingKeyError",
    "LimitExceededError", "EffortExhaustedError", "MemoryExceededError",
    "DecodeError",
    # предупреждения (все — наследники Micro3DWarning; хост доводит их до агента)
    "Micro3DWarning", "StackWarning", "GeometryWarning", "ParallelFallbackWarning", "GpuFallbackWarning",
    "GpuApproxWarning", "GpuLostError", "GpuExecutionError",
    "CubeFallbackWarning", "DofAccumulationWarning",
    # вегетатика
    "Homeostasis", "Limits",
    # картинки (слой image)
    "Image", "decode_image", "sniff_image", "FontLibrary",
    # математика
    "Vec3", "Quat", "Mat4",
    "Representation",
    "Surface", "PlaneSurface", "Quadric", "FreeSurface", "RPlane",
    "CylinderSurface", "SphereSurface", "ConeSurface", "Conic",
    "BVertex", "BEdge", "BCoEdge", "BLoop", "BFace", "BShell", "BSolid", "BRep",
    "polymesh_to_brep", "brep_to_polymesh",
    "Curve", "Line", "Circle", "Ellipse", "IntersectionCurve",
    "mvfs", "lmev", "lmef", "sweep_face", "brep_split_edge", "brep_validate",
    "make_box_brep", "make_cylinder_brep", "make_sphere_brep", "make_cone_brep",
    "brep_translate", "brep_cut_cylinder_hole",
    "boolean_union", "boolean_difference", "boolean_intersection",
    # геометрия
    "Mesh", "PolyMesh", "Selection", "LineSet", "PointSet",
    # payload'ы
    "Material", "Camera", "PerspectiveCamera", "OrthographicCamera", "PanoramaCamera",
    "FisheyeCamera", "Light", "PointLight",
    "SpotLight", "DirectionalLight", "AreaLight", "SkyLight", "Empty",
    "DEFAULT_MATERIAL", "view_rotation", "view_direction",
    # граф
    "Node", "Scene", "CADBody", "RenderMode", "face_markup", "material_markup", "ChangesText", "ActionReport", "ReportText", "CheckWarning", "FloatingPartWarning",
    "InterpenetrationWarning", "InsideOutWarning", "OpenMeshWarning", "OffFrameWarning", "TinyNodeWarning",
    "Finding", "CheckSettings", "SceneCheck", "CHECK_RULES",
    # камера / геометрия сцены
    "Ray", "project", "unproject", "bounding_sphere", "frame_object", "ViewSet", "render_views",
    "camera_matrices", "resolve_camera", "CameraFrame", "ScreenFrame",
    # рендер / вывод
    "Framebuffer", "render_projection", "render_ascii", "write_png", "apply_fxaa", "render_ssaa",
    # форматы
    "load", "save", "Report", "ImportResult", "ExportResult", "Resolver", "FORMATS", "encode_m3d", "decode_m3d", "encode_gltf", "encode_view", "view_image", "viewer_html", "decode_gltf", "decode_3ds", "decode_3mf", "encode_3mf", "decode_dxf", "encode_dxf", "dump_object", "load_object", "decode_stl", "encode_stl", "decode_obj", "encode_obj", "encode_obj_files", "decode_ply", "encode_ply",
    # обработка меша
    "weld_vertices", "clean_mesh", "compute_normals", "auto_smooth", "mesh_to_poly",
    "PolyOperation", "MoveVertices", "move_vertices", "BevelEdges", "bevel_edges",
    "select_edges_by_angle", "InsetFaces", "inset_faces", "ExtrudeFaces", "extrude_faces",
    "BridgeFaces", "bridge_faces",
    "split_edge", "add_face",
    # BVH + рейкастер + пикинг
    "BVH", "build_bvh", "raycast", "Hit", "render_raycast",
    "Renderer", "ProjectionRenderer", "FastNativeAcceleratedRenderer", "RaycastRenderer", "PathtraceRenderer", "render_pathtrace", "RaytraceRenderer", "render_raytrace", "render_progressive", "RenderProgress", "Resample", "Ascii", "to_ascii", "Fireflies", "Denoise", "SSAO", "ApplyAO", "Bloom", "Glare", "Fog",
    "WhiteBalance", "AutoExposure", "Vignette", "Curves", "Levels", "Saturation", "Contrast", "LUT", "parse_cube",
    "identity_cube", "ChromaticAberration", "Grain", "Sharpen", "kelvin_rgb", "SVGRenderer", "render_svg",
    "RenderPool", "WorkerLostError", "RasterRenderer", "Element", "ElementBuffer",
    # объектная модель (TD-4)
    "Entity", "Attachable", "SceneObject", "HelperObject", "GeneratedObject",
    "GEOMETRY_KINDS",
    "ear_clip", "ring_points", "drop_degenerate", "loft_strip", "NORMAL_MODES",
    "extrude", "revolve", "to_apex", "sweep", "is_geometry",
    "Sphere", "Cylinder", "Cone", "Tube", "Torus", "Cistern", "Spindle",
    "Box", "Plane", "Pyramid", "Hedra", "HEDRA_KINDS", "Teapot", "TEAPOT_PARTS", "Logo", "LOGO_PARTS", "logo_material",
    "Text", "FONT_VARIANTS", "TorusKnot",
    "Spline", "SplineVertex", "Shape", "VERTEX_TYPES",
    "Modifier", "ModifiedObject", "AutoSmooth", "Bend", "Twist", "Taper", "BevelModifier",
    "MultiObject",
    "Constraint", "LookAtConstraint",
    "StandardMaterial", "GlassMaterial", "MatteShadowMaterial", "MultiMaterial", "Texture", "ColorTexture", "CheckerTexture",
    "NoiseTexture", "BitmapTexture", "DefaultLightboxTexture", "MaterialInput",
    # текстуры и проекции (АРХ_РЕНДЕР_МАТЕРИАЛЫ §22)
    "ImageTexture", "ProceduralTexture", "Checker", "Noise", "Gradient",
    "Coords", "Mapping", "UVMap", "XYZMap", "PlanarMap", "BoxMap", "CylindricalMap",
    "SphericalMap", "FieldMap", "ScreenMap", "DirectionMap",
    "NormalMap", "Background", "Environment",
    "RenderContext", "CameraContext", "RenderCorePackage", "translate_scene",
    # текст-дамп сцены
    "scene_text",
]

# ── композиционный корень: регистрация операций на Scene (аналог плагинов) ──
Scene.add_modifier = _scene_op(_scene_add_modifier)
Scene.add_multi = _scene_op(_scene_add_multi)
Scene.attach_to_multi = _scene_op(_scene_attach_to_multi)
Scene.add_box = _scene_op(_add_box)
Scene.add_plane = _scene_op(_add_plane)
Scene.add_pyramid = _scene_op(_add_pyramid)
Scene.add_hedra = _scene_op(_add_hedra)
Scene.add_torus_knot = _scene_op(_add_torus_knot)
Scene.add_teapot = _scene_op(_add_teapot)
Scene.add_logo = _scene_op(_add_logo)
Scene.add_text = _scene_op(_add_text)
Scene.add_sphere = _scene_op(_add_sphere)
Scene.add_cylinder = _scene_op(_add_cylinder)
Scene.add_cone = _scene_op(_add_cone)
Scene.add_tube = _scene_op(_add_tube)
Scene.add_torus = _scene_op(_add_torus)
Scene.add_cistern = _scene_op(_add_cistern)
Scene.add_spindle = _scene_op(_add_spindle)
Scene.convert_to_mesh = _scene_op(_convert_to_mesh)
Scene.frame_object = lambda self, node=None, camera_node=None, aspect=4.0 / 3.0, \
    margin=1.15, fit="tight": frame_object(self, node, camera_node, aspect, margin, fit)
Scene.render_ascii = lambda self, camera_node=None, cols=90, rows=40, \
    char_aspect=2.0, ambient=0.10, background=(0.0, 0.0, 0.0, 0.0), \
    ramp=" .:-=+*#%@", invert=False, shading="gouraud", luma=True: render_ascii(
        self, camera_node, cols, rows, char_aspect, ambient, background, ramp,
        invert, shading, luma)
Scene.weld = _scene_weld
Scene.to_poly = _scene_op(_scene_to_poly)
Scene.clean = _scene_clean
Scene.auto_smooth = _scene_auto_smooth
Scene.compute_normals = _scene_compute_normals
Scene.to_text = lambda self, node=None, faces=False: scene_text(self, node, faces)
Scene.to_text.__doc__ = (("Scene text for the agent (`scene_text`): node tree, geometry, materials, cameras, lights; `node=` — "
                          "one node; `faces=True` — surfaces with the same short names and colors as in the markup."))
Scene.frame_object.__doc__ = (("Place camera `camera_node` so that node `node` (None — the whole scene) fits the frame with margin "
                               "`margin` (`render.camera.frame_object`)."))
Scene.render_ascii.__doc__ = "Scene frame as characters for a terminal (`render_ascii`): `cols`×`rows`, brightness ramp."

from .scene.cad_object import (CADBody)  # noqa
from .render.modes import (RenderMode, face_markup, material_markup)  # noqa  (ТЗ_MVP М5: средства агента — наверху)


def __getattr__(name):
    """`micro3d.RenderPool` — пул процессов рендера: файл внешней среды (ТЗ_ЛИНТЕР п.4) грузится при
    первом обращении, не при `import micro3d`."""
    if name in ("RenderPool", "_sub_limits_for_tile"):
        from .render import pool
        return getattr(pool, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))
