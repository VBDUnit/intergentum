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


def import_file(scene, data, fmt, resources=None, name=None, up=None, container=None):
    """Байты файла формата `fmt` → узлы под контейнером масок, с поправкой осей формата.

    up — None (по формату: glb/gltf/3mf — 'y', прочие — 'z'), 'y' (файл Y-вверх: под обёртку
    с `file_fix()`) или 'z' (как есть). → (root, report): root — обёртка (Y-вверх) или корень
    прочитанного (None, если файл пуст); report — отчёт кодека либы.
    Внутри `scene.edit()` не звать: правку делает сама. Позы новых узлов — `Pose.read`."""
    f = check_format(fmt)
    if up is None:
        up = "y" if f in Y_UP_FORMATS else "z"
    up = str(up).lower()
    if up not in ("y", "z"):
        raise FormatError("up is 'z' (as is) or 'y' (the file is Y-up: turn it Z-up)")
    формат = _m.FORMATS[f]
    cont = container if container is not None else _scene.container(scene)
    имя = name or "import"
    if f == "m3d":
        # Декодер может вернуть точку присоединения всего импорта. Узлы для позы и имени
        # берём из добавленных веток, сохраняя иерархию и локальные координаты файла.
        start = len(cont.children)
        res = формат.decode(bytes(data), scene=scene, parent=cont)
        roots = cont.children[start:]
        if len(roots) > 1:
            root = scene.group(roots, name=_scene.unique_name(scene, имя, cont), parent=cont)
        elif roots:
            root = roots[0]
            root.name = _scene.unique_name(scene, root.name, cont, exclude=root)
        else:
            root = None
        return root, res.report
    родитель = cont
    if up == "y":
        with scene.edit():
            родитель = scene.add_empty(name=_scene.unique_name(scene, имя + "_import", cont),
                                       parent=cont, rotation=_axes.file_fix())
    кв = {"scene": scene, "parent": родитель, "name": имя}
    if формат.multi:
        кв["resources"] = _m.Resolver(resources if resources is not None else {})
    res = формат.decode(bytes(data), **кв)
    if res.root is None and родитель is not cont:
        with scene.edit():
            scene.remove_node(родитель)
        return None, res.report
    return (родитель if родитель is not cont else res.root), res.report


def export_file(scene, fmt, node=None, name="scene", report=None, container=None, **options):
    """Сцена (или узел `node`) → формат `fmt`, с поворотом контейнера в оси файла для glb/gltf/3mf.

    options: binary (ply; glb/gltf — по формату), triangles (ply, по умолчанию True),
    smoothing (obj, 'number'), bake_size (glTF/obj, 1024), unit (3mf).
    → bytes или результат кодера либы (`.files` {имя: bytes}, `.main`, `.report`).
    У gltf и obj рядом лежат .bin / .mtl / текстуры. У SAT главный файл один.
    report — `micro3d.Report` для пропущенного."""
    f = check_format(fmt, write=True)
    cont = container if container is not None else _scene.container(scene)
    корень = node if node is not None else cont
    if f == "m3d":
        return _m.encode_m3d(scene, node=корень)
    if f in ("glb", "gltf"):
        with _views.in_lib_axes(scene, cont, axes="file"):
            return _m.encode_gltf(scene, node=корень, binary=(f == "glb"), name=name,
                                  bake_size=options.get("bake_size", 1024), report=report)
    if f == "3mf":
        with _views.in_lib_axes(scene, cont, axes="file"):
            return _m.encode_3mf(scene, node=корень, unit=options.get("unit"))
    if f == "obj":
        return _m.encode_obj_files(scene, node=корень, name=name,
                                   smoothing=options.get("smoothing", "number"),
                                   bake_size=options.get("bake_size", 1024))
    if f == "stl":
        return _m.encode_stl(scene, node=корень)
    if f == "ply":
        return _m.encode_ply(scene, node=корень, binary=options.get("binary", True),
                             triangles=options.get("triangles", True))
    if f == "sat":
        return _m.encode_sat(scene, node=корень)
    return _m.encode_dxf(scene, node=корень)
