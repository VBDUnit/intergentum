# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.three_ds — 3D Studio `.3ds`, ТОЛЬКО импорт (АРХ_IO §6): дерево чанков (id u16, длина u32 —
вместе с заголовком), редактор 0x3D3D: объекты (меши, лампы, камеры), материалы 0xAFFF.

Меши в `.3ds` лежат в МИРОВЫХ координатах (локальная матрица 0x4160 — справка), ось Z вверх: у нас
Y вверх — (x, y, z) → (x, z, −y). Группы сглаживания 0x4150 — маски (как у нас, Макс). Грани —
треугольники; группы материалов 0x4130 — номер под-материала (несколько — MultiMaterial). UV
0x4140 — на вершину (v вверх, как у нас). Ключевой кадровик 0xB000 (иерархия, анимация) — пропуск
с отчётом. Единицы файла не записаны — как есть (отчёт).
"""
import math
import struct
import array as _array

from ..core.errors import DecodeError, MalformedError, UnsupportedError
from ..core.linalg import Quat, Vec3
from ..image.decode import decode_image
from .common import Format, ImportResult, Report, Resolver, as_bytes, file_frame, register, unchecked_groups
from ..materials.mapping import UVMap
from ..materials.material import MultiMaterial, StandardMaterial
from ..materials.texture import ImageTexture
from ..mesh.geometry import PolyMesh
from ..scene.cameras import PerspectiveCamera
from ..scene.entity import Empty
from ..scene.lights import PointLight, SpotLight
from ..scene.scene import Scene

_MAIN, _EDIT, _OBJ, _MESH, _VERT, _FACE, _FMAT, _UV, _SMOOTH = (0x4D4D, 0x3D3D, 0x4000, 0x4100, 0x4110,
                                                               0x4120, 0x4130, 0x4140, 0x4150)
_LIGHT, _SPOT, _CAM, _MAT, _KEYF = 0x4600, 0x4610, 0x4700, 0xAFFF, 0xB000
_P_CHUNKS = 1_000_000          # чанков в файле: норма сотни-тысячи, тяжело 10⁵ → ×10


def _chunks(data, start, end, h):
    """Дети чанка: [(id, начало данных, конец)] — длина проверена против родителя."""
    out = []
    p = start
    while p + 6 <= end:
        cid, ln = struct.unpack_from("<HI", data, p)
        if ln < 6 or p + ln > end:
            raise MalformedError("3DS: chunk 0x%04X of length %d past its parent" % (cid, ln))
        out.append((cid, p + 6, p + ln))
        p += ln
        h.stress()
    h.fear_total("3ds_chunks", len(out), _P_CHUNKS)
    return out


def _cstr(data, p, end):
    q = data.find(b"\0", p, end)
    if q < 0:
        raise MalformedError("3DS: name without a terminating zero")
    return data[p:q].decode("latin-1"), q + 1


def _f(data, p, n, end, what):
    if p + 4 * n > end:
        raise MalformedError("3DS: %s past the chunk" % what)
    v = struct.unpack_from("<%df" % n, data, p)
    if not all(math.isfinite(x) for x in v):
        raise MalformedError("3DS: %s — non-finite numbers" % what)
    return v


def _to(fr):
    """Точка файла (Z вверх) → оси сцены одной таблицей (АРХ_ОСИ §5): у Y-сцены — (x, z, −y), у Z — как есть."""
    if fr.identity:
        return lambda x, y, z: (x, y, z)
    return lambda x, y, z: fr.vector((x, y, z))


def _color(data, s, e, h):
    """Цвет из подчанков 0x0010 (float) / 0x0011 (u8), линейный — первый найденный (без гаммы)."""
    lin = None
    for cid, cs, ce in _chunks(data, s, e, h):
        if cid in (0x0010, 0x0013):
            c = _f(data, cs, 3, ce, "color")
            if cid == 0x0013 or lin is None:
                lin = c
        elif cid in (0x0011, 0x0012):
            if cs + 3 > ce:
                raise MalformedError("3DS: u8 color past the chunk")
            c = tuple(b / 255.0 for b in data[cs:cs + 3])
            if cid == 0x0012 or lin is None:
                lin = c
    return lin


def _percent(data, s, e, h):
    for cid, cs, ce in _chunks(data, s, e, h):
        if cid == 0x0030 and cs + 2 <= ce:
            return struct.unpack_from("<H", data, cs)[0] / 100.0
        if cid == 0x0031:
            return _f(data, cs, 1, ce, "percent")[0] / 100.0
    return None


def _material(data, s, e, h, rep, res):
    name = "material"
    kw = {}
    tex = None
    alpha = 1.0
    for cid, cs, ce in _chunks(data, s, e, h):
        if cid == 0xA000:
            name, _p = _cstr(data, cs, ce)
        elif cid == 0xA020:
            c = _color(data, cs, ce, h)
            if c is not None:
                kw["base_color"] = c
        elif cid == 0xA040:
            sh = _percent(data, cs, ce, h)
            if sh is not None:
                kw["roughness"] = max(0.0, min(1.0, 1.0 - sh))
        elif cid == 0xA050:
            t = _percent(data, cs, ce, h)
            if t is not None:
                alpha = max(0.0, min(1.0, 1.0 - t))
        elif cid == 0xA200:
            fn, us, vs, uo, vo = None, 1.0, 1.0, 0.0, 0.0
            for sid, ss, se in _chunks(data, cs, ce, h):
                if sid == 0xA300:
                    fn, _p = _cstr(data, ss, se)
                elif sid in (0xA354, 0xA356, 0xA358, 0xA35A):
                    v = _f(data, ss, 1, se, "map scale/offset")[0]
                    if sid == 0xA354:
                        us = v
                    elif sid == 0xA356:
                        vs = v
                    elif sid == 0xA358:
                        uo = v
                    else:
                        vo = v
            if fn:
                try:
                    img = decode_image(res(fn), h=h)
                    mp = UVMap(tiling=(us, vs), offset=(uo, vo)) if (us, vs, uo, vo) != (1.0, 1.0, 0.0, 0.0) else None
                    tex = ImageTexture(img, mapping=mp, h=h)
                except (MalformedError, UnsupportedError, DecodeError) as ex:
                    rep.skip('map %s of material "%s"' % (fn, name), str(ex)[:120])
        elif cid in (0xA010, 0xA030):
            pass                                      # фоновый/бликовый цвета — PBR их не держит
    bc = kw.pop("base_color", (0.8, 0.8, 0.8))
    kw["base_color"] = tex if tex is not None else (bc[0], bc[1], bc[2], alpha)
    return StandardMaterial(name=name, alpha_mode="BLEND" if alpha < 1.0 else "OPAQUE", **kw)


def _mesh(data, s, e, h, rep, name, conv):
    verts = uv = faces = smooth = None
    groups = []
    for cid, cs, ce in _chunks(data, s, e, h):
        if cid == _VERT:
            if cs + 2 > ce:
                raise MalformedError("3DS: vertices without a count")
            n = struct.unpack_from("<H", data, cs)[0]
            v = _f(data, cs + 2, 3 * n, ce, "vertices")
            verts = _array.array("f")
            for i in range(n):
                verts.extend(conv(v[3 * i], v[3 * i + 1], v[3 * i + 2]))
        elif cid == _UV:
            if cs + 2 > ce:
                raise MalformedError("3DS: UV without a count")
            n = struct.unpack_from("<H", data, cs)[0]
            uv = _array.array("f", _f(data, cs + 2, 2 * n, ce, "UV"))
        elif cid == _FACE:
            if cs + 2 > ce:
                raise MalformedError("3DS: faces without a count")
            n = struct.unpack_from("<H", data, cs)[0]
            p = cs + 2
            if p + 8 * n > ce:
                raise MalformedError("3DS: faces past the chunk")
            raw = struct.unpack_from("<%dH" % (4 * n), data, p)
            faces = [(raw[4 * i], raw[4 * i + 1], raw[4 * i + 2]) for i in range(n)]
            h.stress_amount(n / 256.0)
            for sid, ss, se in _chunks(data, p + 8 * n, ce, h):
                if sid == _FMAT:
                    mn, q = _cstr(data, ss, se)
                    if q + 2 > se:
                        raise MalformedError("3DS: material group without a count")
                    k = struct.unpack_from("<H", data, q)[0]
                    if q + 2 + 2 * k > se:
                        raise MalformedError("3DS: material group past the chunk")
                    groups.append((mn, struct.unpack_from("<%dH" % k, data, q + 2)))
                elif sid == _SMOOTH:
                    if ss + 4 * n > se:
                        raise MalformedError("3DS: smoothing groups past the chunk")
                    smooth = list(struct.unpack_from("<%dI" % n, data, ss))
    if verts is None or not faces:
        rep.skip('object "%s"' % name, "mesh without vertices or faces")
        return None, []
    vc = len(verts) // 3
    for f in faces:
        if max(f) >= vc:
            raise MalformedError('3DS: "%s" — vertex index %d past %d' % (name, max(f), vc))
    mid = [0] * len(faces)
    names = []
    for mn, ids in groups:
        if mn not in names:
            names.append(mn)
        k = names.index(mn)
        for fi in ids:
            if fi >= len(faces):
                raise MalformedError('3DS: group "%s" — face %d past %d' % (mn, fi, len(faces)))
            mid[fi] = k
    ch = None
    if uv is not None:
        if len(uv) != 2 * vc:
            rep.skip("UV «%s»" % name, "UV count ≠ vertex count")
        else:
            ch = {"uv": (2, uv)}
    pm = PolyMesh.from_faces(h, verts, vc, [list(f) for f in faces], smoothing=smooth,
                             material_id=mid if len(names) > 1 else None, channels=ch)
    return pm, names


def decode_3ds(data, scene=None, name="3ds", limits=None, parent=None, resources=None):
    """`.3ds` (байты) → `ImportResult`: меши (группы сглаживания, материалы, UV), лампы, камеры;
    карты — через `resources`."""
    data = as_bytes(data, "decode_3ds")
    if scene is None:
        scene = Scene(limits)
    with scene.appending(parent if parent is not None else scene.root):
        h = scene.h
        rep = Report()
        h.stress()
        h.stress_amount(len(data) / 4096.0)
        h.charge(len(data))
        res = resources if isinstance(resources, Resolver) else Resolver(resources, h)
        if len(data) < 6:
            raise MalformedError("3DS: truncated header")
        cid, ln = struct.unpack_from("<HI", data, 0)
        if cid != _MAIN:
            raise MalformedError("not 3DS (no main chunk 0x4D4D)")
        if ln > len(data) or ln < 6:
            raise MalformedError("3DS: main chunk length %d ≠ file %d" % (ln, len(data)))
        top = scene.add(Empty(name), parent, name)
        conv = _to(file_frame(rep, "3DS", "Z", scene.axes))     # 3DS — Z вверх (Макс)
        mats = {}
        objs = []
        for cid, cs, ce in _chunks(data, 6, ln, h):
            if cid == _EDIT:
                with h.descend():
                    for sid, ss, se in _chunks(data, cs, ce, h):
                        if sid == _MAT:
                            m_ = _material(data, ss, se, h, rep, res)
                            mats[m_.name] = m_
                        elif sid == _OBJ:
                            objs.append((ss, se))
            elif cid == _KEYF:
                rep.skip("keyframer 0xB000", "hierarchy and animation — after the animation subsystem")
        made = 0
        for ss, se in objs:
            nm, p = _cstr(data, ss, se)
            for oid, os_, oe in _chunks(data, p, se, h):
                if oid == _MESH:
                    pm, names = _mesh(data, os_, oe, h, rep, nm, conv)
                    if pm is None:
                        continue
                    subs = []
                    for mn in names:
                        if mn not in mats:
                            rep.skip("material %s" % mn, "not in the file — gray")
                            mats[mn] = StandardMaterial(name=mn)
                        subs.append(mats[mn])
                    mat = (MultiMaterial(subs, name=nm) if len(subs) > 1 else (subs[0] if subs else None))
                    scene.add_body(pm, parent=top, name=nm, material=mat)
                    made += 1
                elif oid == _LIGHT:
                    pos = conv(*_f(data, os_, 3, oe, "light position"))
                    col = _color(data, os_ + 12, oe, h) or (1.0, 1.0, 1.0)
                    spot = [c for c in _chunks(data, os_ + 12, oe, h) if c[0] == _SPOT]
                    if spot:
                        _sid, ss2, se2 = spot[0]
                        tgt = conv(*_f(data, ss2, 3, se2, "spot target"))
                        hot, fall = _f(data, ss2 + 12, 2, se2, "cones")
                        lt = SpotLight(intensity=1.0, color=col, cone_inner=math.radians(min(hot, fall) / 2.0),
                                       cone_outer=math.radians(max(hot, fall) / 2.0))
                        nd = scene.add_light(lt, parent=top, name=nm, translation=Vec3(*pos))
                        _aim(scene, nd, pos, tgt)
                    else:
                        scene.add_light(PointLight(intensity=1.0, color=col), parent=top, name=nm,
                                        translation=Vec3(*pos))
                    rep.note('light "%s": intensity 1 cd (in 3DS — a unitless multiplier)' % nm)
                    made += 1
                elif oid == _CAM:
                    v = _f(data, os_, 8, oe, "camera")
                    pos, tgt = conv(*v[0:3]), conv(*v[3:6])
                    lens = v[7]
                    if not lens > 0:
                        raise MalformedError("3DS: camera focal length ≤ 0")
                    # фокус 3DS — у кадра 36 мм ПО ГОРИЗОНТАЛИ; у нас — высота кадра 24 мм (3:2)
                    nd = scene.add_camera(PerspectiveCamera(focal_mm=lens), parent=top, name=nm,
                                          translation=Vec3(*pos))
                    rep.note('camera "%s": focal length %g mm, frame 36×24 (aspect 3:2)' % (nm, lens))
                    _aim(scene, nd, pos, tgt)
                    made += 1
        rep.note("objects", made)
        rep.note("file units are not written — as is", 1)
        unchecked_groups(scene, top)        # группы файла — без FLOATING (детали врозь — замысел)
        return ImportResult(scene, top, rep)


def _aim(scene, nd, pos, tgt):
    """Повернуть узел −Z на цель (без связи: 3DS-цель — точка)."""
    d = Vec3(tgt[0] - pos[0], tgt[1] - pos[1], tgt[2] - pos[2])
    if d.length() > 0:
        scene.set_transform(nd, rotation=Quat.look_rotation(d.normalized(), scene.axes.up))


register(Format("3ds", (".3ds",), decode_3ds, None, multi=True))
