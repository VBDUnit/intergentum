# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.m3d — свой формат сцены без потерь (АРХ_IO §2): агент сохраняет сцену и продолжает с того же
места — генераторы параметрами, стеки модификаторов и CAD-фич параметрически, меши всеми колонками,
материалы графами, общие объекты — по ссылке (тождество переживает круг), короткие имена граней.

Объявление вместо отражения: сохраняемый класс объявляет `persist` (имена аргументов конструктора,
значения — в одноимённых атрибутах или входах узла графа) или `persist_args()`; необязательно —
`persist_set` (публичные атрибуты, которые пользователь ставит после создания), `persist_node_ids`
(аргументы — номера узлов сцены: пересчитываются), `persist_h` (имя аргумента для существа),
`persist_build(args, h, report)` (classmethod: собрать НЕ конструктором, а публичным строителем).
Загрузка — ВЫЗОВ конструктора (проверки работают на враждебном файле так же, как на вызове
пользователя); тип — только имя из реестра `io.m3d_registry` (не путь импорта).

Контейнер: `M3D\\0` + версия u32 + длина JSON u32 + JSON (UTF-8, добит пробелами до 4) + длина BIN
u32 + BIN (массивы и байты, little-endian, выравнивание 4) — как GLB. `text=True` — один JSON,
двоичное — base64.
"""
import array as _array
import base64
import enum as _enum
import binascii
import json
import math
import struct

from ..core.constants import LITTLE_ENDIAN
from ..core.persist import persist_args_of, _persist_get  # noqa: F401 — объявление аргументов (одно на либу)
from ..core.errors import DecodeError, MalformedError, UnsupportedError
from ..core.limits import _builder_h
from ..core.linalg import Mat4, Quat, Vec3
from ..render.scene_post import scene_post_from_specs, scene_post_spec
from .common import Format, ImportResult, Report, as_bytes, export_frames, json_guarded, register
from .m3d_registry import CLASSES, CONSTANTS, ENUMS, NAME_OF, VALUE_CODECS
from ..scene.entity import Empty, Node, _shadow_flags
from ..scene.scene import Scene

MAGIC = b"M3D\0"
VERSION = 1

_P_OBJECTS = 1_000_000     # объектов в таблице: норма десятки-тысячи, тяжело 10⁵ → ×10
_P_NODES = 1_000_000       # узлов сцены: так же
_P_ARRAY = 1 << 31         # элементов одного массива: тяжело 2·10⁸ → ×10
_TYPECODES = "bBhHiIlLqQfd"
_FIXED = {1: ("b", "B"), 2: ("h", "H"), 4: ("i", "I"), 8: ("q", "Q")}
_BIG = not LITTLE_ENDIAN


class _NodeIds(tuple):
    """Номера узлов файла (значение `persist_node_ids`) — пишется тегом `$nid`."""
    __slots__ = ()


class _Outside(Exception):
    """Ссылка на узел вне сохраняемого поддерева (ловится на уровне связи — пропуск в отчёт)."""


# ─────────────────────────────────────────────────────────────────────────────
# Запись
# ─────────────────────────────────────────────────────────────────────────────

class _Writer:
    def __init__(self, h, text, scene=None, report=None):
        self.h = h
        self.text = text
        self.scene = scene
        self.report = report if report is not None else Report()
        self.objects = []          # записи таблицы объектов
        self.index = {}            # id(объект) → номер записи
        self.keep = []             # держим объекты живыми, пока пишем (id не переиспользуется)
        self.busy = set()          # объекты в работе: ссылка на них — кольцо
        self.bin = bytearray()
        self.node_index = {}       # id(Node) → номер узла в файле
        self.id_index = {}         # Node.id → номер узла в файле
        self.fonts = scene._fonts if scene is not None else None

    # — двоичные куски —
    def _blob(self, raw):
        h = self.h
        h.charge(len(raw))
        if self.text:
            return {"b64": base64.b64encode(raw).decode("ascii")}
        off = len(self.bin)
        self.bin += raw
        self.bin += b"\0" * (-len(self.bin) % 4)
        return {"o": off, "n": len(raw)}

    def _array(self, a):
        if a.typecode not in _TYPECODES:
            raise UnsupportedError("m3d: an array with code %r is not saved" % a.typecode)
        self.h.stress_amount(len(a) / 4096.0)
        b = _array.array(a.typecode, a) if _BIG else a
        if _BIG:
            b.byteswap()
        d = {"$a": a.typecode, "z": a.itemsize, "c": len(a)}
        d.update(self._blob(b.tobytes()))
        return d

    # — значения —
    def value(self, v):
        h = self.h
        h.stress()
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, _enum.Enum):
            en = type(v).__name__
            if ENUMS.get(en) is not type(v):
                raise UnsupportedError("m3d: enumeration %s is not saved" % en)
            return {"$e": en, "v": v.value}
        if isinstance(v, int):
            return v
        if isinstance(v, float):
            if math.isfinite(v):
                return v
            return {"$f": "nan" if v != v else ("inf" if v > 0 else "-inf")}
        for cname, c in CONSTANTS.items():
            if v is c:
                return {"$c": cname}
        if self.fonts is not None and v is self.fonts:
            return {"$fonts": 1}
        if isinstance(v, list):
            return [self.value(x) for x in v]
        if isinstance(v, _NodeIds):
            return {"$nid": list(v)}
        if isinstance(v, tuple):
            return {"$t": [self.value(x) for x in v]}
        if isinstance(v, dict):
            return {"$d": [[self.value(k), self.value(x)] for k, x in v.items()]}
        if isinstance(v, (set, frozenset)):
            items = [self.value(x) for x in v]
            items.sort(key=lambda x: json.dumps(x, sort_keys=True))
            return {"$s": items}
        if isinstance(v, _array.array):
            return self._array(v)
        if isinstance(v, (bytes, bytearray)):
            d = {"$b": 1}
            d.update(self._blob(bytes(v)))
            return d
        if isinstance(v, Vec3):
            return {"$v3": [v.x, v.y, v.z]}
        if isinstance(v, Quat):
            return {"$q": [v.x, v.y, v.z, v.w]}
        if isinstance(v, Mat4):
            return {"$m4": list(v.m)}
        if isinstance(v, Node):
            k = self.node_index.get(id(v))
            if k is None:
                raise _Outside(v.name)
            return {"$n": k}
        return {"$r": self.obj(v)}

    def obj(self, o):
        k = self.index.get(id(o))
        if k is not None:
            return k
        codec = VALUE_CODECS.get(type(o))
        name = NAME_OF.get(codec or type(o))
        if name is None:
            raise UnsupportedError("m3d: object %s is not saved (the class is not in the m3d registry)" % type(o).__name__)
        if id(o) in self.busy:
            raise MalformedError("m3d: a reference ring through %s" % type(o).__name__)
        self.busy.add(id(o))
        h = self.h
        with h.descend():
            args, sets = (codec.encode(o, h), {}) if codec else persist_args_of(o)
            for key in getattr(type(o), "persist_node_ids", ()):
                args[key] = self._node_ids(args.get(key))
            entry = {"t": name, "a": {k2: self.value(v2) for k2, v2 in args.items()}}
            if sets:
                entry["s"] = {k2: self.value(v2) for k2, v2 in sets.items()}
        self.busy.discard(id(o))
        h.charge(256)
        self.objects.append(entry)        # после зависимостей: ссылки — только назад
        self.keep.append(o)
        k = self.index[id(o)] = len(self.objects) - 1
        return k

    def _node_ids(self, ids):
        if ids is None:
            return None
        out = []
        for nid in ids:
            k = self.id_index.get(nid)
            if k is None:
                self.report.skip("link to node #%s" % nid, "node outside the saved subtree")
                continue
            out.append(k)
        return _NodeIds(sorted(out))

    # — контейнер —
    def finish(self, doc):
        js = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.h.charge(len(js))
        if self.text:
            return js
        js += b" " * (-len(js) % 4)
        self.h.charge(16 + len(js) + len(self.bin))
        return b"".join((MAGIC, struct.pack("<II", VERSION, len(js)), js,
                         struct.pack("<I", len(self.bin)), self.bin))


def _preorder(start, h):
    """Узлы поддерева прямым обходом, дети по порядку."""
    out = []
    stack = [start]
    while stack:
        nd = stack.pop()
        h.stress()
        out.append(nd)
        stack.extend(reversed(nd.children))
    return out


def _selection(scene, nodes, selection, h):
    """Retain local coordinate frames, without copying unselected geometry or siblings."""
    selected = set()
    for nd in selection:
        h.stress()
        if not isinstance(nd, Node) or nd._scene is not scene or nd is scene.root:
            raise MalformedError("m3d: select attached objects in the current scene")
        selected.add(nd)
    if not selected:
        raise MalformedError("m3d: no objects selected")
    h.charge(160 * len(nodes))
    included = set(selected)
    for nd in reversed(nodes):
        if nd in included:
            included.add(nd.parent)
    subset = [nd for nd in nodes if nd in included]
    if len(subset) + 1 != len(included) or scene.root not in included:
        raise MalformedError("m3d: selection contains a detached object")
    return subset, included - selected


def _encode_scene(w, scene, node, selection):
    h = w.h
    parents = export_frames(scene, node)
    start = node if node is not None else scene.root
    nodes = [n for n in _preorder(start, h) if n is not scene.root]
    frames = set()
    if selection is not None:
        if node is not None:
            raise MalformedError("m3d: choose a subtree or an exact selection")
        nodes, frames = _selection(scene, nodes, selection, h)
    elif parents:
        frames = set(parents)
        nodes[:0] = reversed(parents)
    for k, nd in enumerate(nodes):
        w.node_index[id(nd)] = k
        w.id_index[nd.id] = k
    rows = []
    for nd in nodes:
        par = w.node_index.get(id(nd.parent), -1)
        payload = nd.payload
        material = nd.material
        if nd in frames:
            if not isinstance(payload, Empty):
                payload = Empty(nd.name)
            material = None
        t, r, s = nd.translation, nd.rotation, nd.scale
        row = {"name": nd.name, "parent": par,
               "t": [t.x, t.y, t.z], "r": [r.x, r.y, r.z, r.w], "s": [s.x, s.y, s.z],
               "p": w.value(payload), "m": w.value(material),
               "cs": bool(nd.cast_shadows), "rs": bool(nd.receive_shadows), "salt": nd.color_salt}
        rows.append(row)
    late = []                                    # связи — после узлов (они ссылаются на узлы)
    for k, nd in enumerate(nodes):
        con = nd._constraint
        if con is None:
            continue
        try:
            late.append([k, w.value(con)])
        except _Outside as e:
            w.report.skip("link of node %r" % nd.name, "target %r outside the saved subtree" % (e.args[0],))
    cam = scene.active_camera()
    if cam in frames:
        cam = None
    doc = {"m3d": VERSION, "kind": "scene", "unit": scene.unit,
           "objects": w.objects, "nodes": rows, "constraints": late,
           "camera": w.node_index.get(id(cam)) if cam is not None else None,
           "environment": w.value(scene.environment),
           "fonts": {k: w.value(v) for k, v in persist_args_of(scene.fonts)[0].items()},
           "names": _names_state(w, scene, [None if nd in frames else nd for nd in nodes] if frames else nodes),
           "check": scene.check.as_dict(),                 # настройки проверки сцены (ТЗ_MVP М2)
           "surfaces": scene.surfaces.as_dict()}           # настройки поверхностей (ТЗ_MVP М3)
    if not scene.auto_exposure or scene.exposure_compensation:
        doc["view_exposure"] = [scene.auto_exposure, scene.exposure_compensation]
    if scene.postprocess:
        doc["postprocess"] = w.value([scene_post_spec(effect) for effect in scene.postprocess])
    if not scene.axes.identity:
        doc["up"] = scene.up                                # оси сцены (АРХ_ОСИ §2): только не-Y — Y-файл прежний
    w.report.note("nodes", len(rows))
    w.report.note("objects", len(w.objects))
    return doc


def _names_state(w, scene, nodes):
    reg = scene.names                                 # сверка — при обращении
    per = []
    for k, nd in enumerate(nodes):
        if nd is None:
            continue
        nm = reg.node_names(nd)
        if nm:
            per.append([k, [[fid, nm[fid]] for fid in sorted(nm)]])
    return {"version": reg.version, "counter": reg.counter,
            "materials": [[a, b] for a, b in reg.material_shorts().items()], "nodes": per}


def encode_m3d(scene, node=None, text=False, report=None, *, selection=None):
    """Сцена (или поддерево `node`) → байты `.m3d` (`text=True` — читаемый JSON).
    `selection` сохраняет только выбранные узлы с пустыми группами для поз предков."""
    with scene._process() as h, h.transaction():
        with h.scope():
            w = _Writer(h, text, scene, report)
            try:
                doc = _encode_scene(w, scene, node, selection)
            except _Outside as e:
                raise MalformedError("m3d: external target %r, export a common parent" % e.args[0]) from None
            if w.report.skipped and report is None:
                what, reason = w.report.skipped[0]
                raise MalformedError("m3d: %s: %s. Export a common parent or supply a report for lossy export."
                                     % (what, reason))
            data = w.finish(doc)
        h.charge(len(data))
        return data


def dump_object(obj, text=False, h=None):
    """Любой сохраняемый объект (материал, генератор, стек…) → байты `.m3d` вида «object»."""
    h = _builder_h(h)
    with h.transaction():
        with h.scope():
            w = _Writer(h, text)
            root = w.value(obj)
            data = w.finish({"m3d": VERSION, "kind": "object", "objects": w.objects, "root": root})
        h.charge(len(data))
        return data


# ─────────────────────────────────────────────────────────────────────────────
# Чтение
# ─────────────────────────────────────────────────────────────────────────────

def _parse_container(data, h):
    h.stress()
    h.stress_amount(len(data) / 4096.0)
    h.charge(len(data))
    if data[:4] == MAGIC:
        if len(data) < 16:
            raise DecodeError("m3d: truncated header")
        ver, jl = struct.unpack_from("<II", data, 4)
        if ver > VERSION:
            raise UnsupportedError("m3d: version %d is newer than the reader (%d)" % (ver, VERSION))
        if ver < 1:
            raise DecodeError("m3d: version %d" % ver)
        if 12 + jl + 4 > len(data):
            raise DecodeError("m3d: JSON chunk past the end of the file")
        js = data[12:12 + jl]
        (bl,) = struct.unpack_from("<I", data, 12 + jl)
        bstart = 16 + jl
        if bstart + bl > len(data):
            raise DecodeError("m3d: BIN chunk past the end of the file")
        binv = memoryview(data)[bstart:bstart + bl]
        text = False
    elif data[:1] in (b"{", b" ", b"\n", b"\t", b"\r"):
        js = data
        binv = None
        text = True
    else:
        raise DecodeError("m3d: not an m3d file (no magic)")
    doc = json_guarded(js, h, "m3d")
    if not isinstance(doc, dict) or not isinstance(doc.get("m3d"), int):
        raise DecodeError("m3d: no version field")
    if doc["m3d"] > VERSION:
        raise UnsupportedError("m3d: version %d is newer than the reader (%d)" % (doc["m3d"], VERSION))
    return doc, binv, text, len(data) + len(js)


class _Reader:
    def __init__(self, h, binv, text, report, scene=None):
        self.h = h
        self.binv = binv
        self.text = text
        self.report = report
        self.built = []              # номер записи → объект
        self.nodes = None            # номер узла файла → Node (после постройки узлов)
        self.node_ids = None         # номер узла файла → id узла в сцене (известен заранее)
        self.scene = scene

    def _raw(self, d, what):
        h = self.h
        if self.text:
            s = d.get("b64")
            if not isinstance(s, str):
                raise DecodeError("m3d: %s without base64" % what)
            h.stress_amount(len(s) / 1024.0)
            h.charge(len(s))
            try:
                return base64.b64decode(s, validate=True)
            except (binascii.Error, ValueError):
                raise DecodeError("m3d: %s — broken base64" % what) from None
        o, n = d.get("o"), d.get("n")
        if not (type(o) is int and type(n) is int) or o < 0 or n < 0:
            raise DecodeError("m3d: %s — offset/length are not integers" % what)
        if self.binv is None or o + n > len(self.binv):
            raise DecodeError("m3d: %s refers past the BIN chunk" % what)
        h.charge(n)
        return bytes(self.binv[o:o + n])

    def _array(self, d):
        h = self.h
        tc, z, c = d.get("$a"), d.get("z"), d.get("c")
        if not isinstance(tc, str) or tc not in _TYPECODES or type(z) is not int or type(c) is not int or c < 0:
            raise DecodeError("m3d: array — code/size/length")
        h.strangeness(c, _P_ARRAY)
        if z not in _FIXED or (tc in "fd" and z != _array.array(tc).itemsize):
            raise DecodeError("m3d: array — element size %r" % (z,))
        raw = self._raw(d, "array")
        if len(raw) != c * z:
            raise DecodeError("m3d: array — %d bytes for %d×%d" % (len(raw), c, z))
        h.stress_amount(c / 4096.0)
        if _array.array(tc).itemsize == z:
            a = _array.array(tc)
            a.frombytes(raw)
        else:                                     # 'l'/'L' другой ширины на этой машине
            fixed = _FIXED[z][1 if tc.isupper() else 0]
            tmp = _array.array(fixed)
            tmp.frombytes(raw)
            if _BIG:
                tmp.byteswap()
            try:
                return _array.array(tc, tmp)
            except OverflowError:
                raise DecodeError("m3d: array %r does not fit this machine" % tc) from None
        if _BIG:
            a.byteswap()
        return a

    def value(self, v):
        h = self.h
        h.stress()
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, int):
            return v
        if isinstance(v, float):
            return v
        if isinstance(v, list):
            with h.descend():
                return [self.value(x) for x in v]
        if not isinstance(v, dict) or len(v) == 0:
            raise DecodeError("m3d: unknown value")
        with h.descend():
            return self._tagged(v)

    def _tagged(self, v):
        if "$r" in v:
            k = v["$r"]
            if type(k) is not int or not (0 <= k < len(self.built)):
                raise DecodeError("m3d: reference to object #%r forward or outside the table" % (k,))
            return self.built[k]
        if "$t" in v:
            return tuple(self._list(v["$t"]))
        if "$d" in v:
            out = {}
            for pair in self._list(v["$d"], raw=True):
                if not isinstance(pair, list) or len(pair) != 2:
                    raise DecodeError("m3d: dict — pairs")
                k = self.value(pair[0])
                try:
                    out[k] = self.value(pair[1])
                except TypeError:
                    raise DecodeError("m3d: dict key is not hashable") from None
            return out
        if "$s" in v:
            try:
                return frozenset(self._list(v["$s"]))
            except TypeError:
                raise DecodeError("m3d: set element is not hashable") from None
        if "$a" in v:
            return self._array(v)
        if "$b" in v:
            return self._raw(v, "bytes")
        if "$f" in v:
            f = v["$f"]
            if f not in ("nan", "inf", "-inf"):
                raise DecodeError("m3d: $f %r" % (f,))
            return float(f)
        if "$v3" in v:
            return Vec3(*self._nums(v["$v3"], 3))
        if "$q" in v:
            return Quat(*self._nums(v["$q"], 4))
        if "$m4" in v:
            return Mat4(self._nums(v["$m4"], 16))
        if "$e" in v:
            en = ENUMS.get(v["$e"]) if isinstance(v["$e"], str) else None
            if en is None:
                raise DecodeError("m3d: unknown enumeration %r" % (v["$e"],))
            try:
                return en(v.get("v"))
            except (ValueError, TypeError):
                raise DecodeError("m3d: %s — no value %r" % (v["$e"], v.get("v"))) from None
        if "$c" in v:
            c = CONSTANTS.get(v["$c"]) if isinstance(v["$c"], str) else None
            if c is None:
                raise DecodeError("m3d: unknown constant %r" % (v["$c"],))
            return c
        if "$fonts" in v:
            if self.scene is None:
                raise DecodeError("m3d: scene fonts outside a scene")
            return self.scene.fonts
        if "$n" in v:
            k = v["$n"]
            if self.nodes is None:
                raise DecodeError("m3d: node reference before the nodes are built")
            if type(k) is not int or not (0 <= k < len(self.nodes)):
                raise DecodeError("m3d: reference to node #%r outside the file" % (k,))
            return self.nodes[k]
        if "$nid" in v:                         # номера узлов (свет: include/exclude) → узлы
            if self.nodes is None:
                raise DecodeError("m3d: node numbers before the nodes are built")
            out = []
            for k in self._list(v["$nid"], raw=True):
                if type(k) is not int or not (0 <= k < len(self.nodes)):
                    raise DecodeError("m3d: node number #%r outside the file" % (k,))
                out.append(self.nodes[k])
            return out
        raise DecodeError("m3d: unknown value tag %r" % (sorted(v)[:3],))

    def _list(self, x, raw=False):
        if not isinstance(x, list):
            raise DecodeError("m3d: expected a list")
        self.h.stress_amount(len(x) / 256.0)
        return list(x) if raw else [self.value(e) for e in x]

    def _nums(self, x, n):
        if not isinstance(x, list) or len(x) != n or not all(type(e) in (int, float) for e in x):
            raise DecodeError("m3d: expected %d numbers" % n)
        return x

    def build(self, entry, i):
        h = self.h
        h.stress()
        if not isinstance(entry, dict) or not isinstance(entry.get("t"), str) or not isinstance(entry.get("a"), dict):
            raise DecodeError("m3d: object #%d — no type or arguments" % i)
        name = entry["t"]
        cls = CLASSES.get(name)
        if cls is None:
            raise UnsupportedError("m3d: unknown type %r (object #%d)" % (name, i))
        args = {}
        for k, v in entry["a"].items():
            args[k] = self.value(v)
        sets = entry.get("s") or {}
        if not isinstance(sets, dict):
            raise DecodeError("m3d: object #%d — field s" % i)
        allowed = getattr(cls, "persist_set", ())
        for k in sets:
            if k not in allowed:
                raise DecodeError("m3d: %s: attribute %r is not in persist_set" % (name, k))
        h.charge(256)
        try:
            builder = getattr(cls, "persist_build", None)
            if builder is not None:
                obj = builder(args, h, self.report)
            else:
                hk = cls.__dict__.get("persist_h")       # своё объявление: наследник может не брать h
                if hk is not None:
                    args[hk] = h
                obj = cls(**args)
            for k, v in sets.items():
                setattr(obj, k, self.value(v))
        except TypeError as e:
            raise DecodeError("m3d: %s: arguments do not fit (%s)" % (name, str(e)[:120])) from None
        return obj


def _needs_nodes(v):
    """Значение ссылается на узлы сцены ($n) — строится после узлов."""
    if isinstance(v, dict):
        if "$n" in v or "$nid" in v:
            return True
        return any(_needs_nodes(x) for x in v.values())
    if isinstance(v, list):
        return any(_needs_nodes(x) for x in v)
    return False


def decode_m3d(data, scene=None, name="m3d", limits=None, parent=None, *, scene_factory=None):
    """Байты `.m3d` → `ImportResult`. В новую сцену (по умолчанию) — со всем: окружение, активная
    камера, шрифты, короткие имена; в данную — узлы под `parent` (имена граней — реестром той сцены).
    `scene_factory(limits=...)` позволяет хосту создать свою пустую Scene для полной загрузки."""
    data = as_bytes(data, "decode_m3d")
    fresh = scene is None
    if scene_factory is not None:
        if not fresh or parent is not None or not callable(scene_factory):
            raise MalformedError("m3d: scene_factory is a callable for a new scene, without scene or parent")
        scene = scene_factory(limits=limits)
        if not isinstance(scene, Scene) or scene.root.children:
            raise MalformedError("m3d: scene_factory must return a new empty Scene")
    elif fresh:
        scene = Scene(limits)
    with scene._process() as h, scene.appending(parent or scene.root):
        rep = Report()
        doc, binv, text, scratch = _parse_container(data, h)
        if doc.get("kind") != "scene":
            raise DecodeError("m3d: a file of kind %r is not a scene (load_object)" % (doc.get("kind"),))
        objs, rows = doc.get("objects"), doc.get("nodes")
        if not isinstance(objs, list) or not isinstance(rows, list):
            raise DecodeError("m3d: no objects/nodes tables")
        h.strangeness(len(objs), _P_OBJECTS)
        h.strangeness(len(rows), _P_NODES)
        u = doc.get("unit", 1.0)
        if type(u) not in (int, float) or not (u > 0 and math.isfinite(u)):
            raise DecodeError("m3d: unit")
        up = doc.get("up", "Y")
        if up not in ("Y", "Z"):
            raise DecodeError('m3d: up — "Y" or "Z"')
        if fresh:
            exposure = doc.get("view_exposure", [True, 0.0])
            if (not isinstance(exposure, list) or len(exposure) != 2 or type(exposure[0]) is not bool
                    or type(exposure[1]) not in (int, float) or not -64 <= exposure[1] <= 64):
                raise DecodeError("m3d: view_exposure")
            scene.auto_exposure, scene.exposure_compensation = exposure
            scene.unit = float(u)
            scene.set_up(up)
        r = _Reader(h, binv, text, rep, scene)
        base = scene._next_id
        r.node_ids = [base + k for k in range(len(rows))]       # узлы строятся подряд — id известны
        nodes_v = [_row_check(row, k, len(rows)) for k, row in enumerate(rows)]
        late = []
        for i, e in enumerate(objs):
            if _needs_nodes(e):
                r.built.append(None)
                late.append(i)
            else:
                r.built.append(r.build(e, i))
        top = parent if parent is not None else scene.root
        used_salts = {n.color_salt for n in scene.iter_nodes()}     # соль узла — единственная в сцене (Д4)
        made = []
        pending = []                             # начинка, ссылающаяся на узлы, — после узлов
        for k, row in enumerate(nodes_v):
            if _needs_nodes(row["p"]) or _late_ref(row["p"], r):
                payload = None
                pending.append(k)
            else:
                payload = r.value(row["p"])
            mat = r.value(row["m"])
            par = top if row["parent"] < 0 else made[row["parent"]]
            nd = scene._mk_node(row["name"], payload, Vec3(*row["t"]), Quat(*row["r"]), Vec3(*row["s"]))
            if nd.id != r.node_ids[k]:
                raise MalformedError("m3d: internal — node id %d ≠ expected %d" % (nd.id, r.node_ids[k]))
            _shadow_flags(nd, row["cs"], row["rs"])
            sl = row.get("salt")                 # v1 без соли — свежая по порядку файла (выдала _mk_node)
            if type(sl) is int and sl >= 1 and sl not in used_salts:
                nd.color_salt = sl
                scene._next_salt = max(scene._next_salt, sl + 1)
            used_salts.add(nd.color_salt)
            if mat is not None:
                scene.set_material(nd, mat)
            scene._attach(nd, par)
            made.append(nd)
        r.nodes = made
        for i in late:
            r.built[i] = r.build(objs[i], i)
        for k in pending:
            made[k].payload = r.value(nodes_v[k]["p"])
        for pair in doc.get("constraints") or []:
            if not isinstance(pair, list) or len(pair) != 2 or type(pair[0]) is not int \
                    or not (0 <= pair[0] < len(made)):
                raise DecodeError("m3d: link — [node, object]")
            scene.set_constraint(made[pair[0]], r.value(pair[1]))
        if fresh:
            cam = doc.get("camera")
            if cam is not None:
                if type(cam) is not int or not (0 <= cam < len(made)):
                    raise DecodeError("m3d: active camera outside the nodes")
                scene.set_active_camera(made[cam])
            env = r.value(doc.get("environment"))
            if env is not None:
                scene.environment = env
            if "postprocess" in doc:
                try:
                    scene.set_postprocess(scene_post_from_specs(r.value(doc["postprocess"])))
                except MalformedError as e:
                    raise DecodeError("m3d: %s" % e) from None
            fonts = doc.get("fonts")
            if fonts is not None:
                if not isinstance(fonts, dict):
                    raise DecodeError("m3d: fonts — an object")
                _apply_fonts(scene, {k: r.value(v) for k, v in fonts.items()}, rep)
            names = doc.get("names")
            if names is not None:
                _restore_names(scene, names, made, rep, h)
            srf = doc.get("surfaces")                    # нет в файле (до М3) — умолчания
            if srf is not None:
                try:
                    scene.surfaces.load(srf)
                except (MalformedError, TypeError, ValueError) as e:
                    raise DecodeError("m3d: surface settings — %s" % e) from None
            chk = doc.get("check")                       # нет в файле (до М2) — умолчания
            if chk is not None:
                try:
                    scene.check.load(chk)
                except (MalformedError, TypeError, ValueError) as e:
                    raise DecodeError("m3d: check settings — %s" % e) from None
        else:
            if u != scene.unit:
                rep.skip("source scale %g m/unit" % u,
                         "coordinates unchanged, destination uses %g m/unit" % scene.unit)
            rep.skip("environment, camera, fonts, face names", "import into an existing scene — its own ones")
            if "postprocess" in doc:
                rep.skip("scene postprocess", "import into an existing scene — its own chain")
            if up != scene.up:                            # как `set_up` (АРХ_ОСИ §6 п.5): позы — координаты
                rep.skip("file axes (%s up)" % up, "scene %s up: poses as in the file, generators stand along the scene vertical" % scene.up)
        rep.note("nodes", len(made))
        rep.note("objects", len(objs))
        root = made[0] if len(made) == 1 else (top if parent is not None else scene.root)
        h.release(scratch)
        return ImportResult(scene, root, rep)


def _late_ref(v, r):
    """Значение — ссылка на объект, который строится после узлов."""
    return isinstance(v, dict) and "$r" in v and type(v["$r"]) is int \
        and 0 <= v["$r"] < len(r.built) and r.built[v["$r"]] is None


def _row_check(row, k, n):
    if not isinstance(row, dict):
        raise DecodeError("m3d: node #%d is not an object" % k)
    nm, par = row.get("name"), row.get("parent")
    if not isinstance(nm, str) or type(par) is not int or not (-1 <= par < k):
        raise DecodeError("m3d: node #%d — name/parent (the parent comes before the node)" % k)
    for key, n_ in (("t", 3), ("r", 4), ("s", 3)):
        x = row.get(key)
        if not isinstance(x, list) or len(x) != n_ or not all(type(e) in (int, float) and math.isfinite(e) for e in x):
            raise DecodeError("m3d: node #%d — %s (%d finite numbers)" % (k, key, n_))
    for key in ("cs", "rs"):
        if not isinstance(row.get(key), bool):
            raise DecodeError("m3d: node #%d — flag %s" % (k, key))
    return row


def _apply_fonts(scene, fonts, rep):
    """Шрифты сцены — публичным API её библиотеки (ручка, явные источники по порядку)."""
    lib = scene.fonts
    sysf, sources = fonts.get("system_fonts"), fonts.get("sources")
    if not isinstance(sysf, bool) or not isinstance(sources, (list, tuple)):
        raise DecodeError("m3d: fonts — system_fonts/sources")
    lib.system_fonts = sysf
    for src in sources:
        nm, kind, a, index = _font_source(src)
        try:
            got = lib.add_bytes(a, index) if kind == "bytes" else lib.add_file(a, index)
        except (MalformedError, UnsupportedError, DecodeError) as e:
            rep.skip("font %r" % nm, str(e)[:120])
            continue
        if got != nm:
            rep.skip("font %r" % nm, "name after loading — %r" % got)


def _font_source(src):
    if not isinstance(src, tuple) or len(src) != 4 or not isinstance(src[0], str) \
            or src[1] not in ("bytes", "file") or type(src[3]) is not int:
        raise DecodeError("m3d: font source — (name, bytes|file, data, index)")
    if not isinstance(src[2], bytes if src[1] == "bytes" else str):
        raise DecodeError("m3d: font source %r — data" % (src[0],))
    return src


def _restore_names(scene, names, made, rep, h):
    if not isinstance(names, dict):
        raise DecodeError("m3d: names — an object")
    counter, mats, per = names.get("counter"), names.get("materials"), names.get("nodes")
    if type(counter) is not int or counter < 0 or not isinstance(mats, list) or not isinstance(per, list):
        raise DecodeError("m3d: names — counter/materials/nodes")
    table = {}
    for item in per:
        if not isinstance(item, list) or len(item) != 2 or type(item[0]) is not int \
                or not (0 <= item[0] < len(made)) or not isinstance(item[1], list):
            raise DecodeError("m3d: node names — [node, [[face, name]…]]")
        pairs = {}
        for p in item[1]:
            if not isinstance(p, list) or len(p) != 2 or type(p[0]) is not int or not isinstance(p[1], str):
                raise DecodeError("m3d: face name — [number, string]")
            pairs[p[0]] = p[1]
        table[made[item[0]]] = pairs
    shorts = {}
    for p in mats:
        if not isinstance(p, list) or len(p) != 2 or not all(isinstance(x, str) for x in p):
            raise DecodeError("m3d: material short name — [name, short]")
        shorts[p[0]] = p[1]
    scene._names.restore(counter, shorts, table, h, on_stale=rep.skip)


def load_object(data, limits=None, h=None):
    """Байты `.m3d` вида «object» → объект (`dump_object` наоборот)."""
    data = as_bytes(data, "load_object")
    h = h if h is not None else _builder_h(None, limits)
    with h.transaction():
        rep = Report()
        doc, binv, text, scratch = _parse_container(data, h)
        if doc.get("kind") != "object":
            raise DecodeError("m3d: a file of kind %r is not an object" % (doc.get("kind"),))
        objs = doc.get("objects")
        if not isinstance(objs, list):
            raise DecodeError("m3d: no objects table")
        h.strangeness(len(objs), _P_OBJECTS)
        r = _Reader(h, binv, text, rep)
        for i, e in enumerate(objs):
            r.built.append(r.build(e, i))
        obj = r.value(doc.get("root"))
        h.release(scratch)
        return obj


register(Format("m3d", (".m3d",), decode_m3d, encode_m3d))
