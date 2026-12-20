# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы чужих форматов — в осях масок.

Чтение: m3d, glb, gltf, obj (+mtl), stl, ply, 3mf, 3ds, dxf, sat. Запись — всё, кроме 3ds.
Оси: мир масок — Z вверх. glTF (Y вверх по спецификации) и 3MF (либа переводит в свой Y-верх
сама) пишутся с контейнером, повёрнутым в оси файла (`axes.FILE_AXES` — как пишет Blender: X → X,
Y → −Z, Z → Y), и читаются под обёрткой-пустышкой с обратным поворотом. От таблицы осей это не
зависит: glb отсюда открывается в Blender как его собственный, и наоборот. STL, PLY, OBJ, DXF,
3DS — как есть (так их пишут и читают trimesh и CadQuery).

Байты, а не пути: файлы читает и пишет вызывающий (у фасада — `milieu.sfs`, у модуля — свои
кодеры). Соседние файлы многофайловых форматов — `resources`: {имя: bytes} или функция
`(относительный путь) → bytes`.
"""

from . import axes as _axes
from . import scene as _scene
from . import views as _views
from ._lib import micro3d as _m

READ_FORMATS = ("m3d", "glb", "gltf", "obj", "stl", "ply", "3mf", "3ds", "dxf", "sat")
WRITE_FORMATS = ("m3d", "glb", "gltf", "obj", "stl", "ply", "3mf", "dxf", "sat")
Y_UP_FORMATS = ("glb", "gltf", "3mf")

# Чего нет — ответ агенту с рецептом (ключ — формат без точки).
MISSING_FORMATS = {
    "step": "STEP is unavailable; use .sat for supported solids or .stl for meshes",
    "stp": "STEP is unavailable; use .sat for supported solids or .stl for meshes",
    "iges": "IGES is unavailable; use .sat for supported solids or .stl for meshes",
    "igs": "IGES is unavailable; use .sat for supported solids or .stl for meshes",
    "brep": "BREP files are not available here; save the scene as .m3d",
    "fbx": "FBX is not available here; use .glb (glTF binary)",
    "usd": "USD is not available here; use .glb (glTF binary)",
    "usdz": "USD is not available here; use .glb (glTF binary)",
    "usda": "USD is not available here; use .glb (glTF binary)",
    "usdc": "USD is not available here; use .glb (glTF binary)",
    "dae": "Collada is not available here; use .glb (glTF binary)",
    "blend": ".blend files are not available here; the lossless scene file is .m3d, and "
             ".glb carries the scene to other programs",
    "x3d": "X3D is not available here; use .glb",
    "wrl": "VRML is not available here; use .glb",
    "vrml": "VRML is not available here; use .glb",
    "amf": "AMF is not available here; use .3mf",
    "vtp": "VTP is not available here; use .ply",
    "off": "OFF is not available here; use .ply or .obj",
    "pcd": "PCD is not available here; point clouds go as .ply",
    "las": "LAS is not available here; point clouds go as .ply",
    "jpg": "pictures are saved as .png, .exr or .hdr",
    "jpeg": "pictures are saved as .png, .exr or .hdr",
}


# Shared by the tool, the pool descriptors and ThreeD. CAD sampling is
# exposed separately through CadQuery with dimensional arguments.
EXPORT_OPTIONS = {
    "glb": ("bake_size",), "gltf": ("bake_size",),
    "obj": ("smoothing", "bake_size"), "3mf": ("unit",),
    "ply": ("binary", "triangles"),
}


class FormatError(ValueError):
    """Формата нет или он не читается/не пишется; текст — для агента, с рецептом."""


def format_of(name):
    """Имя файла или формат ('model.GLB', '.glb', 'glb') → 'glb' (без точки, строчными)."""
    s = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    i = s.rfind(".")
    return (s[i + 1:] if i >= 0 else s).lower()


def check_format(fmt, write=False):
    """Формат → имя без точки; нет такого — `FormatError` с рецептом (текст для агента)."""
    f = format_of(fmt)
    if f in MISSING_FORMATS:
        raise FormatError(MISSING_FORMATS[f])
    набор = WRITE_FORMATS if write else READ_FORMATS
    if f not in набор:
        raise FormatError("unknown file type %r; %s" % ("." + f, ", ".join("." + x for x in набор)))
    return f


def scene_inventory(scene, cont):
    """Report the actual contents, irrespective of how the objects were created."""
    with scene._process() as h:
        h.stress()
        h.stress_amount(scene.node_count / 16)
        objects = lights = cameras = geometry = 0
        for node in scene.iter_nodes(cont):
            if node is not cont:
                objects += 1
                geometry += _m.is_geometry(node.payload)
                lights += isinstance(node.payload, _m.Light)
                cameras += isinstance(node.payload, _m.Camera)
        active = scene.active_camera()
        axes = _scene.container_axes(cont)
        return (objects, geometry, cameras, lights, active.name if active else 'none', scene.unit,
                '/'.join(axes[k] for k in ('x', 'y', 'z')), type(scene.environment).__name__)


def assembly_text(mode, before, after, renamed=(), report=None):
    labels = ('nodes', 'geometry', 'cameras', 'lights', 'active camera', 'm/unit', 'axes', 'environment')
    changes = ['%s %s' % (key, b if a == b else '%s → %s' % (a, b))
               for key, a, b in zip(labels, before, after)]
    if renamed:
        changes.append('renamed %d (%s)' % (len(renamed), ', '.join('%s → %s' % pair for pair in renamed[:5])))
    if report:
        changes.extend('%s: %s' % pair for pair in report.skipped if pair[0].startswith(('source scale', 'file axes')))
    return '%s: %s' % (mode, ', '.join(changes))


def name_branches(scene, cont, roots, requested=''):
    """Only incoming nodes get new names. Links refer to nodes, not the spelling."""
    with scene._process() as h:
        h.stress()
        h.stress_amount(scene.node_count / 16)
        h.charge(256 * scene.node_count)
        added = [node for root in roots for node in scene.iter_nodes(root)]
        ids = {node.id for node in added}
        taken = {node.name for node in scene.iter_nodes(cont) if node.id not in ids}
        suffixes = {}
        renamed = []
        for node in added:
            base = (requested if node is added[0] and requested else node.name) or 'object'
            name = base
            k = suffixes.get(base, 0)
            while name in taken:
                h.stress()
                k += 1
                name = '%s.%03d' % (base, k)
            suffixes[base] = k
            taken.add(name)
            if name != node.name:
                renamed.append((node.name, name))
                node.name = name
        return renamed


def copy_object(scene, obj):
    """Clone through the object codec on the caller's process, including both passes."""
    with scene._process() as h, h.transaction():
        record = _m.dump_object(obj, h=h)
        result = _m.load_object(record, h=h)
        h.release(len(record))
        return result


def append_m3d(scene, cont, data, *, group=False, name=None):
    """Append editable branches, keeping authored transforms and all external references internal."""
    with scene.appending(cont):
        start = len(cont.children)
        result = _m.decode_m3d(data, scene=scene, parent=cont)
        roots = cont.children[start:]
        # Unwrap only an untransformed mask container. A user's empty named world is a real object.
        if len(roots) == 1 and _scene.is_mask_container(roots[0]):
            wrapper = roots[0]
            if _scene.container_axes(wrapper) != _scene.container_axes(cont):
                raise _m.MalformedError("another axes table: restore as a separate scene with replace=True")
            if _scene.can_unwrap(wrapper):
                roots = list(wrapper.children)
                with scene.edit():
                    for child in roots:
                        scene.set_parent(child, cont)
                    scene.remove_node(wrapper)
        if group and len(roots) > 1:
            roots = [scene.group(roots, name=name or 'import', parent=cont)]
        renamed = name_branches(scene, cont, roots, name or '')
        return roots, renamed, result.report


def import_file(scene, data, fmt, resources=None, name=None, up=None, container=None, *, smoothing=None):
    """Байты файла формата `fmt` → узлы под контейнером масок, с поправкой осей формата.

    up — None (по формату: glb/gltf/3mf — 'y', прочие — 'z'), 'y' (файл Y-вверх: под обёртку
    с `file_fix()`) или 'z' (как есть). → (root, report): root — обёртка (Y-вверх) или корень
    прочитанного (None, если файл пуст); report — отчёт кодека либы.
    Внутри `scene.edit()` расходует общий запас правки. Позы новых узлов — `Pose.read`."""
    f = check_format(fmt)
    if smoothing is not None and (f != "obj" or smoothing not in ("number", "mask")):
        raise FormatError("smoothing applies only to OBJ: number (default) or mask")
    if up is None:
        up = "y" if f in Y_UP_FORMATS else "z"
    up = str(up).lower()
    if up not in ("y", "z"):
        raise FormatError("up is 'z' (as is) or 'y' (the file is Y-up: turn it Z-up)")
    формат = _m.FORMATS[f]
    cont = container if container is not None else _scene.container(scene)
    имя = name or "import"
    if f == "m3d":
        roots, renamed, report = append_m3d(scene, cont, bytes(data), group=True, name=name)
        if renamed:
            report.note("renamed nodes", len(renamed))
        return (roots[0] if roots else None), report
    with scene.appending(cont):
        родитель = cont
        if up == "y":
            with scene.edit():
                родитель = scene.add_empty(name=_scene.unique_name(scene, имя + "_import", cont),
                                           parent=cont, rotation=_axes.file_fix())
        кв = {"scene": scene, "parent": родитель, "name": имя}
        if smoothing is not None:
            кв["smoothing"] = smoothing
        if f == "dxf":
            # Nodes under the mask container use the mask coordinates.
            # The optional Y-up wrapper already accounts for the user override.
            кв["axes"] = scene.axes
        if формат.multi:
            кв["resources"] = _m.Resolver(resources if resources is not None else {}, h=scene.h)
        res = формат.decode(bytes(data), **кв)
        if res.root is None and родитель is not cont:
            with scene.edit():
                scene.remove_node(родитель)
            return None, res.report
        root = родитель if родитель is not cont else res.root
        if root is not None:
            renamed = name_branches(scene, cont, [root])
            if renamed:
                res.report.note("renamed incoming nodes", len(renamed))
        return root, res.report


def export_file(scene, fmt, node=None, name="scene", report=None, container=None, **options):
    """Сцена (или узел `node`) → формат `fmt`, с поворотом контейнера в оси файла для glb/gltf/3mf.

    options: binary (ply; glb/gltf — по формату), triangles (ply, по умолчанию False),
    smoothing (obj, 'number'), bake_size (glTF/obj, 1024), unit (3mf).
    → bytes или результат кодера либы (`.files` {имя: bytes}, `.main`, `.report`).
    У gltf и obj рядом лежат .bin / .mtl / текстуры. У SAT главный файл один.
    report — `micro3d.Report` для пропущенного."""
    f = check_format(fmt, write=True)
    valid = EXPORT_OPTIONS.get(f, ())
    if f == "stl":
        valid = ("tolerance", "angular_tolerance")
    elif f == "dxf":
        valid = ("tolerance",)
    invalid = sorted(set(options).difference(valid))
    if invalid:
        raise FormatError("%s: unsupported export options %s. Available: %s" %
                          (f, ", ".join(invalid), ", ".join(valid) or "none"))
    for flag in ("binary", "triangles"):
        if flag in options and not isinstance(options[flag], bool):
            raise FormatError("%s must be a boolean" % flag)
    cont = container if container is not None else _scene.container(scene)
    корень = node if node is not None else cont
    if f == "m3d":
        return _m.encode_m3d(scene, node=корень, report=report)
    if f in ("glb", "gltf"):
        with _views.in_lib_axes(scene, cont, axes="file"):
            return _m.encode_gltf(scene, node=корень, binary=(f == "glb"), name=name,
                                  bake_size=options.get("bake_size", 1024), report=report)
    if f == "3mf":
        with _views.in_lib_axes(scene, cont, axes="file"):
            return _m.encode_3mf(scene, node=корень, unit=options.get("unit"), report=report)
    if f == "obj":
        return _m.encode_obj_files(scene, node=корень, name=name,
                                   smoothing=options.get("smoothing", "number"),
                                   bake_size=options.get("bake_size", 1024))
    if f == "stl":
        return _m.encode_stl(scene, node=корень, tolerance=options.get("tolerance"),
                             angular_tolerance=options.get("angular_tolerance"), report=report)
    if f == "ply":
        return _m.encode_ply(scene, node=корень, binary=options.get("binary", True),
                             triangles=options.get("triangles", False), report=report)
    if f == "sat":
        return _m.encode_sat(scene, node=корень)
    tolerance = options.get("tolerance")
    return _m.FORMATS[f].encode(scene, node=корень, name=name, report=report, axes=scene.axes,
                                 tolerance=.01 if tolerance is None else tolerance)
