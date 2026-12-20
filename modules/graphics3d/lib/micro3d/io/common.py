# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.common — общий контракт кодеков (АРХ_IO §1): байты на вход и выход, отчёт импорта и экспорта,
разрешитель ресурсов многофайловых форматов, регистр форматов и обёртки `load`/`save` — ЕДИНСТВЕННОЕ
место IO, которое касается файлов, и только через дверь хоста (`core/host`).

Кодеки файлов не открывают: `decode_X(data: bytes, …) → ImportResult`, `encode_X(scene, …) → bytes | ExportResult`.
Ресурсы (MTL, текстуры, внешние буферы) кодек получает через
`Resolver`: словарь `{uri: bytes}`, вызываемое `uri → bytes` или — у `load` — папку главного файла
дверью. Пути за пределы папки (`..`, абсолютные, `file://`, сеть) — отказ по умолчанию
(`allow_outside=True` — явный выбор вызывающего); `data:` URI — разбираются сами.
"""
import base64
import binascii
import json
import math
import re

from ..core import host as _host
from ..core.axes import Axes
from ..core.errors import DecodeError, MalformedError, StackError, UnsupportedError
from ..core.limits import _builder_h
from ..scene.entity import Node, SceneObject, histories, is_geometry

_P_URI_CHARS = 40_960            # URI ресурса: 10–200 знаков, тяжело 4096 → ×10


class Report:
    """Отчёт кодека: что прочитано/записано и что ПРОПУЩЕНО с причиной (молчаливых пропусков нет)."""
    __slots__ = ("read", "skipped", "warning")

    def __init__(self):
        self.warning = ""
        self.read = []           # (что, сколько)
        self.skipped = []        # (что, почему)

    def note(self, what, count=1):
        self.read.append((what, count))

    def skip(self, what, why):
        self.skipped.append((what, why))

    def __bool__(self):
        return True

    def __repr__(self):
        return "Report(read %d, skipped %d)" % (len(self.read), len(self.skipped))

    def text(self):
        """Отчёт строками (агенту)."""
        rows = [self.warning] if self.warning else []
        rows += ["read: %s ×%s" % (w, c) for w, c in self.read]
        rows += ["skipped: %s — %s" % (w, why) for w, why in self.skipped]
        return "\n".join(rows)


class ImportResult:
    """Итог импорта: сцена, корень импортированного (узел), отчёт."""
    __slots__ = ("scene", "root", "report")

    def __init__(self, scene, root, report):
        self.scene = scene; self.root = root; self.report = report

    def __repr__(self):
        return "ImportResult(%r, root=%r, %r)" % (self.scene, self.root, self.report)


class ExportResult:
    """Итог экспорта с отчётом: `files` — {имя: bytes} (главный — `main`)."""
    __slots__ = ("files", "main", "report")

    def __init__(self, files, main, report):
        self.files = files; self.main = main; self.report = report


def require_complete(payload, name, h):
    """A diagnostic render may show the last evaluated shape. An exchange file must not."""
    for owner in histories(payload, h):
        for diag in owner.stack_report(h=h):
            h.stress()
            if diag.status in ("skipped", "failed"):
                raise StackError("%s: incomplete construction. %s" % (name, diag),
                                 code=diag.code, hint=diag.hint)


def export_frames(scene, node):
    """Check attachment and return parent frames, nearest first, excluding the scene root."""
    frames = []
    if node is None or node is scene.root:
        return frames
    h = scene.h
    while node is not scene.root:
        h.stress()
        if not isinstance(node, Node) or node._scene is not scene:
            raise MalformedError("export: node belongs to a different scene")
        parent = node.parent
        if parent is not None:
            h.stress_amount(1 + len(parent.children) / 16)
        if parent is None or node not in parent.children:
            raise MalformedError("export: detached node. Choose an object in the current scene.")
        if parent is not scene.root:
            frames.append(parent)
        node = parent
    return frames


def mesh_export_nodes(scene, node, fmt, report, *, points=False):
    """Select an entire subtree before writing. Point-only PLY is a separate profile."""
    h = scene.h
    export_frames(scene, node)
    meshes, clouds = [], []
    omitted = {}
    h.stress_amount(1 + scene.node_count / 16)
    for nd in scene.iter_nodes(node):
        obj = nd.payload
        if is_geometry(obj):
            require_complete(obj, nd.name, h)
            meshes.append(nd)
        elif isinstance(obj, SceneObject) and obj.provides():
            if points and "points" in obj.provides():
                clouds.append(nd)
            else:
                key = type(obj).__name__
                omitted[key] = omitted.get(key, 0) + 1
    if meshes and clouds:
        omitted["point clouds"] = len(clouds)
    if not meshes and not clouds:
        raise UnsupportedError("%s: no exportable faces%s in the selected subtree" %
                               (fmt, " or points" if points else ""), code="NO_EXPORTABLE_GEOMETRY")
    for kind, count in omitted.items():
        message = "%s: no representation in the selected profile" % fmt
        if report is None:
            raise UnsupportedError("%s (%s). Select a compatible subtree or supply report=Report()." %
                                   (message, kind))
        report.skip("%s ×%d" % (kind, count), message)
    return meshes or clouds


def require_faces(count, fmt, node):
    if not count:
        raise UnsupportedError("%s: %r has no exportable faces" % (fmt, node.name),
                               code="NO_EXPORTABLE_GEOMETRY")


def unchecked_groups(scene, root):
    """Группы импорта чужого формата (узел `root` и его потомки с детьми) — исключение FLOATING
    проверки сцены (решение Дмитрия 2026-11-02): детали файла врозь — замысел автора (буквы логотипа
    и рамка), не ошибка сборки. Исключение — у группы, в `.m3d`; `scene.check.unignore` снимает."""
    stack = [root] if root is not None else []
    while stack:
        nd = stack.pop()
        if nd.children:
            scene.check.ignore(nd, "FLOATING")
            stack.extend(nd.children)


def import_scale(rep, fmt, unit, scene):
    """Metres per file unit → local scene units. Scale the hierarchy only once."""
    if not (math.isfinite(scene.unit) and scene.unit > 0):
        raise MalformedError("%s: destination scene unit must be positive and finite" % fmt)
    factor = unit / scene.unit
    if not math.isfinite(factor) or factor <= 0:
        raise MalformedError("%s: unrepresentable scale from file to scene" % fmt)
    if factor != 1:
        rep.note("%s: %g m/unit → %g m/unit (scale %g)" % (fmt, unit, scene.unit, factor))
    return factor


def file_frame(rep, fmt, file_axes, scene_axes, export=False):
    """Поворот между рамкой файла и рамкой сцены (АРХ_ОСИ §5) одной таблицей: импорт — файл → сцена, экспорт —
    сцена → файл; строка в отчёт кодека, если поворот не тождественный. `file_axes` None — формат осей не несёт:
    координаты буквально (у не-Y сцены — строка в отчёт). → `Axes` (тождество — ничего не делать)."""
    if file_axes is None:
        if not scene_axes.identity:
            rep.note("axes: %s carries no axes — coordinates as is (scene: %s up; otherwise — axes=)" % (fmt, scene_axes.name))
        return Axes.Y
    fa = Axes.of(file_axes)
    f = Axes.between(scene_axes, fa) if export else Axes.between(fa, scene_axes)
    if not f.identity:
        a, b = (scene_axes.name, fa.name) if export else (fa.name, scene_axes.name)
        rep.note("axes: %s %s up → %s %s up" % ("scene" if export else "file", a, "file" if export else "scene", b))
    return f


def reframe_trs(f, t, r):
    """Поза корня в другой рамке: поворот f слева (t' = f·t, r' = f·r); тождество — как есть."""
    if f.identity:
        return t, r
    return f.vector(t), f.quat * r


def as_bytes(data, who):
    """Вход кодека — ТОЛЬКО байты (путь открывает вызывающий или `load` дверью)."""
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    raise MalformedError("%s: expected bytes (a file path — m.load(path))" % who)


def _unquote(s):
    """Процент-кодирование URI (%20 → пробел) — по RFC 3986, байты → UTF-8."""
    if "%" not in s:
        return s
    out = bytearray()
    i = 0
    b = s.encode("utf-8")
    while i < len(b):
        c = b[i]
        if c == 0x25 and i + 2 < len(b):
            try:
                out.append(int(b[i + 1:i + 3].decode("ascii"), 16))
                i += 3
                continue
            except ValueError:
                pass
        out.append(c)
        i += 1
    return out.decode("utf-8", "replace")


def safe_relative(uri, allow_outside=False):
    """URI ресурса → относительный нормализованный путь (разделитель «/»). Абсолютный, со схемой
    (кроме data:), с выходом за папку — MalformedError, если не `allow_outside`."""
    u = _unquote(uri.strip())
    low = u.lower()
    if "://" in low or low.startswith("file:"):
        raise MalformedError("resource %r: a URI with a scheme (network/file://) is not read" % uri)
    p = u.replace("\\", "/")
    if p.startswith("/") or (len(p) > 1 and p[1] == ":"):
        if not allow_outside:
            raise MalformedError("resource %r: an absolute path — outside the main file's folder" % uri)
        return p
    parts = []
    for seg in p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                if not allow_outside:
                    raise MalformedError("resource %r: the path leaves the main file's folder" % uri)
                parts.append("..")
                continue
            parts.pop()
            continue
        parts.append(seg)
    return "/".join(parts)


class Resolver:
    """Ресурсы многофайлового формата: `source` — {uri: bytes}, вызываемое `(отн. путь) → bytes`
    или None (ресурсов нет). `data:` — сам; прочее — через `safe_relative`."""
    __slots__ = ("_src", "_h", "allow_outside")

    def __init__(self, source=None, h=None, allow_outside=False):
        self._src = source
        self._h = _builder_h(h)
        self.allow_outside = bool(allow_outside)

    def __call__(self, uri):
        h = self._h
        h.stress()
        if not isinstance(uri, str):
            raise MalformedError("resource: the URI is a string")
        h.stress_amount(len(uri) / 256.0)
        if uri[:5].lower() == "data:":
            return self._data_uri(uri, h)
        h.strangeness(len(uri), _P_URI_CHARS)
        rel = safe_relative(uri, self.allow_outside)
        src = self._src
        if src is None:
            raise MalformedError("resource %r: no resources given (resources=)" % uri)
        if callable(src):
            return src(rel)
        for key in (rel, uri):
            if key in src:
                return as_bytes(src[key], "resource %r" % uri)
        norm = {safe_relative(k, True): v for k, v in src.items()}
        if rel in norm:
            return as_bytes(norm[rel], "resource %r" % uri)
        raise MalformedError("resource %r not found (there are: %s)" % (uri, ", ".join(sorted(src))[:200]))

    @staticmethod
    def _data_uri(uri, h):
        comma = uri.find(",")
        if comma < 0:
            raise MalformedError("data: URI without a comma")
        head = uri[5:comma].lower()
        body = uri[comma + 1:]
        h.stress_amount(len(body) / 1024.0)              # заряд по длине ДО разбора
        h.charge(len(body))
        if head.endswith(";base64"):
            try:
                return base64.b64decode(body, validate=True)
            except (binascii.Error, ValueError):
                raise MalformedError("data: URI — broken base64") from None
        return _unquote(body).encode("utf-8")


_P_DEPTH = 64              # вложенность JSON: норма 5–10, тяжело 32 → ×2
_P_LITERAL = 400           # длина числового литерала: норма ≤ 25 знаков, тяжело 40 → ×10
_STR = re.compile(rb'"(?:[^"\\]|\\.)*"', re.S)
_BRACKET = re.compile(rb'[\[\]{}]')
_NUM = re.compile(rb'[-+0-9.eE]{41,}')


def json_guarded(js, h, who):
    """JSON (байты UTF-8) → значение под существом: страх ДО `json.loads` — глубина вложенности (вне
    строк) и длина числовых литералов (разбор stdlib рекурсивен и переводит длинные числа
    квадратично, КАНОН §14, §15); битый — DecodeError."""
    h.stress_amount(len(js) / 1024.0)
    h.charge(len(js))
    bare = _STR.sub(b'""', js)
    depth = 0
    for m in _BRACKET.finditer(bare):
        if m.group() in (b"[", b"{"):
            depth += 1
            h.strangeness(depth, _P_DEPTH)
        else:
            depth -= 1
    for m in _NUM.finditer(bare):
        h.strangeness(m.end() - m.start(), _P_LITERAL)
    try:
        return json.loads(js.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise DecodeError("%s: broken JSON (%s)" % (who, str(e)[:80])) from None


# ─────────────────────────────────────────────────────────────────────────────
# Регистр форматов и обёртки load/save (единственное место IO, касающееся файлов — дверью)
# ─────────────────────────────────────────────────────────────────────────────

class Format:
    """Формат: расширения, декодер `(bytes, resources=…, **kw) → ImportResult`, кодер
    `(scene, **kw) → bytes | ExportResult`, многофайловый ли (ресурсы рядом).
    `shared_decode` передаёт декодеру существо чтения и рамку осей до публикации сцены."""
    __slots__ = ("name", "exts", "decode", "encode", "multi", "shared_decode")

    def __init__(self, name, exts, decode, encode, multi=False, shared_decode=False):
        self.name = name; self.exts = tuple(exts); self.decode = decode; self.encode = encode
        self.multi = multi
        self.shared_decode = shared_decode


FORMATS = {}


def register(fmt):
    """Записать формат в регистр (кодеки — при импорте своего модуля пакетом)."""
    FORMATS[fmt.name] = fmt
    return fmt


def format_of(path, format=None):
    if format is not None:
        f = FORMATS.get(format)
        if f is None:
            raise UnsupportedError("format %r is unknown (there are: %s)" % (format, ", ".join(sorted(FORMATS))))
        return f
    ext = _host.path_module().splitext(path)[1].lower()
    for f in FORMATS.values():
        if ext in f.exts:
            return f
    raise UnsupportedError("extension %r: format unknown (there are: %s)"
                           % (ext, ", ".join(sorted(e for f in FORMATS.values() for e in f.exts))))


def read_file(path, h):
    """Файл целиком через дверь: кортизол по размеру ДО чтения, ровно `size` байт."""
    f = _host.open_regular(path)
    charged = 0
    try:
        with f:
            size = int(f.size)
            h.bits_cost(size, 32)
            h.stress()
            h.stress_amount(1 + size / 4096.0)
            charged = h.charge(size)
            data = f.read_at(0, size)
        if len(data) != size:
            raise MalformedError("file %r changed while being read" % (path,))
        return data
    except BaseException:
        h.release(charged)
        raise


def write_file(path, data):
    if not _host.host_has("write_file"):
        raise UnsupportedError("file %r: the host door gives no file writing" % (path,))
    try:
        _host.get_host().write_file(path, data)
    except OSError as e:
        raise MalformedError("file %r cannot be written: %s" % (path, e.strerror or e)) from None


def load(path, scene=None, format=None, allow_outside=False, limits=None, axes=None, **kw):
    """Файл → сцена (импорт): формат по расширению или `format=`; ресурсы многофайловых — дверью
    из папки главного файла (за папку — только `allow_outside=True`). `axes` — «Y»/«Z»: рамка файла формата
    без осей (STL, OBJ, PLY, DXF, SAT; АРХ_ОСИ §5) — корень импорта поворачивается в оси сцены. → ImportResult."""
    fmt = format_of(path, format)
    if fmt.decode is None:
        raise UnsupportedError("format %s: import is not supported" % fmt.name)
    if axes is not None and fmt.name not in _AXISLESS:
        raise MalformedError("load: axes= — only for formats without axes (%s); %s has axes by its specification"
                             % (", ".join(sorted(_AXISLESS)), fmt.name))
    # чтение — под лимитами вызывающего: своей сцены (её запас) или `limits=` (вне процесса у сцены существа нет —
    # `scene.h` здесь отказывал, загрузка в существующую сцену падала; найдено гейтом ТЗ_ОСИ О4)
    h = _builder_h(scene._active_h if scene is not None else None,
                   limits if limits is not None or scene is None else scene._limits)
    if fmt.shared_decode and scene is not None and scene._active_h is None:
        h.charge(scene._live_bytes)
    data = read_file(path, h)
    if fmt.multi:
        base = _host.path_module().dirname(path)
        rh = h

        def from_door(rel):
            return read_file(_host.path_module().join(base, *rel.split("/")) if not _host.path_module().isabs(rel) else rel, rh)
        kw["resources"] = Resolver(from_door, h, allow_outside)
    if fmt.shared_decode:
        try:
            return fmt.decode(data, scene=scene, limits=limits, h=h, axes=axes, **kw)
        finally:
            h.release(len(data))
    res = fmt.decode(data, scene=scene, limits=limits, **kw)
    if axes is not None:
        reframe_import(res, axes)
    return res


#: форматы без рамки осей в спецификации (АРХ_ОСИ §5): координаты буквально, переопределение — `axes=`
_AXISLESS = frozenset(("stl", "obj", "ply", "dxf", "sat"))


def reframe_import(res, file_axes):
    """Корень импорта — из рамки файла `file_axes` в оси сцены (поворот корня слева, АРХ_ОСИ §5)."""
    sc, nd = res.scene, res.root
    f = file_frame(res.report, "file", file_axes, sc.axes)
    if f.identity or nd is None or nd is sc.root:
        return res
    t, r = reframe_trs(f, nd.translation, nd.rotation)
    sc.set_transform(nd, translation=t, rotation=r)
    return res


def save(scene, path, node=None, format=None, **kw):
    """Сцена → файл(ы) через дверь: формат по расширению; многофайловый кладёт ресурсы рядом.
    → отчёт (`Report`)."""
    fmt = format_of(path, format)
    if fmt.encode is None:
        raise UnsupportedError("format %s: export is not supported" % fmt.name)
    if fmt.name in ("stl", "ply", "3mf", "glb"):
        kw.setdefault("report", Report())
    out = fmt.encode(scene, node=node, **kw)
    if isinstance(out, ExportResult):
        base = _host.path_module().dirname(path)
        for name, data in out.files.items():
            write_file(path if name == out.main else _host.path_module().join(base, name), data)
        return out.report
    write_file(path, out)
    return kw.get("report") or Report()
