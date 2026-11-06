# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Отчёт действия по-английски — тот же, что видит агент в скриптах масок.

Тексты либы (отчёт действия, предупреждения, находки проверки, отчёт кодека) — по-русски и с
внутренними понятиями. Здесь — наследники `ChangesText` / `ReportText` и таблицы перевода:

    ReportTextEN().format(rep)          отчёт `scene.track()` целиком (дельта граней,
                                        предупреждения, находки, ошибка)
    ChangesTextEN                       дельта граней (те же имя и цвет, что на картинке)
    finding_text(finding)               находка проверки одной строкой
    warning_text(category, message)     предупреждение либы одной строкой
    stack_line(diag)                    запись `stack_report()` одной строкой
    codec_report(report, verb, path)    отчёт кодека: written/read и что пропущено
    COLOURS, STACK_CODES, ELEMENT_NAMES таблицы

Разбор текстов — без `re`: в них бывают имена из скрипта агента.
"""

from ._lib import micro3d as _m
from . import scene as _scene


# ═════════════════════════ перевод ═════════════════════════

ЦВЕТА = {
    "красный": "red", "оранжевый": "orange", "жёлтый": "yellow", "салатовый": "lime",
    "зелёный": "green", "бирюзовый": "teal", "голубой": "sky blue", "синий": "blue",
    "фиолетовый": "violet", "пурпурный": "purple", "розовый": "pink", "коричневый": "brown",
    "сиреневый": "lilac", "бежевый": "beige", "мятный": "mint", "лососевый": "salmon",
    "оливковый": "olive", "тёмно-синий": "navy", "белый": "white", "серый": "grey",
    "чёрный": "black",
}


def _цвет(имя):
    return ЦВЕТА.get(имя, имя or "")


# Код элемента стека → что случилось и что делать. Тексты — для модели, без внутренних слов.
СТЕК = {
    "CONVERTED_DOWN": "the exact (CAD) body was turned into a mesh here; CAD operations placed "
                      "above this step are skipped",
    "FEATURE_AFTER_DOWNGRADE": "skipped: the body is already a mesh below this step (a mesh "
                               "modifier sits under it); move this operation below the modifier",
    "KIND_MISMATCH": "skipped: this operation needs an exact (CAD) body, and the input here is "
                     "a mesh",
    "EMPTY_BODY": "the body is empty: no solid has been made yet (extrude or revolve a sketch "
                  "first)",
    "SKETCH_ON_MESH": "a sketch can be placed only on a face of an exact (CAD) body, not on a mesh",
    "SKETCH_PLANE_NOT_PLANAR": "the chosen face is not flat; a sketch needs a flat face or a "
                               "named plane",
    "SKETCH_NOT_FOUND": "there is no sketch to use; draw one before this step",
    "SKETCH_OPEN": "the sketch outline is not closed",
    "SKETCH_SELF_INTERSECT": "the sketch outline crosses itself",
    "SKETCH_BAD_ENTITY": "a sketch element is invalid (zero radius, collinear arc points, "
                         "fewer than 3 sides)",
    "SKETCH_UNSUPPORTED_ENTITY": "only lines, arcs and circles can be used in a sketch here "
                                 "(slots are fine); splines and ellipses cannot",
    "NO_SKETCH": "there is no sketch to extrude or revolve",
    "CONTOURS_EMPTY": "the sketch has no closed outline to use",
    "EXTRUDE_ZERO_DEPTH": "the extrude distance is zero",
    "EXTRUDE_NOT_ON_FACE": "the cut does not reach the body",
    "EXTRUDE_NO_SURFACE": "the extrude does not meet a surface to stop at",
    "EXTRUDE_MODE_UNSUPPORTED": "this extrude mode cannot be used here",
    "OBLIQUE_UNSUPPORTED": "only extrusion straight along the sketch normal is possible",
    "REVOLVE_MODE_UNSUPPORTED": "this revolve mode cannot be used here",
    "PROFILE_CROSSES_AXIS": "the profile crosses the axis of revolution; keep it on one side",
    "PROFILE_EMPTY": "the profile has no length away from the axis",
    "PROFILE_TOUCHES_AXIS_INSIDE": "the profile touches the axis in the middle; split it in "
                                   "two bodies or keep a small gap",
    "PROFILE_CLOSED_OFF_AXIS": "a closed profile away from the axis (a ring) cannot be revolved "
                               "a full turn; revolve an open profile up to the axis and cut "
                               "the bore with a hole",
    "REVOLVE_TOPOLOGY": "the profile must be one simple chain of segments",
    "ANGLE_OUT_OF_RANGE": "the angle must be between 0 and 360 degrees",
    "ARCS_REFUSED": "the profile has an arc; it is revolved with chords (faceted)",
    "AXIS_DEGENERATE": "the axis is degenerate: give two different points",
    "AXIS_NOT_COPLANAR": "the axis must lie in the sketch plane",
    "AXIS_NO_FACE_AXIS": "this face has no axis: pick a cylindrical or conical face",
    "AXIS_BAD_DIRECTION": "unknown axis direction",
    "DATUM_DEGENERATE": "the reference plane or axis is degenerate (collinear points, zero "
                        "direction)",
    "DATUM_NO_RULE": "the reference geometry has no definition",
    "HOLE_POINT_OUTSIDE": "a hole centre lies outside the face; move it onto the face",
    "CHAMFER_TOO_DEEP": "the chamfer is larger than the faces next to the edge; use a smaller "
                        "size",
    "CHAMFER_EDGE_UNSUPPORTED": "this edge cannot be chamfered (only straight edges and circular "
                                "edges between flat and cylindrical faces)",
    "CHAMFER_REFLEX_CORNER": "the chamfer would run past a corner; use a smaller size or another "
                             "edge",
    "CHAMFER_EDGE_DEGENERATE": "the edge has zero length",
    "BOOLEAN_POSE": "both bodies must be in the same placement for an exact boolean",
    "BOOLEAN_TARGET_EMPTY": "the boolean has nothing to work on: the other body is empty",
    "BOOLEAN_CLASSIFY": "the boolean could not decide inside and outside for these bodies "
                        "(touching faces); move one of them slightly",
    "TOBODY_NOT_PLANAR": "only flat-faced meshes can become an exact body",
    "SELECTOR_EMPTY": "the selector found nothing",
    "SELECTOR_AMBIGUOUS": "the selector found several items where one is needed",
    "IMPRINT_FAILED": "the outline could not be imprinted on the face",
    "IMPRINT_UNSUPPORTED_CONTOUR": "this outline cannot be imprinted on the face",
    "SEAM_CONFLICT": "the outline crosses the seam of a round face; move it slightly",
    "KERNEL_GAP": "this combination of shapes is not supported by the geometry kernel",
    "NOT_IMPLEMENTED": "this combination of shapes is not supported by the geometry kernel",
    "MODIFY_STACK": "this object has a modifier stack; apply it first (convert to mesh)",
    "MODIFY_UNSUPPORTED": "this object cannot be edited face by face",
    "PARAMS_IGNORED": "some parameters had no effect here",
    "DISABLED": "switched off",
    "INTERNAL": "failed inside the geometry kernel",
}


def _стек_строка(diag):
    """Запись `stack_report()` → строка по-английски: «Extrude "плита": ok»."""
    it = diag.item
    имя = getattr(it, "name", None)
    вид = _ИМЯ_ЭЛЕМЕНТА.get(type(it).__name__, type(it).__name__)
    кто = вид + (' "%s"' % имя if isinstance(имя, str) and имя else "")
    статус = {"ok": "ok", "converted": "converted", "skipped": "skipped",
              "disabled": "off"}.get(diag.status, diag.status)
    out = "%s: %s" % (кто, статус)
    if diag.code and diag.status != "ok":
        out += " — " + СТЕК.get(diag.code, diag.code)
    return out


# Имена элементов стека — так, как их видит модель (тип модификатора Blender для своих,
# имя фичи CadQuery для CAD).
_ИМЯ_ЭЛЕМЕНТА = {
    "SketchFeature": "Sketch", "Extrude": "Extrude", "Revolve": "Revolve", "Hole": "Hole",
    "Chamfer": "Chamfer", "Boolean": "Boolean", "ToBody": "ToBody", "ToPoly": "ToMesh",
    "PlaneFeature": "Plane", "AxisFeature": "Axis", "PointFeature": "Point",
    "Bend": "Bend", "Twist": "Twist", "Taper": "Taper", "BevelModifier": "Bevel",
    "AutoSmooth": "AutoSmooth",
}

# ⚠ Без `re`: тексты отчётов либы несут имена из скрипта агента, а текст агента по правилам
# системы разбирается только TyphonRegex. Здесь хватает простого обхода строки.

def _в_кавычках(текст):
    """Подстроки между « и » по порядку."""
    out = []
    i = 0
    while True:
        a = текст.find("«", i)
        if a < 0:
            return out
        b = текст.find("»", a + 1)
        if b < 0:
            return out
        out.append(текст[a + 1:b])
        i = b + 1


def _числа(текст):
    """Числа текста строками: [-+]цифры[.цифры][e[-+]цифры]."""
    out = []
    i, n = 0, len(текст)
    while i < n:
        j = i
        if текст[j] in "+-" and j + 1 < n and текст[j + 1].isdigit():
            j += 1
        if j < n and текст[j].isdigit() and (j == i or текст[i] in "+-"):
            while j < n and текст[j].isdigit():
                j += 1
            if j + 1 < n and текст[j] == "." and текст[j + 1].isdigit():
                j += 1
                while j < n and текст[j].isdigit():
                    j += 1
            if j < n and текст[j] in "eE":
                k = j + 1
                if k < n and текст[k] in "+-":
                    k += 1
                if k < n and текст[k].isdigit():
                    while k < n and текст[k].isdigit():
                        k += 1
                    j = k
            out.append(текст[i:j])
            i = j
        else:
            i += 1
    return out


def _находка(f):
    """Находка проверки → строка по-английски (данные — из полей находки, имена — из её
    текста, где правило их туда положило)."""
    имена = list(f.nodes)
    кавычки = _в_кавычках(f.message or "")
    числа = _числа(f.message or "")
    кто = ", ".join('"%s"' % n for n in имена)
    код = f.code
    if код == "FLOATING":
        группа = кавычки[0] if кавычки else "?"
        сосед = кавычки[1] if len(кавычки) > 1 else "?"
        текст = 'does not touch the rest of group "%s": gap %.4g to "%s"' % (
            группа, float(f.value or 0), сосед)
        return "FLOATING %s: %s" % (кто, текст)
    if код == "INTERPENETRATION":
        порог = числа[-1] if числа else "?"
        a = имена[0] if имена else "?"
        b = имена[1] if len(имена) > 1 else "?"
        return 'INTERPENETRATION "%s" is %.0f%% inside "%s" (threshold %s%%)' % (
            a, float(f.value or 0) * 100.0, b, порог)
    if код == "INSIDE_OUT":
        return ("INSIDE_OUT %s: the closed mesh is inside out (volume %.4g < 0): normals point "
                "inwards" % (кто, float(f.value or 0)))
    if код == "OPEN":
        всего = числа[1] if len(числа) > 1 else "?"
        return "OPEN %s: the mesh has holes: %s open edges of %s" % (
            кто, int(f.value or 0), всего)
    if код == "OFF_FRAME":
        камера = кавычки[0] if кавычки else "?"
        return 'OFF_FRAME %s: entirely outside the frame of camera "%s"' % (кто, камера)
    if код == "TINY":
        доля = числа[1] if len(числа) > 1 else "?"
        размер = числа[2] if len(числа) > 2 else "?"
        return ("TINY %s: size %.3g is below %s of the scene size (%s) — check the scale"
                % (кто, float(f.value or 0), доля, размер))
    return "%s %s" % (код, кто)


_КАТЕГОРИИ = {
    "StackWarning": "stack",
    "GeometryWarning": "geometry",
    "CubeFallbackWarning": "camera",
    "DofAccumulationWarning": "depth of field",
    "ParallelFallbackWarning": "render",
}
def _стек_пред(текст):
    """«Вид «имя»: статус [КОД]…» → (вид, имя, статус, код) или None."""
    i = 0
    while i < len(текст) and (текст[i].isalnum() or текст[i] == "_"):
        i += 1
    if i == 0:
        return None
    вид, имя = текст[:i], None
    if текст.startswith(" «", i):
        b = текст.find("»", i + 2)
        if b < 0:
            return None
        имя, i = текст[i + 2:b], b + 1
    if not текст.startswith(": ", i):
        return None
    i += 2
    j = i
    while j < len(текст) and (текст[j].isalnum() or текст[j] == "_"):
        j += 1
    if j == i:
        return None
    статус, код = текст[i:j], None
    if текст.startswith(" [", j):
        b = текст.find("]", j + 2)
        кандидат = текст[j + 2:b] if b > 0 else ""
        if кандидат and all(c.isupper() or c == "_" for c in кандидат):
            код = кандидат
    return вид, имя, статус, код


def _предупреждение(категория, текст):
    """Предупреждение либы → строка по-английски."""
    if категория == "StackWarning":
        м = _стек_пред(текст)
        if м:
            вид, имя, статус, код = м
            if код == "CONVERTED_DOWN":
                статус = "converted"
            кто = _ИМЯ_ЭЛЕМЕНТА.get(вид, вид) + (' "%s"' % имя if имя else "")
            return "%s: %s — %s" % (кто, статус, СТЕК.get(код, код or ""))
        return "stack: an operation did not do what was asked"
    if категория == "GeometryWarning":
        return ("geometry: a negative size mirrors the shape (faces of generated shapes turn "
                "the other way)")
    if категория == "CubeFallbackWarning":
        return ("camera: a panorama or fisheye frame was assembled from six regular views "
                "(slower, slightly resampled)")
    if категория == "DofAccumulationWarning":
        return "depth of field: the frame was accumulated from several passes (slower)"
    if категория == "ParallelFallbackWarning":
        return "render: done in one process"
    if категория == "CheckWarning" or категория.endswith("Warning") and категория[:-7].upper():
        return "check: " + категория
    return категория


class _ИзмененияТекстом(_m.ChangesText):
    """Дельта граней по-английски: те же имя и цвет, что подпись и заливка разметки."""

    ЗНАКИ = {
        "collapsed": "⇩collapsed", "node_created": "+object", "created": "+", "split": "÷",
        "modified": "~", "merged": "∪", "deleted": "−", "node_deleted": "−object",
        "node_moved": "↦moved", "material_assigned": "material",
    }
    ПРЕДЕЛ = 40
    ПОРЯДОК = ("collapsed", "node_created", "created", "split", "modified", "merged",
               "deleted", "node_deleted", "node_moved", "material_assigned")

    def header(self, events):
        if not events:
            return "no changes"
        счёт = {}
        for e in events:
            счёт[e["kind"]] = счёт.get(e["kind"], 0) + 1
        части = ["%s %d" % (k, счёт[k]) for k in sorted(
            счёт, key=lambda k: (self.ПОРЯДОК.index(k) if k in self.ПОРЯДОК else 99, k))]
        return "changes: " + ", ".join(части)

    def group(self, node, events):
        ряды = sorted(events, key=lambda e: (
            self.ПОРЯДОК.index(e["kind"]) if e["kind"] in self.ПОРЯДОК else 99,
            str(e.get("name"))))
        строки = ['object "%s":' % node]
        if len(ряды) > self.ПРЕДЕЛ:
            показать = ряды[:self.ПРЕДЕЛ]
            строки += ["  " + self.line(e) for e in показать]
            счёт = {}
            for e in ряды[self.ПРЕДЕЛ:]:
                знак = self.ЗНАКИ.get(e["kind"], e["kind"])
                счёт[знак] = счёт.get(знак, 0) + 1
            строки.append("  … and %s more (all faces: m3d.faces(obj); grouped by surface: "
                          "m3d.text())" % ", ".join("%d %s" % (n, з) for з, n in счёт.items()))
            return строки
        return строки + ["  " + self.line(e) for e in ряды]

    def face(self, d):
        части = [str(d.get("name")), _цвет(d.get("color_name"))]
        if d.get("surface"):
            части.append(str(d["surface"]))
        if d.get("tags"):
            части.append("[%s]" % ", ".join(d["tags"]))
        if d.get("adjacent"):
            части.append("next to: %s" % ", ".join(d["adjacent"]))
        return " ".join(ч for ч in части if ч)

    def line(self, e):
        вид = e["kind"]
        знак = self.ЗНАКИ.get(вид, вид)
        if вид in ("node_created", "node_deleted"):
            return знак
        if вид == "collapsed":
            return "%s to an editable mesh (was %s; its parameters are gone)" % (
                знак, e.get("source"))
        if вид == "node_moved":
            откуда = ", ".join("%.4g" % c for c in e.get("from", ()))
            куда = ", ".join("%.4g" % c for c in e.get("to", ()))
            return "%s (%s) → (%s)%s" % (знак, откуда, куда,
                                         "; rotation/scale changed" if e.get("turned") else "")
        if вид == "material_assigned":
            return '%s "%s" (%s)' % (знак, e.get("material"), e.get("short"))
        if вид == "split":
            дети = "; ".join(self.face(c) for c in e.get("children", ()))
            return "%s %s → %s" % (знак, self.face(e), дети)
        return "%s %s" % (знак, self.face(e))


class _ОтчётТекстом(_m.ReportText):
    """Отчёт действия по-английски: дельта, предупреждения, находки проверки, ошибка."""

    def __init__(self):
        super().__init__(_ИзмененияТекстом())

    def warnings_section(self, rep):
        свои = [w for w in rep.warnings if w["category"] != "CheckWarning"
                and not w["category"].endswith("PartWarning")
                and w["category"] not in ("InterpenetrationWarning", "InsideOutWarning",
                                          "OpenMeshWarning", "OffFrameWarning",
                                          "TinyNodeWarning", "FloatingPartWarning")]
        if not свои:
            return ""
        строки = []
        for w in свои:
            с = "  ! %s" % _предупреждение(w["category"], w["message"])
            if с not in строки:
                строки.append(с)
        return "warnings (%d):\n" % len(строки) + "\n".join(строки)

    def findings_section(self, rep):
        важные = [f for f in rep.findings if f.severity == "warning"]
        if not важные:
            return ""
        return "check (%d):\n" % len(важные) + "\n".join("  ? " + _находка(f) for f in важные)

    def error_section(self, rep):
        if rep.error is None:
            return ""
        return "error: the action stopped here"


_СЛОВА_ОТЧЁТА = (
    ("морф", "morph targets"), ("скин", "skin weights"), ("анимац", "animation"),
    ("камер", "camera"), ("ламп", "light"), ("солнце", "sun light"), ("материал", "material"),
    ("карта", "texture map"), ("текстур", "texture"), ("расширение", "extension"),
    ("шрифт", "font"), ("директива", "directive"), ("UV", "UV"), ("vn", "normals"),
    ("MTL", "MTL entry"), ("объект", "object"), ("примитив", "primitive"),
    ("связ", "link to an object outside"), ("атрибут", "attribute"), ("ресурс", "resource"),
    ("сцены", "extra scenes"), ("хвост", "trailing bytes"), ("элемент", "element"),
    ("канал", "vertex channel"), ("колонки", "attributes"), ("свойства", "face properties"),
    ("поворот", "texture rotation"), ("occlusion", "occlusion texture"),
)


def _отчёт_кодека(report, что, путь):
    """Отчёт кодека по-английски: записано/прочитано и что пропущено (имена — как есть)."""
    строки = ["%s %s" % (что, путь)]
    if report is None:
        return строки[0]
    if report.skipped:
        for предмет, _почему in report.skipped:
            предмет = str(предмет)
            слово = "item"
            for ру, en in _СЛОВА_ОТЧЁТА:
                if ру.lower() in предмет.lower():
                    слово = en
                    break
            имена = _в_кавычках(предмет)
            строки.append("  skipped: %s%s" % (слово, (' "%s"' % имена[0]) if имена else ""))
    return "\n".join(строки)


# ── публичные имена ──

COLOURS = ЦВЕТА
STACK_CODES = СТЕК
ELEMENT_NAMES = _ИМЯ_ЭЛЕМЕНТА
ChangesTextEN = _ИзмененияТекстом
ReportTextEN = _ОтчётТекстом


def finding_text(finding):
    """Находка проверки (`scene.check`) → строка по-английски."""
    return _находка(finding)


def warning_text(category, text):
    """Предупреждение либы (категория, текст) → строка по-английски."""
    return _предупреждение(category, text)


def stack_line(entry):
    """Запись `stack_report()` → строка по-английски: «Extrude "plate": ok»."""
    return _стек_строка(entry)


def codec_report(report, action, path):
    """Отчёт кодека по-английски. action — слово начала строки ("written", "read"), path — файл;
    пропущенное — строками «skipped: material "имя"»."""
    return _отчёт_кодека(report, action, path)


def colour_name(name):
    """Имя цвета разметки либы → английское (как подпись на картинке видов)."""
    return _цвет(name)


# ── текст сцены ──

TEXT_WORDS = (("граней", "faces"), ("граф", "node graph"), ("узел", "object"))


def scene_text_en(text):
    """Текст `Scene.to_text` либы → по-английски (слова и названия цветов)."""
    for ру, en in TEXT_WORDS:
        text = text.replace(ру, en)
    for ру, en in ЦВЕТА.items():
        text = text.replace(" %s " % ру, " %s " % en).replace(" %s\n" % ру, " %s\n" % en)
    return text


def scene_text(scene, node=None, faces=True):
    """Сцена (или узел) текстом по-английски — то же, что `m3d.text()` фасада. node=None —
    контейнер масок (нет контейнера — вся сцена)."""
    if node is None:
        node = _scene.container(scene, create=False)
    return scene_text_en(scene.to_text(node=node, faces=bool(faces)))
