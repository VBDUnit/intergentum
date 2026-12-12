# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад документов над семейством microdoc 1.4.0. TyphonHeavy 0.11.0.

**Что видит модель.** Пять привычных пакетов — `docx` (python-docx), `openpyxl`, `pptx`
(python-pptx), `pypdf` (и `PyPDF2`), `markitdown` — модулями, как в Python: импорт
(`from docx.shared import Pt`, `from openpyxl.styles import Font`), типы с настоящими полными
именами (`<class 'docx.document.Document'>`), вызов типа (`Font(bold=True)`,
`pypdf.PdfReader(f)`), скобки и перебор (`ws['A1']`, `wb['Sheet']`, `for slide in
prs.slides`), `with` у PDF, файл скрипта вместо пути. Подмодули (`docx.shared`,
`openpyxl.styles`, `pptx.util`…) ведут на сам модуль: в нём их имена. Шестая точка —
`doctools`: то, чего у этих пакетов нет и что умеет либа (ГОСТ-оформление, markdown/HTML →
docx/pdf/pptx/xlsx с предупреждениями 1.4.0, рендер страниц, скрытое содержимое).

**Как устроены docx/pptx/openpyxl.** Как и сами python-docx, python-pptx и openpyxl: объект —
тонкая обёртка над XML части пакета. Чистую заготовку файла делает либа (`create`), дальше
фасад правит дерево XML инструментами либы (`unpack` → `OpenPackage`, `XmlNode`, `parse`,
`serialize`). Одним путём идут и новый файл, и правка чужого — всё, к чему скрипт не
прикоснулся, уходит обратно байт в байт. ⚠ Не через псевдо-HTML: писатель docx либы теряет
кегль и цвет куска текста и разрыв страницы, в pptx у либы три макета, а python-docx и
openpyxl скриптов этого ждут (записка автору либы — в пакете).

**Чтение** — microread (`markdown()`, текст PDF), **вид** — microviz/micropdf (растр, SVG).
Реестр граней — общий на все пять либ (`Registry.merge`).

**pypdf.** Чтение — либой. Склейка, поворот, вырезка страниц и метаданные — небольшой
писатель PDF здесь, поверх объектной модели micropdf (`PdfPages(...).doc`: `fetch`,
`resolve`, `Ref`, `Stream`, `collect_page_nodes`). Правки PDF в либах нет (МОНТАЖ §8).

**Существо.** Одно на документ: мост `_Мост` — наследник `Budget` либы, отдающий каждое
списание серотонина и каждое изменение кортизола существу прогона TyphonHeavy. Освобождение
документа (`close()`, снос прогона) возвращает существу прогона всё, что осталось живым.
"""

import datetime as _dt
import operator
import re
from functools import wraps
from typing import get_args
from datetime import date, datetime, time      # для аннотаций возврата

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_release", "typhon_type",
               "typhon_visible", "typhon_constructor", "typhon_getitem", "typhon_setitem",
               "typhon_delitem", "typhon_iter", "typhon_next", "typhon_len",
               "typhon_contains", "typhon_str", "typhon_repr", "typhon_exclude", "NOT_MINE",
               "STOP", "is_script_file", "script_file_read", "script_file_write",
               "script_file_name", "ScriptFileToken")
try:
    from typhon_heavy import facade_kit as _кит
except ImportError:                                            # голый Python
    import facade_kit as _кит
(Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible,
 typhon_constructor, typhon_getitem, typhon_setitem, typhon_delitem, typhon_iter, typhon_next,
 typhon_len, typhon_contains, typhon_str, typhon_repr, typhon_exclude, NOT_MINE, STOP,
 is_script_file, script_file_read, script_file_write, script_file_name, ScriptFileToken) = (
    getattr(_кит, _и) for _и in _ИМЕНА_КИТА)

import microooxml as _ooxml
import microread as _read
import micropdf as _pdf
import microviz as _viz

try:
    import microdocx as _gost
except ImportError:                    # без microdocx нет профилей ГОСТ у docx
    _gost = None

try:
    import microimg as _img            # размеры картинок для add_picture
except ImportError:
    _img = None

# Песочница не должна знать, какие шрифты стоят у хозяина, а рендер — зависеть от машины.
for _либа_шрифтов in (_viz, _pdf):
    try:
        _либа_шрифтов.font_sources(system=False)
    except Exception:                  # noqa: BLE001 — старая сборка без ручки
        pass
if _img is not None:
    try:
        _img.set_system_fonts(False)
    except Exception:                  # noqa: BLE001
        pass


# ═════════════════════════ общий реестр граней ═════════════════════════
#
# Каждая либа знает только свои грани; документ, открытый реестром одной либы, без
# содержимого (нужна microread) или без вида (нужна microviz). Фасад семейства сливает их.
_РЕЕСТР = type(_viz.REGISTRY)()
for _л in (_read, _ooxml, _pdf, _viz) + ((_gost,) if _gost is not None else ()):
    _РЕЕСТР.merge(_л.REGISTRY)

# Исключения либ — разные классы у каждой (заметки автора, §4): ловим корень каждой.
_ОШИБКИ_ЛИБ = tuple({л.MicroError for л in (_ooxml, _read, _pdf, _viz)
                     + ((_gost,) if _gost is not None else ())})
_ИСЧЕРПАНИЕ = tuple({л.LimitExceededError for л in (_ooxml, _read, _pdf, _viz)})

БИТ_ДЛИНЫ = 32


def _оплатить(организм, длина):
    """Работа по длине: страх величины, затем сама величина (правило 3 канона)."""
    организм.stress_magnitude(длина, БИТ_ДЛИНЫ)
    организм.stress(длина)


def _оплатить_текст(организм, текст):
    длина = len(текст)
    _оплатить(организм, длина)


# ═════════════════════════ мост существа ═════════════════════════

def _целая_цена(x):
    if isinstance(x, bool):
        return int(x)
    x = float(x)
    if x != x or x > 1e18:
        return 10 ** 18
    return int(-(-x // 1)) if x > 0 else 0


class _Мост(_ooxml.Budget):
    """Существо либы, тратящее из существа прогона.

    Серотонин: каждое списание либы — и прогону. Кортизол: живой объём либы отражается у
    прогона приращениями (заряд — заряд, отпуск — отпуск); `settle` либы правит поле
    напрямую, поэтому разница считается по полю после каждого изменения.
    """

    def __init__(self, организм=None):
        super().__init__(_ooxml.Limits())
        self.__dict__["общий"] = организм
        self.__dict__["отражено"] = 0

    def stress(self, n):
        super().stress(n)
        # либа платит и дробями (формулы вегетативки), существо прогона — только целыми:
        # дробь — вверх, как у самой либы (в сторону опасности)
        if n.__class__ is not int:
            n = _целая_цена(n)
        self.общий.stress(n)

    def _свести(self):
        живое = self.memory_live
        было = self.отражено
        if живое > было:
            прирост = живое - было
            self.общий.charge(прирост)
        elif живое < было:
            убыль = было - живое
            self.общий.release(убыль)
        self.__dict__["отражено"] = живое

    def charge(self, n):
        super().charge(n)
        self._свести()

    def release(self, n):
        super().release(n)
        self._свести()

    def settle(self, baseline, keep=0):
        super().settle(baseline, keep)
        self._свести()

    def принять_заряд(self, другой):
        """Перенос живого дерева между мостами одного прогона без двойной оплаты."""
        amount = другой.memory_live
        super().charge(amount)
        self.__dict__["отражено"] += amount
        _ooxml.Budget.release(другой, amount)
        другой.__dict__["отражено"] = 0

    def вернуть_всё(self):
        """Документ освобождён: всё, что было отражено у прогона, — отпустить."""
        было = self.отражено
        if было:
            self.общий.release(было)
        self.__dict__["отражено"] = 0


def _тексты_предупреждений(мост):
    """Канал предупреждений документа (microdoc 1.4.0) → строки для скрипта. Свой текст, а
    не str(Warn): тот пишет повторы по-русски."""
    канал = getattr(мост, "_warnings", None)          # не трогаем, если не заводили
    if канал is None:
        return []
    итог = []
    for w in канал.items:
        мост.общий.stress(1)
        место = " ".join(str(x) for x in (w.part, w.ref) if x)
        текст = "[%s] %s%s" % (w.code, (место + ": ") if место else "", w.message or "")
        if w.count > 1:
            текст += " (%d times)" % w.count
        итог.append(текст)
    return итог


def _элемент_списка(список, idx, текст):
    """obj[i] и obj[a:b] над списком — как у list: отрицательные с конца, срез — список."""
    if isinstance(idx, slice):
        return список[idx]
    if isinstance(idx, bool) or not isinstance(idx, int):
        _не_тот_тип("indices must be integers or slices")
    if not -len(список) <= idx < len(список):
        _отказ(текст)
    return список[idx]


# ═════════════════════════ отказы ═════════════════════════

def _отказ(текст):
    raise FacadeRefusal("value", текст)


def _не_тот_тип(текст):
    raise FacadeRefusal("type", текст)


def _текст_либы(беда):
    """Текст отказа либы — без хвоста с присланными данными (канон)."""
    текст = str(беда).strip() or "the document could not be processed"
    текст = re.split(r",? got |: %r|\(got ", текст, maxsplit=1)[0]
    return текст.rstrip(" :;,")


def _либа(функция, *арг, **кв):
    """Вызов либы: битый вход и неподдержанное — отказом скрипту; исчерпание — как есть
    (это работа вегетативки, а не ошибка скрипта)."""
    try:
        return функция(*арг, **кв)
    except _ИСЧЕРПАНИЕ:
        raise
    except _ОШИБКИ_ЛИБ as беда:
        _отказ(_текст_либы(беда))


# ═════════════════════════ файлы ═════════════════════════

ПОРЦИЯ_ФАЙЛА = 1 << 20


def _прочитать_открытый(milieu, fp):
    """Байты файла, открытого скриптом в 'rb' (жетон языка), — целиком, сразу, кусками:
    жетон живёт только во время вызова. Заряд чтения отпускается, как у файла по имени:
    дальше байты держит тот, кому они нужны."""
    куски = []
    всего = 0
    while True:
        кусок = script_file_read(fp, ПОРЦИЯ_ФАЙЛА)
        if not кусок:
            break
        куски.append(кусок)
        всего += len(кусок)
        milieu.organism.stress_magnitude(всего, БИТ_ДЛИНЫ)
    данные = b"".join(куски)
    # Чтение жетона язык заряжает на кортизол фасада — отпускаем. Обычный файл Python
    # (фасад в голом Python) не заряжается ничем, и отпускать нечего.
    if isinstance(fp, ScriptFileToken):
        milieu.organism.release(всего)
    _оплатить(milieu.organism, всего)
    return данные


def _прочитать(milieu, путь, чего="file"):
    if isinstance(путь, (bytes, bytearray)):
        return bytes(путь)
    if is_script_file(путь):
        return _прочитать_открытый(milieu, путь)
    if not isinstance(путь, str):
        _не_тот_тип("expected a file name or a file opened with 'rb'")
    try:
        данные = bytes(milieu.sfs.read_bytes(путь))
    except FileNotFoundError:
        _отказ("No such file or directory: '%s'" % путь)
    except IsADirectoryError:
        _отказ("Is a directory: '%s'" % путь)
    except PermissionError:
        _отказ("Permission denied: '%s'" % путь)
    except OSError:
        _отказ("the %s could not be read" % чего)
    длина = len(данные)
    # Чтение зарядило кортизол за байты файла; дальше их держит тот, кому они нужны (пакет
    # либы заряжает свои части сам, читатель PDF — свои байты), поэтому заряд чтения
    # отпускается здесь — иначе он висел бы до конца прогона.
    milieu.organism.release(длина)
    _оплатить(milieu.organism, длина)
    return данные


def _записать(milieu, путь, данные):
    if is_script_file(путь):
        длина = len(данные)
        _оплатить(milieu.organism, длина)
        script_file_write(путь, bytes(данные))
        return
    if not isinstance(путь, str):
        _не_тот_тип("expected a file name or a file opened with 'wb'")
    длина = len(данные)
    _оплатить(milieu.organism, длина)
    try:
        milieu.sfs.write_bytes(путь, данные)
    except IsADirectoryError:
        _отказ("Is a directory: '%s'" % путь)
    except PermissionError:
        _отказ("Permission denied: '%s'" % путь)
    except FileNotFoundError:
        _отказ("No such file or directory: '%s'" % путь)
    except OSError:
        _отказ("the file could not be written")


# ═════════════════════════ XML: узлы либы ═════════════════════════
#
# Дерево — `XmlNode` microooxml, дословное: значения атрибутов и текст лежат в нём
# ЭКРАНИРОВАННЫМИ (так сериализация возвращает файл байт в байт). Поэтому всё, что фасад
# кладёт в дерево, экранируется здесь, а читается через `get()` и `_текст_узла()`.

_ЭЛ = "elem"
_ТЕКСТ = "text"
_ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}


def _экр(значение):
    return "".join(_ESC.get(с, с) for с in str(значение))


def _снять_экр(текст):
    if "&" not in текст:
        return текст
    return _ooxml.unescape(текст)


def эл(тег, атр=None, *дети):
    """Новый элемент: атрибуты словарём (значения — как есть, экранируются здесь)."""
    у = _ooxml.XmlNode(_ЭЛ, тег, [(к, _экр(з)) for к, з in (атр or {}).items()])
    у.self_closing = not дети
    for д in дети:
        добавить(у, д)
    return у


def текст_узел(текст):
    return _ooxml.XmlNode(_ТЕКСТ, text=_экр(текст))


def добавить(родитель, ребёнок, где=None):
    if ребёнок.kind == _ЭЛ:
        scope = родитель.ns_map()
        for key in [ребёнок.tag] + [k for k, _ in ребёнок.attrs]:
            prefix, colon, _ = key.partition(":")
            uri = _XML_NS_MAP.get(prefix) if colon else None
            if uri and prefix != "xml" and scope.get(prefix) != uri and not ребёнок.ns_map().get(prefix):
                ребёнок.set("xmlns:" + prefix, uri)
        ребёнок.clear_ns_cache()
    ребёнок.parent = родитель
    родитель.self_closing = False
    if где is None:
        родитель.children.append(ребёнок)
    else:
        родитель.children.insert(где, ребёнок)
    return ребёнок


def убрать(узел):
    р = узел.parent
    if р is not None:
        р.children = [д for д in р.children if д is not узел]
        узел.parent = None


def _имя_тега(узел):
    uri = узел.ns()
    if uri is None:
        return узел.tag
    prefix = _ПРЕФИКСЫ.get(uri)
    return prefix + ":" + узел.local() if prefix else "{" + uri + "}" + узел.local()


def дети(узел, тег=None):
    return [д for д in узел.children if д.kind == _ЭЛ and (тег is None or _имя_тега(д) == тег)]


def первый(узел, тег):
    if узел is None:
        return None
    return next((д for д in узел.children if д.kind == _ЭЛ and _имя_тега(д) == тег), None)


def атр(узел, имя, умолчание=None):
    if узел is None:
        return умолчание
    prefix, colon, local = имя.partition(":")
    if colon:
        return узел.get_ns(_XML_NS_MAP[prefix], local, умолчание)
    return узел.get(имя, умолчание)


def задать(узел, имя, значение):
    prefix, colon, local = имя.partition(":")
    if colon:
        uri = _XML_NS_MAP[prefix]
        имя = (узел.attribute_key(uri, local) if значение is None else
               узел.qualified_name(uri, local, prefix, attribute=True))
    if значение is None:
        узел.attrs = [(к, з) for к, з in узел.attrs if к != имя]
    else:
        узел.set(имя, _экр(значение))


def _текст_узла(узел):
    return _снять_экр(узел.text_content())


def задать_текст(узел, текст):
    for д in list(узел.children):
        убрать(д)
    if текст:
        добавить(узел, текст_узел(текст))
    else:
        узел.self_closing = True


def по_порядку(родитель, тег, порядок, атр_=None):
    """Найти ребёнка `тег` или вставить его на место по схеме (`порядок` — список тегов
    в порядке схемы). Word строг к порядку детей в rPr/pPr/tcPr; python-docx тоже держит
    порядок."""
    есть = первый(родитель, тег)
    if есть is not None:
        return есть
    return _insert_ordered(родитель, эл(тег, атр_), тег, порядок)


def _insert_ordered(родитель, новый, тег, порядок):
    место = порядок.index(тег) if тег in порядок else len(порядок)
    for i, д in enumerate(родитель.children):
        if д.kind == _ЭЛ and _имя_тега(д) in порядок and порядок.index(_имя_тега(д)) > место:
            return добавить(родитель, новый, i)
    return добавить(родитель, новый)


# ═════════════════════════ пакет OOXML ═════════════════════════

_RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_CT_PNG = "image/png"
_ПРОЛОГ = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


class _Пакет:
    """Мост фасада к частям, деревьям и отношениям открытого OpenPackage."""

    def __init__(self, milieu, данные=None):
        self.milieu = milieu
        self.мост = _Мост(milieu.organism)
        self.пакет = _либа(_ooxml.unpack, данные, self.мост)
        self.деревья = self.пакет.trees

    def есть(self, имя):
        return self.пакет.has_part(имя)

    def дерево(self, имя):
        return _либа(self.пакет.current_tree, имя)

    def корень(self, имя):
        return self.дерево(имя).first_element()

    def новая_часть(self, имя, xml_или_байты, тип):
        self.пакет.set_part(имя, xml_или_байты, тип)

    def тип_по_расширению(self, расширение, тип):
        self.пакет.ensure_default_type(расширение, тип)

    def отношения(self, владелец):
        return self.пакет.rels_of(владелец)

    def владелец(self, узел):
        """Имя загруженной части, в дереве которой находится узел."""
        корни = {id(дерево.first_element()): имя for имя, дерево in self.деревья.items()}
        self.мост.stress(1 + len(корни))
        while узел is not None:
            self.мост.stress(1)
            имя = корни.get(id(узел))
            if имя is not None:
                return имя
            узел = узел.parent
        _отказ("the XML element does not belong to a current part of this document")

    def цель(self, владелец, rid):
        """Имя части по rId владельца (путь цели — относительно папки владельца)."""
        for r, _т, цель, режим in self.отношения(владелец):
            if r == rid:
                if режим == "External":
                    return None
                return _путь_цели(владелец, цель)
        return None

    def новое_отношение(self, владелец, тип, цель, внешнее=False):
        фрагмент = self.пакет.new_fragment()
        rid = фрагмент.next_rid(владелец)
        фрагмент.add_rel(владелец, rid, тип if "://" in тип else _RT + тип, цель,
                         "External" if внешнее else None)
        self.пакет.attach_fragment(фрагмент)
        return rid

    def свободное_имя(self, шаблон):
        n = 1
        while self.пакет.has_part(шаблон % n):
            n += 1
        return шаблон % n

    def в_байты(self):
        return _либа(self.пакет.to_bytes)

    def закрыть(self):
        self.деревья.clear()
        self.мост.вернуть_всё()


_ПРОСТРАНСТВА = {
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "wpc": "http://schemas.microsoft.com/office/word/2010/wordprocessingCanvas",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dcterms": "http://purl.org/dc/terms/", "dc": "http://purl.org/dc/elements/1.1/",
}


# OOXML-узел хранит ссылку на то же дерево, что и объект документа. Пока новый
# узел отдельно, за него отвечает его мост; при вставке расход переходит владельцу.
_XML_NS_MAP = {**_ПРОСТРАНСТВА, **_ooxml.NS,
               "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
               "v": "urn:schemas-microsoft-com:vml"}
_ПРЕФИКСЫ = {uri: prefix for prefix, uri in _XML_NS_MAP.items()}
_XML_LOCAL = re.compile(r"[A-Za-z_][A-Za-z0-9._-]*\Z")
_XML_BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _xml_name(name):
    if name.startswith("{") and "}" in name:
        uri, local = name[1:].split("}", 1)
    elif ":" in name:
        prefix, local = name.split(":", 1)
        uri = _XML_NS_MAP.get(prefix)
        if uri is None:
            _отказ("unknown OOXML namespace prefix: %s" % prefix)
    else:
        uri, local = None, name
    if not _XML_LOCAL.fullmatch(local) or local == "xmlns" or (uri is not None and uri not in _XML_NS_MAP.values()):
        _отказ("expected an Office XML name such as w:val, {namespace}tag or an unprefixed attribute")
    return uri, local


class _XmlOwner:
    def __init__(self, milieu, document=None, worksheet=None):
        self.document = document
        self.sheet = worksheet
        self.shared_strings = False
        self.parent = None
        self.budget = None if document is not None else _Мост(milieu.organism)

    def root(self):
        owner = self
        while owner.parent is not None:
            owner = owner.parent
        self.parent = owner if owner is not self else None
        return owner

    def live(self):
        if self.document is not None:
            return self.document._живой().мост
        if self.budget is None:
            _отказ("this XML element has been closed")
        return self.budget

    def changed(self, node, *, inserted=False):
        if self.shared_strings:
            self.document._строки = None
        if self.sheet is None:
            return

        # A new subtree can introduce formulas. Changing text or an attribute
        # only changes a formula if the edited node belongs to that formula.
        if inserted and not node.matches(_S, "f"):
            self.live().stress(len(node.children) + 1)
            pending = node.elements()
            while pending:
                item = pending.pop()
                self.live().stress(len(item.children) + 1)
                if item.matches(_S, "f"):
                    self.sheet._formula_changed(item)
                pending.extend(item.elements())
        ancestor = node
        while ancestor is not None:
            self.live().stress(1)
            if ancestor.matches(_S, "f"):
                self.sheet._formula_changed(ancestor)
                break
            ancestor = ancestor.parent
        while node is not None:
            self.live().stress(1)
            if node.matches(_S, "sheetData"):
                self.sheet._ряды = self.sheet._ячейки = None
                self.sheet._xml_grid_changed = True
                return
            node = node.parent


def _xml_in_scope(node, uri, local, attribute=False):
    return node.qualified_name(uri, local, _ПРЕФИКСЫ.get(uri), attribute)


@typhon_type
class OfficeXmlElement:
    TYPHON_DESCRIPTION = "A live Office XML node. find/findall match direct children by expanded name or a known Office prefix. Keeping a node after removal, replacement or closing the document invalidates it."

    def __init__(self, milieu, node=None, owner=None, detached=False):
        self.milieu = milieu
        self._typhon_handle = None
        self._node = node
        self._owner = owner
        self._detached = detached

    def _live(self):
        owner = self._owner.root()
        owner.live().stress(1)
        if owner.document is not None:
            owner.document._живой().владелец(self._node)
        return owner

    @typhon_visible("Expanded XML name, for example {namespace}p.")
    @property
    def tag(self) -> str:
        self._live()
        uri = self._node.ns()
        return ("{" + uri + "}" if uri else "") + self._node.local()

    @typhon_visible("Read an attribute by expanded or prefixed name. Missing returns default.")
    def get(self, name: str, default: str = None) -> str | None:
        self._live()
        _оплатить_текст(self.milieu.organism, name)
        uri, local = _xml_name(name)
        return self._node.get_ns(uri, local, default) if uri else self._node.get(local, default)

    @typhon_visible("Set an XML attribute to a string. Pass unescaped text.")
    def set(self, name: str, value: str) -> None:
        owner = self._live()
        _оплатить(self.milieu.organism, len(name) + len(value))
        uri, local = _xml_name(name)
        if _XML_BAD_TEXT.search(value):
            _отказ("XML attribute contains an invalid XML character")
        key = _xml_in_scope(self._node, uri, local, attribute=True)
        raw = _экр(value).replace("\r", "&#13;").replace("\n", "&#10;").replace("\t", "&#9;")
        old = self._node.get_raw(key)
        if old is not None and _снять_экр(old) == value:
            return
        owner.live().charge(max(0, len(raw) - len(old)) * 4 if old is not None else 64 + 4 * (len(key) + len(raw)))
        self._node.set(key, raw)
        owner.changed(self._node)

    def _word_property(self, local):
        owner = self._live()
        node = _либа(_ooxml.word_property_child, self._node, local, owner.live())
        return OfficeXmlElement(self.milieu, node, owner)

    @typhon_visible("docx_layout,office_xml::Find or insert the paragraph border group in its schema position under w:pPr.")
    def get_or_add_pBdr(self) -> "OfficeXmlElement":
        return self._word_property("pBdr")

    @typhon_visible("docx_layout,office_xml::Find or insert a paragraph border side: top, left, bottom, right, between or bar.")
    def border_side(self, side: str) -> "OfficeXmlElement":
        if not self._node.matches(_W, "pBdr"):
            _отказ("border_side requires a w:pBdr paragraph border group")
        return self._word_property(side)

    @typhon_visible("Get or create the properties of a Word paragraph in schema order.")
    def get_or_add_pPr(self) -> "OfficeXmlElement":
        return self._word_property("pPr")

    @typhon_visible("Get or create the properties of a Word run in schema order.")
    def get_or_add_rPr(self) -> "OfficeXmlElement":
        return self._word_property("rPr")

    @typhon_visible("Get or create the properties of a Word table cell in schema order.")
    def get_or_add_tcPr(self) -> "OfficeXmlElement":
        return self._word_property("tcPr")

    @typhon_visible("First direct child with this tag (qn('w:p') or 'w:p'), or None.")
    def find(self, tag: str) -> "OfficeXmlElement | None":
        owner = self._live()
        _оплатить(self.milieu.organism, len(tag) + len(self._node.children))
        node = self._node.first_ns(*_xml_name(tag))
        return OfficeXmlElement(self.milieu, node, owner) if node is not None else None

    @typhon_visible("Direct child elements matching tag, in package order.")
    def findall(self, tag: str) -> list:
        owner = self._live()
        _оплатить(self.milieu.organism, len(tag) + len(self._node.children))
        uri, name = _xml_name(tag)
        return [OfficeXmlElement(self.milieu, node, owner) for node in self._node.children
                if node.matches(uri, name)]

    @typhon_visible("Name of the containing part in the Office package, or None before insertion.")
    @property
    def partname(self) -> str | None:
        owner = self._live()
        return owner.document._живой().владелец(self._node) if owner.document is not None else None

    @typhon_visible("Follow an internal relationship from this part, for example a worksheet's table or drawing r:id.")
    def related_part(self, rid: str) -> "OfficeXmlElement":
        return self._related_xml(rid, False)

    @typhon_visible("Follow an internal Office relationship by role, e.g. master.element.related_part_by_type('theme').")
    def related_part_by_type(self, role: str) -> "OfficeXmlElement":
        return self._related_xml(role, True)

    def _related_xml(self, key, by_type):
        owner = self._live()
        if owner.document is None:
            _отказ("attach this element to an Office part before following a relationship")
        package = owner.document._живой()
        source = self.partname
        part = package.пакет.related_part(source, key) if by_type else package.цель(source, key)
        if not part or not package.есть(part):
            _отказ("no internal part for relationship %s in %s" % (key, source))
        mime = package.пакет.content_type_of(part) or ""
        if not (mime.endswith("+xml") or mime in ("text/xml", "application/xml")):
            _отказ("relationship %s points to a non-XML part: %s" % (key, part))
        if isinstance(owner.document, Workbook):
            book = owner.document
            sheet = next((ws for ws in book.worksheets if ws._часть == part), None)
        else:
            sheet = None
        binding = _XmlOwner(self.milieu, owner.document, sheet)
        binding.shared_strings = isinstance(owner.document, Workbook) and part == owner.document._часть_вида("sharedStrings")
        return OfficeXmlElement(self.milieu, package.корень(part), binding)

    @typhon_visible("Text before the first child element. Assigning preserves child elements.")
    @property
    def text(self) -> str | None:
        self._live()
        children = self._node.children
        if children and children[0].kind == _ТЕКСТ:
            _оплатить_текст(self.milieu.organism, children[0].text)
            return _снять_экр(children[0].text)
        return None

    @text.setter
    def text(self, value):
        owner = self._live()
        if value is not None and not isinstance(value, str):
            _не_тот_тип("XML text must be a string or None")
        value = value or ""
        _оплатить(self.milieu.organism, len(value) + len(self._node.children))
        if _XML_BAD_TEXT.search(value):
            _отказ("XML text contains an invalid XML character")
        raw = _экр(value).replace("\r", "&#13;")
        children = self._node.children
        old = children[0].text if children and children[0].kind == _ТЕКСТ else None
        owner.live().charge(max(0, len(raw) - len(old)) * 4 if old is not None else 64 + 4 * len(raw))
        if (old is not None and _снять_экр(old) == value) or (old is None and not value):
            return
        if children and children[0].kind == _ТЕКСТ:
            children.pop(0).parent = None
        if value:
            добавить(self._node, _ooxml.XmlNode(_ТЕКСТ, text=raw), 0)
        owner.changed(self._node)

    @typhon_visible("Append a newly created element as the last child. It becomes part of this tree.")
    def append(self, element: "OfficeXmlElement") -> None:
        self.insert(len(self._node.children), element)

    @typhon_visible("Insert a new element before child element index (zero-based).")
    def insert(self, index: int, element: "OfficeXmlElement") -> None:
        target = self._live()
        source = element._live()
        if source is target or source.document is not None or element._node.parent is not None:
            _отказ("insert expects a newly created detached element, not a node already in a tree")
        budget = target.live()
        budget.stress(len(self._node.children) + 1)
        children = self._node.elements()
        place = max(0, len(children) + index) if index < 0 else index
        offset = self._node.children.index(children[place]) if place < len(children) else None
        # Apply the parser's nesting budget to the final depth before linking
        # either tree. The serializer later sees the same depth.
        ancestor = self._node
        levels = 0
        try:
            while ancestor is not None:
                budget.descend()
                levels += 1
                ancestor = ancestor.parent
            base_depth = levels
            pending = [(element._node, 1)]
            while pending:
                node, depth = pending.pop()
                while levels > depth + base_depth:
                    budget.ascend()
                    levels -= 1
                while levels < depth + base_depth:
                    budget.descend()
                    levels += 1
                node._nsc = None
                budget.stress(len(node.children) + 1)
                pending.extend((child, depth + 1) for child in node.children if child.kind == _ЭЛ)
        finally:
            for _ in range(levels):
                budget.ascend()
        # The same run already paid for the detached subtree. Move the charge
        # between the library budgets without charging its host a second time.
        budget.принять_заряд(source.budget)
        _ooxml.adopt_xml_nodes(self._node, [element._node], offset)
        source.budget = None
        source.parent = target
        target.changed(element._node, inserted=True)

    @typhon_release
    def close(self) -> None:
        if self._detached and self._owner.parent is None and self._owner.budget is not None:
            self._owner.budget.вернуть_всё()
            self._owner.budget = None


def _xml_new(module, name):
    _оплатить_текст(module.milieu.organism, name)
    uri, local = _xml_name(name)
    owner = _XmlOwner(module.milieu)
    node = эл(local)
    owner.budget.charge(192 + 6 * len(name))
    node.tag = _xml_in_scope(node, uri, local)
    return OfficeXmlElement(module.milieu, node, owner, True)


def _xml_qn(self, tag: str) -> str:
    _оплатить_текст(self.milieu.organism, tag)
    uri, local = _xml_name(tag)
    if uri is None:
        _отказ("qn expects a qualified name such as w:val")
    return "{" + uri + "}" + local


def _xml_factory(self, tag: str) -> "OfficeXmlElement":
    return _xml_new(self, tag)


def _xml_property(document_of, node_of, sheet_of=None):
    def element(self) -> "OfficeXmlElement | None":
        document = document_of(self)
        document._живой().мост.stress(1)
        node = node_of(self)
        if node is None:
            return None
        return OfficeXmlElement(self.milieu, node,
                                _XmlOwner(self.milieu, document, sheet_of(self) if sheet_of else None))
    return typhon_visible("office_xml::Live node in the current part. A missing physical cell returns None. A linked header or footer exposes the inherited part when present.")(property(element))


def _путь_цели(владелец, цель):
    return _ooxml.resolve_part_target(владелец, цель)


def _заготовка(milieu, формат, html):
    """Чистый файл от либы: писатель реестра с мостом существа."""
    мост = _Мост(milieu.organism)
    try:
        писатель = _либа(_РЕЕСТР.need, "writers", формат)
        return _либа(писатель.write, html, None, None, None, мост)
    finally:
        мост.вернуть_всё()


# ═════════════════════════ единицы ═════════════════════════

EMU_PT = 12700
EMU_INCH = 914400
EMU_CM = 360000
EMU_MM = 36000
EMU_TWIP = 635


def _число(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a number" % что)
    return значение


def _целое(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, int):
        _не_тот_тип("%s must be a whole number" % что)
    return значение


def _цвет_hex(значение, что="color"):
    """Общее представление прямого цвета в Office XML."""
    if isinstance(значение, RGBColor):
        return str(значение)
    if (isinstance(значение, (tuple, list)) and len(значение) == 3
            and all(type(channel) is int and 0 <= channel <= 255 for channel in значение)):
        return "%02X%02X%02X" % tuple(значение)
    if isinstance(значение, str):
        с = значение.lstrip("#").upper()
        if re.fullmatch(r"[0-9A-F]{6}", с):
            return с
    _отказ("%s must be RGBColor(r, g, b) or a hex string like 'FF0000'" % что)


# ═════════════════════════ перечни (enum) ═════════════════════════
#
# Перечни пакетов — объекты со свойствами-членами. Значения — целые, как у python-docx и
# python-pptx (их члены сравниваются с int). Классы собираются по таблице: у каждого члена
# своё описание и аннотация возврата (механика читает `__annotations__`).

_ПЕРЕЧНИ = []


def _перечень(имя, описание, члены):
    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    тело = {"__init__": __init__, "TYPHON_DESCRIPTION": описание,
            "__doc__": "Перечень %s — как в пакете-образце." % имя}
    for член, (значение, текст) in члены.items():
        def геттер(self, _з=значение):
            self.milieu.organism.stress(1)
            return _з
        геттер.__name__ = член
        геттер.__annotations__ = {"return": type(значение).__name__}
        тело[член] = typhon_visible(текст)(property(геттер))
    класс = typhon_type(type(имя, (), тело))
    _ПЕРЕЧНИ.append(класс)
    return класс


def _члены(текст_вида, **члены):
    """Члены перечня одной строкой: имя=значение, описание по шаблону."""
    return {имя: (з, текст_вида % имя.replace("_", " ").lower()) for имя, з in члены.items()}


# MS Office enum values are shared; WordprocessingML and DrawingML use distinct tokens.
_THEME_COLORS = (
    ("DARK_1", "dark1", "dk1"), ("LIGHT_1", "light1", "lt1"),
    ("DARK_2", "dark2", "dk2"), ("LIGHT_2", "light2", "lt2"),
    *((f"ACCENT_{n}", f"accent{n}", f"accent{n}") for n in range(1, 7)),
    ("HYPERLINK", "hyperlink", "hlink"), ("FOLLOWED_HYPERLINK", "followedHyperlink", "folHlink"),
    ("TEXT_1", "text1", "tx1"), ("BACKGROUND_1", "background1", "bg1"),
    ("TEXT_2", "text2", "tx2"), ("BACKGROUND_2", "background2", "bg2"),
)
MSO_THEME_COLOR_INDEX = _перечень(
    "MSO_THEME_COLOR_INDEX", "Color slots shared by Word and PowerPoint.",
    _члены("Theme color: %s.", **{row[0]: i for i, row in enumerate(_THEME_COLORS, 1)},
           NOT_THEME_COLOR=0, MIXED=-2))


def _theme_token(value, column):
    if type(value) is not int or not 1 <= value <= len(_THEME_COLORS):
        _отказ("theme_color requires a color slot from MSO_THEME_COLOR_INDEX")
    return _THEME_COLORS[value - 1][column]


def _theme_index(token, column):
    return next((i for i, row in enumerate(_THEME_COLORS, 1) if row[column] == token), None)


WD_ALIGN_PARAGRAPH = _перечень(
    "WD_ALIGN_PARAGRAPH", "Paragraph alignment, as docx.enum.text.WD_ALIGN_PARAGRAPH.",
    _члены("Paragraph alignment: %s.", LEFT=0, CENTER=1, RIGHT=2, JUSTIFY=3, DISTRIBUTE=4))
WD_BREAK = _перечень(
    "WD_BREAK", "Break kinds for run.add_break(), as docx.enum.text.WD_BREAK.",
    _члены("Break kind: %s.", LINE=6, PAGE=7, COLUMN=8))
WD_COLOR_INDEX = _перечень(
    "WD_COLOR_INDEX", "Highlight colors for font.highlight_color, as "
    "docx.enum.text.WD_COLOR_INDEX.",
    _члены("Highlight color: %s.", AUTO=0, BLACK=1, BLUE=2, TURQUOISE=3, BRIGHT_GREEN=4,
           PINK=5, RED=6, YELLOW=7, WHITE=8, DARK_BLUE=9, TEAL=10, GREEN=11, VIOLET=12,
           DARK_RED=13, DARK_YELLOW=14, GRAY_50=15, GRAY_25=16))
WD_UNDERLINE = _перечень(
    "WD_UNDERLINE", "Underline kinds for font.underline, as docx.enum.text.WD_UNDERLINE.",
    _члены("Underline: %s.", NONE=0, SINGLE=1, WORDS=2, DOUBLE=3, DOTTED=4, THICK=6,
           DASH=7, WAVY=11))
WD_LINE_SPACING = _перечень(
    "WD_LINE_SPACING", "Line spacing rules, as docx.enum.text.WD_LINE_SPACING.",
    _члены("Line spacing rule: %s.", SINGLE=0, ONE_POINT_FIVE=1, DOUBLE=2, AT_LEAST=3,
           EXACTLY=4, MULTIPLE=5))
WD_TABLE_ALIGNMENT = _перечень(
    "WD_TABLE_ALIGNMENT", "Table alignment on the page, as docx.enum.table.WD_TABLE_ALIGNMENT.",
    _члены("Table alignment: %s.", LEFT=0, CENTER=1, RIGHT=2))
WD_ALIGN_VERTICAL = _перечень(
    "WD_ALIGN_VERTICAL", "Vertical alignment in a table cell, as "
    "docx.enum.table.WD_ALIGN_VERTICAL (also WD_CELL_VERTICAL_ALIGNMENT).",
    _члены("Vertical alignment: %s.", TOP=0, CENTER=1, BOTTOM=3, BOTH=101))
WD_ORIENT = _перечень(
    "WD_ORIENT", "Page orientation, as docx.enum.section.WD_ORIENT.",
    _члены("Orientation: %s.", PORTRAIT=0, LANDSCAPE=1))
WD_SECTION = _перечень(
    "WD_SECTION", "Section start kinds, as docx.enum.section.WD_SECTION.",
    _члены("Section starts: %s.", CONTINUOUS=0, NEW_COLUMN=1, NEW_PAGE=2, EVEN_PAGE=3,
           ODD_PAGE=4))
WD_STYLE_TYPE = _перечень(
    "WD_STYLE_TYPE", "Style kinds, as docx.enum.style.WD_STYLE_TYPE.",
    _члены("Style kind: %s.", PARAGRAPH=1, CHARACTER=2, TABLE=3, LIST=4))


# ═════════════════════════════════════════════════════════════════════════════════════
#                                       python-docx
# ═════════════════════════════════════════════════════════════════════════════════════

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_ВЫРАВНИВАНИЕ_W = {0: "left", 1: "center", 2: "right", 3: "both", 4: "distribute"}
_ВЫРАВНИВАНИЕ_W_ОБР = {"left": 0, "start": 0, "center": 1, "right": 2, "end": 2, "both": 3,
                       "justify": 3, "distribute": 4}
_ПОДСВЕТКА = {1: "black", 2: "blue", 3: "cyan", 4: "green", 5: "magenta", 6: "red",
              7: "yellow", 8: "white", 9: "darkBlue", 10: "darkCyan", 11: "darkGreen",
              12: "darkMagenta", 13: "darkRed", 14: "darkYellow", 15: "darkGray",
              16: "lightGray"}
_ПОДСВЕТКА_ОБР = {в: к for к, в in _ПОДСВЕТКА.items()}
_ПОДЧЁРК = {1: "single", 2: "words", 3: "double", 4: "dotted", 6: "thick", 7: "dash",
            11: "wave"}
_ПОДЧЁРК_ОБР = {в: к for к, в in _ПОДЧЁРК.items()}

# Порядок детей по схеме ECMA-376 (CT_RPr, CT_PPr, CT_TcPr, CT_TblPr, CT_SectPr).
_ПОРЯДОК_RPR = ["w:" + name for name in _ooxml.WORD_PROPERTY_ORDER["rPr"]]
_ПОРЯДОК_PPR = ["w:" + name for name in _ooxml.WORD_PROPERTY_ORDER["pPr"]]
_ПОРЯДОК_TCPR = ["w:" + name for name in _ooxml.WORD_PROPERTY_ORDER["tcPr"]]
_ПОРЯДОК_TBLPR = ["w:" + name for name in _ooxml.WORD_PROPERTY_ORDER["tblPr"]]
_ПОРЯДОК_SECTPR = ["w:" + name for name in _ooxml.WORD_PROPERTY_ORDER["sectPr"]]

# Встроенные имена стилей: в файле — строчными (так пишет Word), скрипту — как в интерфейсе.
_ИМЕНА_UI = {"caption": "Caption", "footer": "Footer", "header": "Header", "title": "Title"}
for _n in range(1, 10):
    _ИМЕНА_UI["heading %d" % _n] = "Heading %d" % _n
_ИМЕНА_ФАЙЛА = {в: к for к, в in _ИМЕНА_UI.items()}


def _да_нет(узел):
    """Логическое свойство OOXML (<w:b/>, <w:b w:val="0"/>) → True/False."""
    з = атр(узел, "w:val")
    return з not in ("0", "false", "off")


def _length_binary(symbol, operation, *, reflected=False, compare=False):
    def apply(self, other):
        self.milieu.organism.stress(1)
        if isinstance(other, Length):
            other = other._emu
        if not isinstance(other, (int, float)):
            return NOT_MINE
        if isinstance(other, int):
            self.milieu.organism.stress_magnitude(abs(other), БИТ_ДЛИНЫ)
        return operation(other, self._emu) if reflected else operation(self._emu, other)
    decorator = _кит.typhon_compare(symbol) if compare else _кит.typhon_operator(symbol, reflected=reflected)
    return decorator(apply)


@typhon_type
class Length:
    TYPHON_DESCRIPTION = "An Office length in English Metric Units. Convert with .pt, .inches, .cm, .mm, .twips or .emu. Arithmetic gives numbers in EMU."

    def __init__(self, milieu, emu=0):
        self.milieu = milieu
        self._typhon_handle = None
        self._emu = emu

    def _unit(scale, description):
        def read(self):
            self.milieu.organism.stress(1)
            return self._emu / scale
        read.__annotations__ = {"return": float}
        return typhon_visible(description)(property(read))

    pt = _unit(EMU_PT, "Length in points.")
    inches = _unit(EMU_INCH, "Length in inches.")
    cm = _unit(EMU_CM, "Length in centimetres.")
    mm = _unit(EMU_MM, "Length in millimetres.")
    del _unit

    @typhon_visible("Whole English Metric Units.")
    @property
    def emu(self) -> int:
        self.milieu.organism.stress(1)
        return self._emu

    @typhon_visible("Twentieths of a point, rounded to the nearest whole twip.")
    @property
    def twips(self) -> int:
        self.milieu.organism.stress(1)
        return round(self._emu / EMU_TWIP)

    @_кит.typhon_int
    def __int__(self):
        return self.emu

    @_кит.typhon_float
    def __float__(self):
        return float(self.emu)

    @_кит.typhon_bool
    def __bool__(self):
        return bool(self.emu)

    @typhon_str
    def __str__(self):
        return str(self.emu)

    @typhon_repr
    def __repr__(self):
        return str(self.emu)

    @_кит.typhon_unary("-")
    def __neg__(self):
        return -self.emu

    @_кит.typhon_unary("+")
    def __pos__(self):
        return self.emu

    @_кит.typhon_unary("abs")
    def __abs__(self):
        return abs(self.emu)

    __add__ = _length_binary("+", operator.add)
    __radd__ = _length_binary("+", operator.add, reflected=True)
    __sub__ = _length_binary("-", operator.sub)
    __rsub__ = _length_binary("-", operator.sub, reflected=True)
    __mul__ = _length_binary("*", operator.mul)
    __rmul__ = _length_binary("*", operator.mul, reflected=True)
    __truediv__ = _length_binary("/", operator.truediv)
    __rtruediv__ = _length_binary("/", operator.truediv, reflected=True)
    __floordiv__ = _length_binary("//", operator.floordiv)
    __rfloordiv__ = _length_binary("//", operator.floordiv, reflected=True)
    __mod__ = _length_binary("%", operator.mod)
    __rmod__ = _length_binary("%", operator.mod, reflected=True)
    __eq__ = _length_binary("==", operator.eq, compare=True)
    __ne__ = _length_binary("!=", operator.ne, compare=True)
    __lt__ = _length_binary("<", operator.lt, compare=True)
    __le__ = _length_binary("<=", operator.le, compare=True)
    __gt__ = _length_binary(">", operator.gt, compare=True)
    __ge__ = _length_binary(">=", operator.ge, compare=True)


def _length_property(getter, setter=None):
    """Expose absolute EMU values as lengths, preserving inherited values and line multiples."""
    @wraps(getter)
    def read(self):
        value = getter(self)
        return Length(self.milieu, value) if isinstance(value, int) else value
    multiple = float in get_args(getter.__annotations__.get("return"))
    read.__annotations__ = {"return": Length | float | None if multiple else Length | None}
    return property(read, setter)


def _емю_из_твипов(т):
    return None if т is None else int(round(float(т) * EMU_TWIP))


def _твипы(емю):
    return str(int(round(емю / EMU_TWIP)))


def _длина(значение, что):
    """Длина python-docx — целое число EMU (Pt(12) == 152400). None — снять."""
    if isinstance(значение, Length):
        return значение.emu
    if значение is None:
        return None
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a length such as Pt(12), Inches(1) or Cm(2)" % что)
    return int(значение)


# ── шаблон нового документа ──

_СТИЛИ_ДОБАВИТЬ = (
    '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr>'
    '<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="4" w:color="4F81BD"/></w:pBdr>'
    '<w:spacing w:after="300" w:line="240" w:lineRule="auto"/><w:contextualSpacing/></w:pPr>'
    '<w:rPr><w:rFonts w:asciiTheme="majorHAnsi" w:hAnsiTheme="majorHAnsi"/>'
    '<w:color w:val="17365D"/><w:spacing w:val="5"/><w:kern w:val="28"/><w:sz w:val="52"/>'
    '</w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Subtitle"><w:name w:val="Subtitle"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:rPr><w:i/>'
    '<w:color w:val="4F81BD"/><w:sz w:val="24"/></w:rPr></w:style>'
    '%(заголовки)s'
    '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/>'
    '<w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:ind w:left="720"/>'
    '<w:contextualSpacing/></w:pPr></w:style>'
    '%(списки)s'
    '<w:style w:type="paragraph" w:styleId="NoSpacing"><w:name w:val="No Spacing"/>'
    '<w:qFormat/><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr>'
    '</w:style>'
    '<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:rPr><w:i/>'
    '<w:color w:val="404040"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="IntenseQuote"><w:name w:val="Intense Quote"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr>'
    '<w:ind w:left="936" w:right="936"/></w:pPr><w:rPr><w:b/><w:i/><w:color w:val="4F81BD"/>'
    '</w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Caption"><w:name w:val="caption"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr>'
    '<w:spacing w:line="240" w:lineRule="auto"/></w:pPr><w:rPr><w:b/><w:color w:val="4F81BD"/>'
    '<w:sz w:val="18"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="BodyText"><w:name w:val="Body Text"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="120"/></w:pPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Header"><w:name w:val="header"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:tabs><w:tab w:val="center" w:pos="4680"/>'
    '<w:tab w:val="right" w:pos="9360"/></w:tabs><w:spacing w:after="0" w:line="240" '
    'w:lineRule="auto"/></w:pPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Footer"><w:name w:val="footer"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:tabs><w:tab w:val="center" w:pos="4680"/>'
    '<w:tab w:val="right" w:pos="9360"/></w:tabs><w:spacing w:after="0" w:line="240" '
    'w:lineRule="auto"/></w:pPr></w:style>'
    '<w:style w:type="character" w:default="1" w:styleId="DefaultParagraphFont">'
    '<w:name w:val="Default Paragraph Font"/><w:uiPriority w:val="1"/><w:semiHidden/>'
    '</w:style>'
    '<w:style w:type="character" w:styleId="Strong"><w:name w:val="Strong"/><w:qFormat/>'
    '<w:rPr><w:b/><w:bCs/></w:rPr></w:style>'
    '<w:style w:type="character" w:styleId="Emphasis"><w:name w:val="Emphasis"/><w:qFormat/>'
    '<w:rPr><w:i/><w:iCs/></w:rPr></w:style>'
    '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/>'
    '<w:rPr><w:color w:val="0000FF"/><w:u w:val="single"/></w:rPr></w:style>'
    '<w:style w:type="table" w:default="1" w:styleId="TableNormal">'
    '<w:name w:val="Normal Table"/><w:uiPriority w:val="99"/><w:semiHidden/><w:tblPr>'
    '<w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar><w:top w:w="0" w:type="dxa"/>'
    '<w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/>'
    '<w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
    '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/>'
    '<w:basedOn w:val="TableNormal"/><w:pPr><w:spacing w:after="0" w:line="240" '
    'w:lineRule="auto"/></w:pPr><w:tblPr><w:tblBorders>%(рамка)s</w:tblBorders></w:tblPr>'
    '</w:style>')

_РАМКА = "".join('<w:%s w:val="single" w:sz="4" w:space="0" w:color="auto"/>' % с
                 for с in ("top", "left", "bottom", "right", "insideH", "insideV"))

_КЕГЛИ_ЗАГОЛОВКОВ = {1: 28, 2: 26, 3: 22, 4: 22, 5: 22, 6: 22, 7: 22, 8: 22, 9: 22}


def _стиль_заголовка(n):
    курсив = "<w:i/>" if n in (4, 7, 9) else ""
    return ('<w:style w:type="paragraph" w:styleId="Heading%d"><w:name w:val="heading %d"/>'
            '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:uiPriority w:val="9"/>'
            '<w:qFormat/><w:pPr><w:keepNext/><w:keepLines/><w:spacing w:before="%d" '
            'w:after="0"/><w:outlineLvl w:val="%d"/></w:pPr><w:rPr>'
            '<w:rFonts w:asciiTheme="majorHAnsi" w:hAnsiTheme="majorHAnsi"/><w:b/>%s'
            '<w:color w:val="%s"/><w:sz w:val="%d"/></w:rPr></w:style>'
            % (n, n, 480 if n == 1 else 200, n - 1, курсив,
               "365F91" if n == 1 else "4F81BD", _КЕГЛИ_ЗАГОЛОВКОВ[n]))


def _стиль_списка(ид, имя, номер, уровень):
    return ('<w:style w:type="paragraph" w:styleId="%s"><w:name w:val="%s"/>'
            '<w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:numPr><w:ilvl w:val="%d"/>'
            '<w:numId w:val="%d"/></w:numPr><w:ind w:left="%d" w:hanging="360"/>'
            '<w:contextualSpacing/></w:pPr></w:style>' % (ид, имя, уровень, номер,
                                                           720 + 360 * уровень))


def _стили_шаблона():
    списки = []
    for вид, номер in (("Bullet", 1), ("Number", 2)):
        for уровень in range(3):
            хвост = "" if уровень == 0 else " %d" % (уровень + 1)
            ид = "List%s%s" % (вид, хвост.strip())
            списки.append(_стиль_списка(ид, "List %s%s" % (вид, хвост), номер, уровень))
    return _СТИЛИ_ДОБАВИТЬ % {"заголовки": "".join(_стиль_заголовка(n) for n in range(1, 10)),
                              "списки": "".join(списки), "рамка": _РАМКА}


_НУМЕРАЦИЯ_ДЕСЯТИЧНАЯ = (
    '<w:abstractNum w:abstractNumId="1">%s</w:abstractNum>'
    % "".join('<w:lvl w:ilvl="%d"><w:start w:val="1"/><w:numFmt w:val="%s"/>'
              '<w:lvlText w:val="%%%d."/><w:lvlJc w:val="left"/><w:pPr>'
              '<w:ind w:left="%d" w:hanging="360"/></w:pPr></w:lvl>'
              % (у, ("decimal", "lowerLetter", "lowerRoman")[у % 3], у + 1, 720 + 360 * у)
              for у in range(9)))


def _новый_docx(milieu):
    """Заготовка либы, приведённая к пустому документу python-docx: тело без абзацев,
    стили с встроенными именами Word, нумерация маркированная и десятичная."""
    данные = _заготовка(milieu, "docx", "<document><p></p></document>")
    пакет = _Пакет(milieu, данные)
    тело = пакет.корень("word/document.xml").first_ns(_XML_NS_MAP["w"], "body")
    for п in дети(тело, "w:p"):
        убрать(п)
    # стили: встроенные заголовки либы заменяются полным набором
    стили = пакет.корень("word/styles.xml")
    for с in дети(стили, "w:style"):
        if атр(с, "w:styleId", "").startswith("Heading"):
            убрать(с)
    добавка = _ooxml.parse('<w:styles xmlns:w="%s">%s</w:styles>' % (_W, _стили_шаблона()),
                           пакет.мост).first_element()
    for с in дети(добавка):
        добавить(стили, с)
    # нумерация: второй список (десятичный) рядом с маркированным либы
    нум = пакет.корень("word/numbering.xml")
    абстр = _ooxml.parse('<w:numbering xmlns:w="%s">%s</w:numbering>'
                         % (_W, _НУМЕРАЦИЯ_ДЕСЯТИЧНАЯ), пакет.мост).first_element()
    первый_num = первый(нум, "w:num")
    место = нум.children.index(первый_num) if первый_num is not None else len(нум.children)
    for с in дети(абстр):
        добавить(нум, с, место)
    добавить(нум, эл("w:num", {"w:numId": "2"}, эл("w:abstractNumId", {"w:val": "1"})))
    # лист как у шаблона python-docx: Letter, поля 1", колонтитулы 0,5"
    раздел = первый(тело, "w:sectPr")
    if раздел is not None:
        задать(по_порядку(раздел, "w:pgSz", _ПОРЯДОК_SECTPR), "w:w", "12240")
        задать(по_порядку(раздел, "w:pgSz", _ПОРЯДОК_SECTPR), "w:h", "15840")
        поля = по_порядку(раздел, "w:pgMar", _ПОРЯДОК_SECTPR)
        for имя, з in (("w:top", "1440"), ("w:right", "1800"), ("w:bottom", "1440"),
                       ("w:left", "1800"), ("w:header", "720"), ("w:footer", "720"),
                       ("w:gutter", "0")):
            задать(поля, имя, з)
    return пакет


# ── документ ──

@typhon_type
class Document:
    """Документ Word: пакет либы и дерево главной части."""

    TYPHON_QUALNAME = "docx.document.Document"
    TYPHON_DESCRIPTION = (
        ("A Word document: docx.Document() makes a new one, docx.Document('file.docx') "
        "opens one. Paragraphs, runs, tables, pictures, sections, headers and footers, "
        "styles. Untouched parts of an opened file are saved back as they were."))

    element = _xml_property(lambda obj: obj, lambda obj: obj._корень())

    def __init__(self, milieu, пакет=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пакет = пакет
        self._главная = None
        if пакет is not None:
            self._главная = пакет.пакет.main_document() or "word/document.xml"

    # ── внутреннее ──

    def _живой(self):
        if self._пакет is None:
            _отказ("this document has been closed")
        return self._пакет

    def _корень(self):
        return self._живой().корень(self._главная)

    def _тело(self):
        return self._корень().first_ns(_XML_NS_MAP["w"], "body")

    @typhon_visible("Documents extension. Drawing canvases in the document body, in document order.")
    @property
    def drawing_canvases(self) -> list:
        return [DrawingShapes(self.milieu, self, node=node)
                for node in _drawing_descendants(self._тело(), self._живой().мост)
                if node.matches(_XML_NS_MAP["wpc"], "wpc")]

    @typhon_visible("Documents extension. Append an inline Word drawing canvas, with size in EMU.")
    def add_drawing_canvas(self, width: object, height: object) -> "DrawingShapes":
        w, h = _длина(width, "width"), _длина(height, "height")
        if not w or not h or min(w, h) <= 0:
            _отказ("canvas width and height must be positive lengths")
        number = _следующий_номер_рисунка(self)
        canvas = эл("wpc:wpc", None, эл("wpc:bg"), эл("wpc:whole"))
        data = эл("a:graphicData", {"uri": _XML_NS_MAP["wpc"]}, canvas)
        inline = эл("wp:inline", None, эл("wp:extent", {"cx": w, "cy": h}),
                    эл("wp:docPr", {"id": number, "name": "Canvas %d" % number}),
                    эл("a:graphic", None, data))
        self._добавить_блок(эл("w:p", None, эл("w:r", None, эл("w:drawing", None, inline))))
        return DrawingShapes(self.milieu, self, node=canvas)

    def _стили(self):
        п = self._живой()
        имя = п.цель(self._главная, self._rid_вида("styles"))
        return п.корень(имя) if имя and п.есть(имя) else None

    def _rid_вида(self, вид):
        for rid, тип, _ц, _р in self._живой().отношения(self._главная):
            if тип.endswith("/" + вид):
                return rid
        return None

    def _часть_вида(self, вид):
        rid = self._rid_вида(вид)
        return self._живой().цель(self._главная, rid) if rid else None

    def _блок_вставки(self):
        """Куда вставлять новый блок тела: перед завершающим sectPr."""
        тело = self._тело()
        послед = тело.children[-1] if тело.children else None
        if послед is not None and послед.kind == _ЭЛ and _имя_тега(послед) == "w:sectPr":
            return тело, тело.children.index(послед)
        return тело, None

    def _добавить_блок(self, узел):
        тело, где = self._блок_вставки()
        return добавить(тело, узел, где)

    def _ширина_полосы(self):
        с = self.sections[-1]
        ш, л, п = с.page_width, с.left_margin, с.right_margin
        if ш is None:
            return 5486400
        return ш - (л or 0) - (п or 0)

    # стили по имени

    def _узлы_стилей(self):
        с = self._стили()
        return дети(с, "w:style") if с is not None else []

    def _ид_стиля(self, имя, вид):
        """Имя стиля (как в интерфейсе) → styleId. Нет такого — KeyError, как у python-docx."""
        if имя is None:
            return None
        if isinstance(имя, Style):
            имя = имя.name
        if not isinstance(имя, str):
            _не_тот_тип("style must be a style name such as 'Heading 1'")
        в_файле = _ИМЕНА_ФАЙЛА.get(имя, имя)
        for с in self._узлы_стилей():
            if атр(первый(с, "w:name"), "w:val") in (в_файле, имя):
                тип = атр(с, "w:type", "paragraph")
                if вид is not None and тип != вид:
                    _отказ("style '%s' is a %s style, not a %s style" % (имя, тип, вид))
                return атр(с, "w:styleId")
        if вид == "table" and _похоже_на_стиль_таблицы(имя):
            return self._добавить_стиль_таблицы(имя)
        raise FacadeRefusal("value", "no style with name '%s'" % имя)

    def _стиль_по_иду(self, ид):
        for с in self._узлы_стилей():
            if атр(с, "w:styleId") == ид:
                return с
        return None

    def _добавить_стиль_таблицы(self, имя):
        """Встроенный стиль таблицы Word, которого нет в шаблоне: рамка-сетка и шапка
        заливкой — как у его тёмных и светлых сеток, без полной таблицы тем Word."""
        ид = re.sub(r"[^A-Za-z0-9]", "", имя) or "TableStyle"
        стили = self._стили()
        xml = ('<w:style xmlns:w="%s" w:type="table" w:styleId="%s"><w:name w:val="%s"/>'
               '<w:basedOn w:val="TableNormal"/><w:tblPr><w:tblBorders>%s</w:tblBorders>'
               '</w:tblPr><w:tblStylePr w:type="firstRow"><w:rPr><w:b/></w:rPr><w:tcPr>'
               '<w:shd w:val="clear" w:color="auto" w:fill="D9E2F3"/></w:tcPr>'
               '</w:tblStylePr></w:style>' % (_W, ид, _экр(имя), _РАМКА))
        узел = _ooxml.parse(xml, self._живой().мост).first_element()
        узел.attrs = [(к, з) for к, з in узел.attrs if к != "xmlns:w"]
        добавить(стили, узел)
        return ид

    # ── видимое ──

    @typhon_visible("All body paragraphs in order (not those inside tables), as a list.")
    @property
    def paragraphs(self) -> list:
        self.milieu.organism.stress(1)
        узлы = дети(self._тело(), "w:p")
        число = len(узлы)
        self.milieu.organism.stress(число)
        return [Paragraph(self.milieu, self, у) for у in узлы]

    @typhon_visible("All top-level tables in order, as a list of Table.")
    @property
    def tables(self) -> list:
        self.milieu.organism.stress(1)
        return [Table(self.milieu, self, у) for у in дети(self._тело(), "w:tbl")]

    @typhon_visible(
        "Add a paragraph at the end: add_paragraph(text='', style=None). Returns the "
        "Paragraph. style is a name such as 'List Bullet', 'List Number', 'Quote'.")
    def add_paragraph(self, text: str = "", style: object = None) -> "Paragraph":
        self.milieu.organism.stress(1)
        п = Paragraph(self.milieu, self, self._добавить_блок(эл("w:p")))
        if text:
            п.add_run(text)
        if style is not None:
            п.style = style
        return п

    @typhon_visible(
        "Add a heading: add_heading(text='', level=1). Level 0 is the 'Title' style, levels "
        "1 to 9 are 'Heading 1' to 'Heading 9'. Returns the Paragraph.")
    def add_heading(self, text: str = "", level: int = 1) -> "Paragraph":
        self.milieu.organism.stress(1)
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 9:
            _отказ('level must be in range 0-9')
        return self.add_paragraph(text, "Title" if level == 0 else "Heading %d" % level)

    @typhon_visible("End the page here: adds a paragraph holding a page break. Returns it.")
    def add_page_break(self) -> "Paragraph":
        self.milieu.organism.stress(1)
        п = self.add_paragraph()
        п.add_run().add_break(7)
        return п

    @typhon_visible(
        "Add a table at the end: add_table(rows, cols, style=None). Columns share the text "
        "width evenly. Returns the Table; without a style it has no borders, as in Word — "
        "pass style='Table Grid' for a grid.")
    def add_table(self, rows: int, cols: int, style: object = None) -> "Table":
        self.milieu.organism.stress(1)
        for з, что in ((rows, "rows"), (cols, "cols")):
            if isinstance(з, bool) or not isinstance(з, int) or з < 0:
                _не_тот_тип("%s must be a whole number" % что)
        self.milieu.organism.stress_magnitude(rows, БИТ_ДЛИНЫ)
        self.milieu.organism.stress(rows)
        self.milieu.organism.stress_magnitude(cols, БИТ_ДЛИНЫ)
        self.milieu.organism.stress(cols)
        т = Table(self.milieu, self, self._добавить_блок(_новая_таблица(
            rows, cols, self._ширина_полосы())))
        if style is not None:
            т.style = style
        return т

    @typhon_visible(
        "Add a picture in its own paragraph: add_picture(image_path, width=None, "
        "height=None, svg='raster'). SVG is embedded as PNG. Use svg='vector' for SVG and PNG. Returns "
        "the InlineShape.")
    def add_picture(self, image_path_or_stream: object, width: object = None,
                    height: object = None, svg: str = "raster") -> "InlineShape":
        self.milieu.organism.stress(1)
        picture = _подготовить_рисунок(self.milieu, self._живой(), image_path_or_stream, width, height, svg)
        return self.add_paragraph().add_run()._вставить_рисунок(picture)

    @typhon_visible(
        "Start a new section: add_section(start_type=WD_SECTION.NEW_PAGE). It takes the "
        "page setup of the last one. Returns the Section.")
    def add_section(self, start_type: int = 2) -> "Section":
        self.milieu.organism.stress(1)
        if start_type not in (0, 1, 2, 3, 4):
            _отказ("start_type must be a WD_SECTION value")
        тело = self._тело()
        послед = первый(тело, "w:sectPr")
        if послед is None:
            послед = добавить(тело, эл("w:sectPr"))
        копия = _ooxml.parse(_ooxml.serialize(послед), self._живой().мост).first_element()
        for ссылка in дети(послед, "w:headerReference") + дети(послед, "w:footerReference"):
            убрать(ссылка)
        п = эл("w:p", None, эл("w:pPr", None, копия))
        self._добавить_блок(п)
        с = Section(self.milieu, self, послед)
        с.start_type = start_type
        return с

    @typhon_visible("Sections of the document (page size, margins, orientation, headers), "
                    "as a list.")
    @property
    def sections(self) -> list:
        self.milieu.organism.stress(1)
        return [Section(self.milieu, self, узел)
                for узел in _ooxml._word_sections_for_edit(self._тело())]

    @typhon_visible(
        "Styles by name: doc.styles['Normal'].font.size = Pt(12); 'Heading 1' in "
        "doc.styles; for style in doc.styles. Names are as Word shows them ('Heading 1', "
        "'List Bullet', 'Table Grid').")
    @property
    def styles(self) -> "Styles":
        self.milieu.organism.stress(1)
        итог = {}
        for с in self._узлы_стилей():
            ст = Style(self.milieu, self, с)
            итог[ст.name] = ст
        return Styles(self.milieu, итог)

    @typhon_visible(
        ("Document properties (title, author, subject, keywords, comments, category, "
        "created, modified, last_modified_by, revision)."))
    @property
    def core_properties(self) -> "CoreProperties":
        self.milieu.organism.stress(1)
        return CoreProperties(self.milieu, self._живой())

    @typhon_visible("All pictures placed in the text, as a list of InlineShape.")
    @property
    def inline_shapes(self) -> list:
        self.milieu.organism.stress(1)
        return [InlineShape(self.milieu, self, у)
                for у in self._корень().find_all_ns(_XML_NS_MAP["wp"], "inline") if у.find_all_ns(_XML_NS_MAP["pic"], "pic")]

    @typhon_visible("Save the document to a .docx file: save('out.docx').")
    def save(self, path_or_stream: object) -> None:
        self.milieu.organism.stress(1)
        _записать(self.milieu, path_or_stream, self._живой().в_байты())

    @typhon_visible(
        ("+::Free the memory held by this document. Optional: everything is freed when the "
        "script ends. The document cannot be used afterwards; a with block — with "
        "docx.Document(p) as d: — calls it at the end."))
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        if self._пакет is not None:
            self._пакет.закрыть()
            self._пакет = None


def _похоже_на_стиль_таблицы(имя):
    return bool(re.fullmatch(
        r"(Light|Medium|Dark|Colorful) (Shading|List|Grid)( \d)?( Accent \d)?|"
        r"(Grid|List|Plain) Table \d( Light| Dark)?( - Accent \d)?|Table [A-Z][a-z]+( \d)?|"
        r"Light Grid|Light List|Light Shading", имя))


def _новая_таблица(строк, столбцов, ширина_емю):
    ширина = int(ширина_емю / EMU_TWIP / max(столбцов, 1))
    тбл = эл("w:tbl", None,
             эл("w:tblPr", None, эл("w:tblW", {"w:type": "auto", "w:w": "0"}),
                эл("w:tblLook", {"w:firstColumn": "1", "w:firstRow": "1",
                                 "w:lastColumn": "0", "w:lastRow": "0", "w:noHBand": "0",
                                 "w:noVBand": "1", "w:val": "04A0"})),
             эл("w:tblGrid", None, *[эл("w:gridCol", {"w:w": str(ширина)})
                                    for _ in range(столбцов)]))
    for _ in range(строк):
        добавить(тбл, _новая_строка(столбцов, ширина))
    return тбл


def _новая_строка(столбцов, ширина):
    return эл("w:tr", None, *[эл("w:tc", None,
                                 эл("w:tcPr", None, эл("w:tcW", {"w:type": "dxa",
                                                                  "w:w": str(ширина)})),
                                 эл("w:p")) for _ in range(столбцов)])


# ── абзац и прогон ──

def _текст_прогона(р):
    """Текст w:r как у python-docx: t, tab → \\t, br/cr → \\n (разрыв страницы — пусто)."""
    out = []
    for д in р.children:
        if д.kind != _ЭЛ:
            continue
        if _имя_тега(д) in ("w:t", "w:delText"):
            out.append(_текст_узла(д))
        elif _имя_тега(д) in ("w:tab", "w:ptab"):
            out.append("\t")
        elif _имя_тега(д) == "w:br":
            if атр(д, "w:type", "textWrapping") == "textWrapping":
                out.append("\n")
        elif _имя_тега(д) == "w:cr":
            out.append("\n")
        elif _имя_тега(д) == "w:noBreakHyphen":
            out.append("-")
    return "".join(out)


def _прогоны(п):
    """Прогоны абзаца по порядку, включая те, что в ссылках и полях (как python-docx 1.x
    для .text)."""
    out = []
    for д in п.children:
        if д.kind != _ЭЛ:
            continue
        if _имя_тега(д) == "w:r":
            out.append(д)
        elif _имя_тега(д) in ("w:hyperlink", "w:ins", "w:smartTag", "w:fldSimple", "w:customXml",
                       "w:sdt"):
            out.extend(_прогоны(д) if _имя_тега(д) != "w:sdt" else
                       _прогоны(д.first_ns(_XML_NS_MAP["w"], "sdtContent") or д))
    return out


def _положить_текст(р, текст):
    """Текст в w:r: \\t → w:tab, \\n → w:br, как run.text = … у python-docx."""
    for д in list(р.children):
        if д.kind == _ЭЛ and _имя_тега(д) != "w:rPr":
            убрать(д)
    кусок = []

    def сбросить():
        if кусок:
            т = эл("w:t", {"xml:space": "preserve"})
            задать_текст(т, "".join(кусок))
            добавить(р, т)
            кусок.clear()
    for с in текст:
        if с == "\t":
            сбросить()
            добавить(р, эл("w:tab"))
        elif с in "\n\r":
            сбросить()
            добавить(р, эл("w:br"))
        else:
            кусок.append(с)
    сбросить()


@typhon_type
class Styles:
    TYPHON_QUALNAME = "docx.styles.styles.Styles"
    TYPHON_DESCRIPTION = (
        "Styles of a document: styles['Heading 1'] by name, 'Normal' in styles, for style "
        "in styles, len(styles).")

    def __init__(self, milieu, по_имени=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._с = dict(по_имени or {})

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        if not isinstance(key, str):
            _не_тот_тип("a style is found by its name, such as 'Heading 1'")
        if key not in self._с:
            _отказ("no style with this name; the names are in [s.name for s in doc.styles]")
        return self._с[key]

    @typhon_contains
    def __contains__(self, key):
        self.milieu.organism.stress(1)
        return key in self._с

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._с)

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._с.values())

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())


@typhon_type
class Paragraph:
    """Абзац: обёртка над w:p (как у python-docx)."""

    TYPHON_QUALNAME = "docx.text.paragraph.Paragraph"
    TYPHON_DESCRIPTION = (
        ("A paragraph: text, runs, style, alignment, paragraph_format; add_run() adds "
        "formatted text."))

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел

    def _ppr(self, создать=True):
        ppr = первый(self._у, "w:pPr")
        if ppr is None and создать:
            ppr = добавить(self._у, эл("w:pPr"), 0)
        return ppr

    @typhon_visible("The paragraph text. Assigning replaces all runs with one run of "
                    "that text.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        return "".join(_текст_прогона(р) for р in _прогоны(self._у))

    @text.setter
    def text(self, значение):
        self.milieu.organism.stress(1)
        self.clear()
        if значение is not None:
            self.add_run(str(значение))

    @typhon_visible("Runs of the paragraph, as a list of Run.")
    @property
    def runs(self) -> list:
        self.milieu.organism.stress(1)
        return [Run(self.milieu, self._д, р) for р in дети(self._у, "w:r")]

    @typhon_visible("Hyperlinks of this paragraph in order. Each has text, address, fragment and url.")
    @property
    def hyperlinks(self) -> list:
        self.milieu.organism.stress(1)
        return [DocxHyperlink(self.milieu, self._д, узел) for узел in дети(self._у, "w:hyperlink")]

    @typhon_visible("Add a link at the end: add_hyperlink(text, address, fragment=''). "
                    "An empty address with a fragment links to a Word bookmark.")
    def add_hyperlink(self, text: str, address: str, fragment: str = "") -> "DocxHyperlink":
        self.milieu.organism.stress(1)
        if not all(isinstance(значение, str) for значение in (text, address, fragment)):
            _не_тот_тип("text, address and fragment must be strings")
        if not text or not (address or fragment):
            _отказ("a hyperlink needs visible text and an address or bookmark")
        _оплатить_текст(self.milieu.organism, text + address + fragment)
        пакет = self._д._живой()
        владелец = пакет.владелец(self._у)
        атрибуты = {"w:anchor": fragment} if fragment else {}
        if address:
            атрибуты["r:id"] = пакет.новое_отношение(владелец, "hyperlink", address, внешнее=True)
        узел = эл("w:hyperlink", атрибуты)
        прогон = добавить(узел, эл("w:r"))
        _положить_текст(прогон, text)
        добавить(self._у, узел)
        return DocxHyperlink(self.milieu, self._д, узел)

    @typhon_visible(
        "Add a run at the end: add_run(text=None, style=None). Returns the Run; set "
        "run.bold, run.italic, run.font.size and so on.")
    def add_run(self, text: str = None, style: object = None) -> "Run":
        self.milieu.organism.stress(1)
        р = Run(self.milieu, self._д, эл("w:r"))
        if text:
            if not isinstance(text, str):
                text = str(text)
            _оплатить_текст(self.milieu.organism, text)
            _положить_текст(р._у, text)
        if style is not None:
            р.style = style
        добавить(self._у, р._у)
        return р

    @typhon_visible("Remove all runs, keep paragraph formatting. Returns this paragraph.")
    def clear(self) -> "Paragraph":
        self.milieu.organism.stress(1)
        for д in list(self._у.children):
            if д.kind == _ЭЛ and _имя_тега(д) != "w:pPr":
                убрать(д)
        return self

    @typhon_visible(
        "Insert a new paragraph just before this one: insert_paragraph_before(text='', "
        "style=None). Returns it.")
    def insert_paragraph_before(self, text: str = "", style: object = None) -> "Paragraph":
        self.milieu.organism.stress(1)
        новый = эл("w:p")
        родитель = self._у.parent
        добавить(родитель, новый, родитель.children.index(self._у))
        п = Paragraph(self.milieu, self._д, новый)
        if text:
            п.add_run(text)
        if style is not None:
            п.style = style
        return п

    @typhon_visible("Paragraph style as a Style (style.name); assign a style name to change.")
    @property
    def style(self) -> "Style":
        self.milieu.organism.stress(1)
        ид = атр(первый(self._ppr(False) or эл("w:pPr"), "w:pStyle"), "w:val")
        узел = self._д._стиль_по_иду(ид or "Normal")
        if узел is None:
            for с in self._д._узлы_стилей():
                if атр(с, "w:type") == "paragraph" and атр(с, "w:default") == "1":
                    узел = с
        return Style(self.milieu, self._д, узел) if узел is not None else None

    @style.setter
    def style(self, значение):
        self.milieu.organism.stress(1)
        ид = self._д._ид_стиля(значение, "paragraph")
        ppr = self._ppr()
        if ид in (None, "Normal"):
            с = первый(ppr, "w:pStyle")
            if с is not None:
                убрать(с)
            return
        задать(по_порядку(ppr, "w:pStyle", _ПОРЯДОК_PPR), "w:val", ид)

    @typhon_visible(
        "Alignment: WD_ALIGN_PARAGRAPH.LEFT, CENTER, RIGHT, JUSTIFY or None (inherited).")
    @property
    def alignment(self) -> int | None:
        return self.paragraph_format.alignment

    @alignment.setter
    def alignment(self, значение):
        self.paragraph_format.alignment = значение

    @typhon_visible(
        "Spacing, indents, alignment, keep-with-next and page-break-before of this paragraph.")
    @property
    def paragraph_format(self) -> "ParagraphFormat":
        self.milieu.organism.stress(1)
        return ParagraphFormat(self.milieu, lambda создать=True: self._ppr(создать))


@typhon_type
class DocxHyperlink:
    TYPHON_QUALNAME = "docx.text.hyperlink.DocxHyperlink"
    TYPHON_DESCRIPTION = "A Word hyperlink in a paragraph."

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел

    @typhon_visible("The visible text of the hyperlink.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        return "".join(_текст_прогона(р) for р in _прогоны(self._у))

    @typhon_visible("The external address. In-document bookmarks have an empty address.")
    @property
    def address(self) -> str:
        self.milieu.organism.stress(1)
        rid = атр(self._у, "r:id")
        if not rid:
            return ""
        пакет = self._д._живой()
        for r, вид, цель, режим in пакет.отношения(пакет.владелец(self._у)):
            self.milieu.organism.stress(1)
            if r == rid and вид.endswith("/hyperlink") and режим == "External":
                return цель
        return ""

    @typhon_visible("The fragment or in-document bookmark name, without a leading #.")
    @property
    def fragment(self) -> str:
        self.milieu.organism.stress(1)
        return атр(self._у, "w:anchor", "")

    @typhon_visible("The external address with any separate fragment appended.")
    @property
    def url(self) -> str:
        address, fragment = self.address, self.fragment
        return address + "#" + fragment if address and fragment else address


@typhon_type
class ParagraphFormat:
    """Формат абзаца над w:pPr (абзаца или стиля)."""

    TYPHON_QUALNAME = "docx.text.parfmt.ParagraphFormat"
    TYPHON_DESCRIPTION = (
        ("Paragraph formatting: alignment, space_before, space_after, line_spacing, "
        "left_indent, right_indent, first_line_indent, keep_with_next, keep_together, "
        "page_break_before, widow_control."))

    def __init__(self, milieu, ppr=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._ppr = ppr

    def _узел(self, тег):
        ppr = self._ppr(False)
        return первый(ppr, тег) if ppr is not None else None

    def _задать_атр(self, тег, имя, значение):
        ppr = self._ppr()
        if значение is None:
            у = первый(ppr, тег)
            if у is not None:
                задать(у, имя, None)
                if not у.attrs:
                    убрать(у)
            return
        задать(по_порядку(ppr, тег, _ПОРЯДОК_PPR), имя, значение)

    def _лог(self, тег):
        у = self._узел(тег)
        return None if у is None else _да_нет(у)

    def _задать_лог(self, тег, значение):
        ppr = self._ppr()
        у = первый(ppr, тег)
        if значение is None:
            if у is not None:
                убрать(у)
            return
        у = у or по_порядку(ppr, тег, _ПОРЯДОК_PPR)
        задать(у, "w:val", None if значение else "0")

    @typhon_visible("Alignment: WD_ALIGN_PARAGRAPH value or None when inherited.")
    @property
    def alignment(self) -> int | None:
        self.milieu.organism.stress(1)
        з = атр(self._узел("w:jc"), "w:val")
        return _ВЫРАВНИВАНИЕ_W_ОБР.get(з) if з else None

    @alignment.setter
    def alignment(self, значение):
        self.milieu.organism.stress(1)
        if значение is not None and значение not in _ВЫРАВНИВАНИЕ_W:
            _отказ("alignment must be a WD_ALIGN_PARAGRAPH value")
        self._задать_атр("w:jc", "w:val", None if значение is None else
                         _ВЫРАВНИВАНИЕ_W[значение])

    def _длина_атр(self, тег, имя):
        з = атр(self._узел(тег), имя)
        return _емю_из_твипов(з)

    def _задать_длину(self, тег, имя, значение, что):
        self.milieu.organism.stress(1)
        д = _длина(значение, что)
        self._задать_атр(тег, имя, None if д is None else _твипы(д))

    @typhon_visible("Space before the paragraph, a length such as Pt(6), or None.")
    @_length_property
    def space_before(self) -> int | float | None:
        self.milieu.organism.stress(1)
        return self._длина_атр("w:spacing", "w:before")

    @space_before.setter
    def space_before(self, значение):
        self._задать_длину("w:spacing", "w:before", значение, "space_before")

    @typhon_visible("Space after the paragraph, a length such as Pt(6), or None.")
    @_length_property
    def space_after(self) -> int | float | None:
        self.milieu.organism.stress(1)
        return self._длина_атр("w:spacing", "w:after")

    @space_after.setter
    def space_after(self, значение):
        self._задать_длину("w:spacing", "w:after", значение, "space_after")

    @typhon_visible(
        "Line spacing: a number for multiples of a line (1.5), or a length such as Pt(18) "
        "for an exact height; None when inherited.")
    @_length_property
    def line_spacing(self) -> int | float | None:
        self.milieu.organism.stress(1)
        у = self._узел("w:spacing")
        з = атр(у, "w:line")
        if з is None:
            return None
        if атр(у, "w:lineRule", "auto") == "auto":
            return int(з) / 240.0
        return _емю_из_твипов(з)

    @line_spacing.setter
    def line_spacing(self, значение):
        self.milieu.organism.stress(1)
        if значение is None:
            self._задать_атр("w:spacing", "w:line", None)
            self._задать_атр("w:spacing", "w:lineRule", None)
        elif isinstance(значение, float) or (isinstance(значение, int) and значение < 20):
            self._задать_атр("w:spacing", "w:line", str(int(round(значение * 240))))
            self._задать_атр("w:spacing", "w:lineRule", "auto")
        else:
            self._задать_атр("w:spacing", "w:line", _твипы(_длина(значение, "line_spacing")))
            self._задать_атр("w:spacing", "w:lineRule", "exact")

    @typhon_visible("Left indent, a length or None.")
    @_length_property
    def left_indent(self) -> int | None:
        self.milieu.organism.stress(1)
        у = self._узел("w:ind")
        return _емю_из_твипов(атр(у, "w:left", атр(у, "w:start")))

    @left_indent.setter
    def left_indent(self, значение):
        self._задать_длину("w:ind", "w:left", значение, "left_indent")

    @typhon_visible("Right indent, a length or None.")
    @_length_property
    def right_indent(self) -> int | None:
        self.milieu.organism.stress(1)
        у = self._узел("w:ind")
        return _емю_из_твипов(атр(у, "w:right", атр(у, "w:end")))

    @right_indent.setter
    def right_indent(self, значение):
        self._задать_длину("w:ind", "w:right", значение, "right_indent")

    @typhon_visible("First-line indent, a length (negative for a hanging indent) or None.")
    @_length_property
    def first_line_indent(self) -> int | None:
        self.milieu.organism.stress(1)
        у = self._узел("w:ind")
        if атр(у, "w:hanging") is not None:
            return -_емю_из_твипов(атр(у, "w:hanging"))
        return _емю_из_твипов(атр(у, "w:firstLine"))

    @first_line_indent.setter
    def first_line_indent(self, значение):
        self.milieu.organism.stress(1)
        д = _длина(значение, "first_line_indent")
        self._задать_атр("w:ind", "w:hanging", None)
        self._задать_атр("w:ind", "w:firstLine", None)
        if д is not None and д < 0:
            self._задать_атр("w:ind", "w:hanging", _твипы(-д))
        elif д is not None:
            self._задать_атр("w:ind", "w:firstLine", _твипы(д))

    @typhon_visible("Keep with the next paragraph on one page: True, False or None.")
    @property
    def keep_with_next(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:keepNext")

    @keep_with_next.setter
    def keep_with_next(self, значение):
        self.milieu.organism.stress(1)
        self._задать_лог("w:keepNext", значение)

    @typhon_visible("Keep the lines of this paragraph on one page: True, False or None.")
    @property
    def keep_together(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:keepLines")

    @keep_together.setter
    def keep_together(self, значение):
        self.milieu.organism.stress(1)
        self._задать_лог("w:keepLines", значение)

    @typhon_visible("Start this paragraph on a new page: True, False or None.")
    @property
    def page_break_before(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:pageBreakBefore")

    @page_break_before.setter
    def page_break_before(self, значение):
        self.milieu.organism.stress(1)
        self._задать_лог("w:pageBreakBefore", значение)

    @typhon_visible("Widow and orphan control: True, False or None.")
    @property
    def widow_control(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:widowControl")

    @widow_control.setter
    def widow_control(self, значение):
        self.milieu.organism.stress(1)
        self._задать_лог("w:widowControl", значение)


@typhon_type
class Run:
    """Прогон текста: обёртка над w:r."""

    TYPHON_QUALNAME = "docx.text.run.Run"
    TYPHON_DESCRIPTION = (
        ("A run of text with one formatting: text, bold, italic, underline, font (name, "
        "size, color.rgb, highlight_color…), add_break(), add_picture()."))

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел

    def _rpr(self, создать=True):
        rpr = первый(self._у, "w:rPr")
        if rpr is None and создать:
            rpr = добавить(self._у, эл("w:rPr"), 0)
        return rpr

    @typhon_visible("The run text; tabs and line breaks show as \\t and \\n. Assignable.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        return _текст_прогона(self._у)

    @text.setter
    def text(self, значение):
        self.milieu.organism.stress(1)
        текст = "" if значение is None else str(значение)
        _оплатить_текст(self.milieu.organism, текст)
        _положить_текст(self._у, текст)

    @typhon_visible("Bold: True, False or None (inherited).")
    @property
    def bold(self) -> bool | None:
        return self.font.bold

    @bold.setter
    def bold(self, значение):
        self.font.bold = значение

    @typhon_visible("Italic: True, False or None (inherited).")
    @property
    def italic(self) -> bool | None:
        return self.font.italic

    @italic.setter
    def italic(self, значение):
        self.font.italic = значение

    @typhon_visible("Underline: True, False, None or a WD_UNDERLINE value.")
    @property
    def underline(self) -> bool | int | None:
        return self.font.underline

    @underline.setter
    def underline(self, значение):
        self.font.underline = значение

    @typhon_visible("Character formatting of the run (name, size, color, bold…).")
    @property
    def font(self) -> "RunFont":
        self.milieu.organism.stress(1)
        return RunFont(self.milieu, self._rpr, self._д)

    @typhon_visible("Character style of the run as a Style; assign a style name to change.")
    @property
    def style(self) -> "Style":
        self.milieu.organism.stress(1)
        ид = атр(первый(self._rpr(False) or эл("w:rPr"), "w:rStyle"), "w:val")
        узел = self._д._стиль_по_иду(ид or "DefaultParagraphFont")
        return Style(self.milieu, self._д, узел) if узел is not None else None

    @style.setter
    def style(self, значение):
        self.milieu.organism.stress(1)
        ид = self._д._ид_стиля(значение, "character")
        rpr = self._rpr()
        if ид is None:
            с = первый(rpr, "w:rStyle")
            if с is not None:
                убрать(с)
            return
        задать(по_порядку(rpr, "w:rStyle", _ПОРЯДОК_RPR), "w:val", ид)

    @typhon_visible(
        "Add a break after the text: add_break(WD_BREAK.LINE) — the default — PAGE or COLUMN.")
    def add_break(self, break_type: int = 6) -> None:
        self.milieu.organism.stress(1)
        вид = {6: None, 7: "page", 8: "column"}.get(break_type, "?")
        if вид == "?":
            _отказ("break_type must be WD_BREAK.LINE, PAGE or COLUMN")
        добавить(self._у, эл("w:br", {"w:type": вид} if вид else None))

    @typhon_visible("Add a tab character after the text.")
    def add_tab(self) -> None:
        self.milieu.organism.stress(1)
        добавить(self._у, эл("w:tab"))

    @typhon_visible("Add text at the end of the run: add_text('more').")
    def add_text(self, text: str) -> None:
        self.milieu.organism.stress(1)
        self.text = self.text + str(text)

    @typhon_visible(
        "Put a picture into this run: add_picture(image_path, width=None, height=None). "
        "Returns the InlineShape.")
    def add_picture(self, image_path_or_stream: object, width: object = None,
                    height: object = None, svg: str = "raster") -> "InlineShape":
        self.milieu.organism.stress(1)
        picture = _подготовить_рисунок(self.milieu, self._д._живой(), image_path_or_stream, width, height, svg)
        return self._вставить_рисунок(picture)

    def _вставить_рисунок(self, picture):
        вид, данные, vector, ширина, высота = picture
        пакет = self._д._живой()
        владелец = пакет.владелец(self._у)
        blip = _связи_рисунка(пакет, владелец, вид, данные, vector)
        номер = _следующий_номер_рисунка(self._д)
        добавить(self._у, _xml_картинки(пакет, blip, ширина, высота, номер))
        return InlineShape(self.milieu, self._д, self._у.find_all_ns(_XML_NS_MAP["wp"], "inline")[-1])


@typhon_type
class RunFont:
    """Шрифт: обёртка над w:rPr прогона или стиля."""

    TYPHON_DESCRIPTION = (
        ("Character formatting: name, size, bold, italic, underline, strike, double_strike,"
        " all_caps, small_caps, superscript, subscript, hidden, color.rgb, "
        "highlight_color."))

    def __init__(self, milieu, rpr=None, документ=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._rpr = rpr
        self._д = документ

    def _узел(self, тег):
        rpr = self._rpr(False)
        return первый(rpr, тег) if rpr is not None else None

    def _лог(self, тег):
        у = self._узел(тег)
        return None if у is None else _да_нет(у)

    def _задать_лог(self, тег, значение):
        self.milieu.organism.stress(1)
        rpr = self._rpr()
        у = первый(rpr, тег)
        if значение is None:
            if у is not None:
                убрать(у)
            return
        у = у or по_порядку(rpr, тег, _ПОРЯДОК_RPR)
        задать(у, "w:val", None if значение else "0")

    @typhon_visible("Bold: True, False or None.")
    @property
    def bold(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:b")

    @bold.setter
    def bold(self, значение):
        self._задать_лог("w:b", значение)

    @typhon_visible("Italic: True, False or None.")
    @property
    def italic(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:i")

    @italic.setter
    def italic(self, значение):
        self._задать_лог("w:i", значение)

    @typhon_visible("Strikethrough: True, False or None.")
    @property
    def strike(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:strike")

    @strike.setter
    def strike(self, значение):
        self._задать_лог("w:strike", значение)

    @typhon_visible("Double strikethrough: True, False or None.")
    @property
    def double_strike(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:dstrike")

    @double_strike.setter
    def double_strike(self, значение):
        self._задать_лог("w:dstrike", значение)

    @typhon_visible("All capitals: True, False or None.")
    @property
    def all_caps(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:caps")

    @all_caps.setter
    def all_caps(self, значение):
        self._задать_лог("w:caps", значение)

    @typhon_visible("Small capitals: True, False or None.")
    @property
    def small_caps(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:smallCaps")

    @small_caps.setter
    def small_caps(self, значение):
        self._задать_лог("w:smallCaps", значение)

    @typhon_visible("Hidden text: True, False or None.")
    @property
    def hidden(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("w:vanish")

    @hidden.setter
    def hidden(self, значение):
        self._задать_лог("w:vanish", значение)

    @typhon_visible("Underline: True, False, None or a WD_UNDERLINE value.")
    @property
    def underline(self) -> bool | int | None:
        self.milieu.organism.stress(1)
        у = self._узел("w:u")
        if у is None:
            return None
        з = атр(у, "w:val", "single")
        if з == "none":
            return False
        return True if з == "single" else _ПОДЧЁРК_ОБР.get(з, True)

    @underline.setter
    def underline(self, значение):
        self.milieu.organism.stress(1)
        rpr = self._rpr()
        у = первый(rpr, "w:u")
        if значение is None:
            if у is not None:
                убрать(у)
            return
        if значение is True or значение == 1:
            вид = "single"
        elif значение is False or значение == 0:
            вид = "none"
        else:
            вид = _ПОДЧЁРК.get(значение)
            if вид is None:
                _отказ("underline must be True, False or a WD_UNDERLINE value")
        задать(у or по_порядку(rpr, "w:u", _ПОРЯДОК_RPR), "w:val", вид)

    def _верт(self):
        return атр(self._узел("w:vertAlign"), "w:val")

    def _задать_верт(self, вид, значение):
        self.milieu.organism.stress(1)
        rpr = self._rpr()
        у = первый(rpr, "w:vertAlign")
        if значение:
            задать(у or по_порядку(rpr, "w:vertAlign", _ПОРЯДОК_RPR), "w:val", вид)
        elif у is not None and атр(у, "w:val") == вид:
            убрать(у)

    @typhon_visible("Superscript: True, False or None.")
    @property
    def superscript(self) -> bool | None:
        self.milieu.organism.stress(1)
        в = self._верт()
        return None if в is None else в == "superscript"

    @superscript.setter
    def superscript(self, значение):
        self._задать_верт("superscript", значение)

    @typhon_visible("Subscript: True, False or None.")
    @property
    def subscript(self) -> bool | None:
        self.milieu.organism.stress(1)
        в = self._верт()
        return None if в is None else в == "subscript"

    @subscript.setter
    def subscript(self, значение):
        self._задать_верт("subscript", значение)

    @typhon_visible("Typeface name such as 'Arial', or None when inherited.")
    @property
    def name(self) -> str | None:
        self.milieu.organism.stress(1)
        у = self._узел("w:rFonts")
        return атр(у, "w:ascii", атр(у, "w:hAnsi"))

    @name.setter
    def name(self, значение):
        self.milieu.organism.stress(1)
        rpr = self._rpr()
        у = первый(rpr, "w:rFonts")
        if значение is None:
            if у is not None:
                убрать(у)
            return
        if not isinstance(значение, str):
            _не_тот_тип("font name must be str")
        у = у or по_порядку(rpr, "w:rFonts", _ПОРЯДОК_RPR)
        for имя in ("w:asciiTheme", "w:hAnsiTheme"):
            задать(у, имя, None)
        задать(у, "w:ascii", значение)
        задать(у, "w:hAnsi", значение)

    @typhon_visible(("Font size as a length (whole EMU, Pt(12) == 152400; points are size /"
                    " 12700), or None when inherited."))
    @_length_property
    def size(self) -> int | None:
        self.milieu.organism.stress(1)
        з = атр(self._узел("w:sz"), "w:val")
        return None if з is None else int(round(float(з) * EMU_PT / 2))

    @size.setter
    def size(self, значение):
        self.milieu.organism.stress(1)
        rpr = self._rpr()
        у = первый(rpr, "w:sz")
        д = _длина(значение, "size")
        if д is None:
            if у is not None:
                убрать(у)
            return
        половины = int(round(д * 2 / EMU_PT))
        задать(у or по_порядку(rpr, "w:sz", _ПОРЯДОК_RPR), "w:val", str(половины))

    @typhon_visible("Text color: color.rgb is RGBColor or None; assign RGBColor(r, g, b).")
    @property
    def color(self) -> "ColorFormat":
        self.milieu.organism.stress(1)
        return ColorFormat(self.milieu, self._rpr, self._д)

    @typhon_visible("Highlight: a WD_COLOR_INDEX value or None.")
    @property
    def highlight_color(self) -> int | None:
        self.milieu.organism.stress(1)
        з = атр(self._узел("w:highlight"), "w:val")
        return None if з is None else _ПОДСВЕТКА_ОБР.get(з, 0)

    @highlight_color.setter
    def highlight_color(self, значение):
        self.milieu.organism.stress(1)
        rpr = self._rpr()
        у = первый(rpr, "w:highlight")
        if значение is None:
            if у is not None:
                убрать(у)
            return
        вид = _ПОДСВЕТКА.get(значение)
        if вид is None:
            _отказ("highlight_color must be a WD_COLOR_INDEX value")
        задать(у or по_порядку(rpr, "w:highlight", _ПОРЯДОК_RPR), "w:val", вид)


@typhon_type
class ColorFormat:
    """Цвет текста: w:color."""

    TYPHON_QUALNAME = "docx.dml.color.ColorFormat"
    TYPHON_DESCRIPTION = "Text color: rgb and theme_color."

    def __init__(self, milieu, rpr=None, документ=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._rpr = rpr
        self._д = документ

    @typhon_visible("RGBColor value or None; str(color) gives RRGGBB. Assign RGBColor(r, g, b).")
    @property
    def rgb(self) -> "RGBColor | None":
        self.milieu.organism.stress(1)
        rpr = self._rpr(False)
        з = атр(первый(rpr, "w:color") if rpr is not None else None, "w:val")
        return None if з in (None, "auto") else RGBColor(self.milieu, з.upper())

    @rgb.setter
    def rgb(self, значение):
        self.milieu.organism.stress(1)
        цвет = None if значение is None else _цвет_hex(значение)
        rpr = self._rpr(цвет is not None)
        у = первый(rpr, "w:color") if rpr is not None else None
        if цвет is None:
            if у is not None:
                убрать(у)
            return
        self._write_color(цвет, None)

    def _write_color(self, rgb, slot):
        у = по_порядку(self._rpr(), "w:color", _ПОРЯДОК_RPR)
        for key in ("w:themeShade", "w:themeTint"):
            задать(у, key, None)
        задать(у, "w:themeColor", slot)
        задать(у, "w:val", rgb)

    @property
    @typhon_visible("Word theme slot from MSO_THEME_COLOR_INDEX, or None for a direct/inherited color.")
    def theme_color(self) -> int | None:
        self.milieu.organism.stress(1)
        rpr = self._rpr(False)
        у = первый(rpr, "w:color") if rpr is not None else None
        return _theme_index(атр(у, "w:themeColor"), 1)

    @theme_color.setter
    def theme_color(self, значение):
        if значение is None:
            self.rgb = None
            return
        slot = _theme_token(значение, 1)
        пакет = self._д._живой()
        часть = self._д._часть_вида("theme")
        root = пакет.корень(часть) if часть and пакет.есть(часть) else None
        scheme = _либа(_read.parse_clr_scheme, root, budget=пакет.мост)
        self._write_color(scheme[_read.THEME_SLOTS[slot]], slot)

    @typhon_visible("Kind of color: 'RGB', 'THEME' or None.")
    @property
    def type(self) -> str | None:
        self.milieu.organism.stress(1)
        rpr = self._rpr(False)
        у = первый(rpr, "w:color") if rpr is not None else None
        if у is None:
            return None
        return "THEME" if атр(у, "w:themeColor") else "RGB"


@typhon_type
class Style:
    """Стиль документа: обёртка над w:style."""

    TYPHON_DESCRIPTION = (
        "A style of the document: name, type, font, paragraph_format, base_style.")

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел

    def _часть(self, тег, порядок_после):
        у = первый(self._у, тег)
        if у is None:
            у = по_порядку(self._у, тег, ["w:name", "w:aliases", "w:basedOn", "w:next",
                                          "w:link", "w:autoRedefine", "w:hidden",
                                          "w:uiPriority", "w:semiHidden",
                                          "w:unhideWhenUsed", "w:qFormat", "w:locked",
                                          "w:personal", "w:rsid", "w:pPr", "w:rPr",
                                          "w:tblPr", "w:trPr", "w:tcPr", "w:tblStylePr"])
        return у

    @typhon_visible("Style name as Word shows it, such as 'Heading 1'. Assignable.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        имя = атр(первый(self._у, "w:name"), "w:val") or атр(self._у, "w:styleId", "")
        return _ИМЕНА_UI.get(имя, имя)

    @name.setter
    def name(self, значение):
        self.milieu.organism.stress(1)
        задать(self._часть("w:name", None), "w:val", _ИМЕНА_ФАЙЛА.get(значение, значение))

    @typhon_visible("Style id in the file, such as 'Heading1'.")
    @property
    def style_id(self) -> str:
        self.milieu.organism.stress(1)
        return атр(self._у, "w:styleId", "")

    @typhon_visible("Kind of style: a WD_STYLE_TYPE value (PARAGRAPH 1, CHARACTER 2, TABLE 3).")
    @property
    def type(self) -> int:
        self.milieu.organism.stress(1)
        return {"paragraph": 1, "character": 2, "table": 3, "numbering": 4}.get(
            атр(self._у, "w:type", "paragraph"), 1)

    @typhon_visible("The style this one is based on, as a Style, or None.")
    @property
    def base_style(self) -> "Style":
        self.milieu.organism.stress(1)
        ид = атр(первый(self._у, "w:basedOn"), "w:val")
        узел = self._д._стиль_по_иду(ид) if ид else None
        return Style(self.milieu, self._д, узел) if узел is not None else None

    @typhon_visible("Character formatting of the style: style.font.name, style.font.size…")
    @property
    def font(self) -> "RunFont":
        self.milieu.organism.stress(1)

        def rpr(создать=True):
            у = первый(self._у, "w:rPr")
            return у if у is not None or not создать else self._часть("w:rPr", None)
        return RunFont(self.milieu, rpr, self._д)

    @typhon_visible("Paragraph formatting of the style.")
    @property
    def paragraph_format(self) -> "ParagraphFormat":
        self.milieu.organism.stress(1)

        def ppr(создать=True):
            у = первый(self._у, "w:pPr")
            return у if у is not None or not создать else self._часть("w:pPr", None)
        return ParagraphFormat(self.milieu, ppr)


# ── таблица ──

def _ячейки_строки(строка):
    """Ячейки строки с учётом gridSpan (повтор ячейки на каждую колонку, как python-docx)."""
    out = []
    for тс in дети(строка, "w:tc"):
        тспр = первый(тс, "w:tcPr")
        пролёт = int(атр(первый(тспр, "w:gridSpan") if тспр is not None else None,
                         "w:val", "1") or 1)
        out.extend([тс] * max(пролёт, 1))
    return out


def _сетка(таблица):
    """Матрица w:tc: продолжения вертикального слияния указывают на ячейку-якорь сверху."""
    сетка = []
    for строка in дети(таблица, "w:tr"):
        ряд = _ячейки_строки(строка)
        for j, тс in enumerate(ряд):
            тспр = первый(тс, "w:tcPr")
            вм = первый(тспр, "w:vMerge") if тспр is not None else None
            if вм is not None and атр(вм, "w:val", "continue") == "continue" and сетка:
                выше = сетка[-1]
                if j < len(выше):
                    ряд[j] = выше[j]
        сетка.append(ряд)
    return сетка


@typhon_type
class Table:
    """Таблица: обёртка над w:tbl."""

    TYPHON_QUALNAME = "docx.table.Table"
    TYPHON_DESCRIPTION = (
        ("A table: cell(row, col), rows, columns, add_row(), add_column(width), style, "
        "alignment. Rows and columns are lists."))

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел

    def _тблпр(self):
        у = первый(self._у, "w:tblPr")
        if у is None:
            у = добавить(self._у, эл("w:tblPr"), 0)
        return у

    @typhon_visible("The cell at (row_idx, col_idx), counting from 0. Merged cells are "
                    "the same cell.")
    def cell(self, row_idx: int, col_idx: int) -> "TableCell":
        self.milieu.organism.stress(1)
        сетка = _сетка(self._у)
        try:
            return TableCell(self.milieu, self._д, сетка[row_idx][col_idx])
        except (IndexError, TypeError):
            raise FacadeRefusal("value", "list index out of range")

    @typhon_visible("Rows as a list of Row; row.cells lists its cells.")
    @property
    def rows(self) -> list:
        self.milieu.organism.stress(1)
        return [Row(self.milieu, self._д, у, self) for у in дети(self._у, "w:tr")]

    @typhon_visible("Columns as a list of Column; column.cells lists its cells.")
    @property
    def columns(self) -> list:
        self.milieu.organism.stress(1)
        сетка = первый(self._у, "w:tblGrid")
        n = len(дети(сетка, "w:gridCol")) if сетка is not None else 0
        return [Column(self.milieu, self._д, self, i) for i in range(n)]

    @typhon_visible("Add a row at the bottom with as many cells as the grid. Returns the Row.")
    def add_row(self) -> "Row":
        self.milieu.organism.stress(1)
        сетка = первый(self._у, "w:tblGrid")
        ширины = [int(атр(к, "w:w", "0") or 0) for к in дети(сетка, "w:gridCol")]
        строка = эл("w:tr")
        for ш in ширины:
            добавить(строка, эл("w:tc", None,
                                эл("w:tcPr", None, эл("w:tcW", {"w:type": "dxa",
                                                                  "w:w": str(ш)})),
                                эл("w:p")))
        добавить(self._у, строка)
        return Row(self.milieu, self._д, строка, self)

    @typhon_visible("Add a column at the right: add_column(width), width a length such as "
                    "Inches(1). Returns the Column.")
    def add_column(self, width: object) -> "Column":
        self.milieu.organism.stress(1)
        ш = _твипы(_длина(width, "width") or 0)
        сетка = первый(self._у, "w:tblGrid")
        добавить(сетка, эл("w:gridCol", {"w:w": ш}))
        for строка in дети(self._у, "w:tr"):
            добавить(строка, эл("w:tc", None,
                                эл("w:tcPr", None, эл("w:tcW", {"w:type": "dxa", "w:w": ш})),
                                эл("w:p")))
        return Column(self.milieu, self._д, self, len(дети(сетка, "w:gridCol")) - 1)

    @typhon_visible("Table style as a Style, or None; assign a name such as 'Table Grid' or "
                    "'Light Grid Accent 1'.")
    @property
    def style(self) -> "Style":
        self.milieu.organism.stress(1)
        ид = атр(первый(self._тблпр(), "w:tblStyle"), "w:val")
        узел = self._д._стиль_по_иду(ид) if ид else None
        return Style(self.milieu, self._д, узел) if узел is not None else None

    @style.setter
    def style(self, значение):
        self.milieu.organism.stress(1)
        тп = self._тблпр()
        if значение is None:
            с = первый(тп, "w:tblStyle")
            if с is not None:
                убрать(с)
            return
        ид = self._д._ид_стиля(значение, "table")
        задать(по_порядку(тп, "w:tblStyle", _ПОРЯДОК_TBLPR), "w:val", ид)

    @typhon_visible("Placement on the page: WD_TABLE_ALIGNMENT.LEFT, CENTER, RIGHT or None.")
    @property
    def alignment(self) -> int | None:
        self.milieu.organism.stress(1)
        з = атр(первый(self._тблпр(), "w:jc"), "w:val")
        return {"left": 0, "start": 0, "center": 1, "right": 2, "end": 2}.get(з)

    @alignment.setter
    def alignment(self, значение):
        self.milieu.organism.stress(1)
        тп = self._тблпр()
        у = первый(тп, "w:jc")
        if значение is None:
            if у is not None:
                убрать(у)
            return
        вид = {0: "left", 1: "center", 2: "right"}.get(значение)
        if вид is None:
            _отказ("alignment must be a WD_TABLE_ALIGNMENT value")
        задать(у or по_порядку(тп, "w:jc", _ПОРЯДОК_TBLPR), "w:val", вид)

    @typhon_visible("Whether Word may resize columns to fit the text. Assignable.")
    @property
    def autofit(self) -> bool:
        self.milieu.organism.stress(1)
        return атр(первый(self._тблпр(), "w:tblLayout"), "w:type") != "fixed"

    @autofit.setter
    def autofit(self, значение):
        self.milieu.organism.stress(1)
        тп = self._тблпр()
        задать(по_порядку(тп, "w:tblLayout", _ПОРЯДОК_TBLPR), "w:type",
               "autofit" if значение else "fixed")


@typhon_type
class Row:
    """Строка таблицы: w:tr."""

    TYPHON_DESCRIPTION = "A table row: cells (a list) and height."

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None, таблица=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел
        self._т = таблица

    @typhon_visible("Cells of this row as a list of TableCell (merged cells repeat).")
    @property
    def cells(self) -> list:
        self.milieu.organism.stress(1)
        сетка = _сетка(self._т._у)
        i = дети(self._т._у, "w:tr").index(self._у)
        return [TableCell(self.milieu, self._д, тс) for тс in сетка[i]]

    @typhon_visible("Row height as a length, or None (fits the text). Assignable.")
    @_length_property
    def height(self) -> int | None:
        self.milieu.organism.stress(1)
        тр = первый(self._у, "w:trPr")
        return _емю_из_твипов(атр(первый(тр, "w:trHeight") if тр is not None else None,
                                  "w:val"))

    @height.setter
    def height(self, значение):
        self.milieu.organism.stress(1)
        тр = первый(self._у, "w:trPr") or добавить(self._у, эл("w:trPr"), 0)
        у = первый(тр, "w:trHeight")
        д = _длина(значение, "height")
        if д is None:
            if у is not None:
                убрать(у)
            return
        у = у or добавить(тр, эл("w:trHeight"))
        задать(у, "w:val", _твипы(д))


@typhon_type
class Column:
    """Колонка таблицы: позиция в сетке."""

    TYPHON_DESCRIPTION = "A table column: cells (a list) and width."

    def __init__(self, milieu, документ=None, таблица=None, индекс=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._т = таблица
        self._i = индекс

    @typhon_visible("Cells of this column as a list of TableCell.")
    @property
    def cells(self) -> list:
        self.milieu.organism.stress(1)
        return [TableCell(self.milieu, self._д, ряд[self._i]) for ряд in _сетка(self._т._у)
                if self._i < len(ряд)]

    @typhon_visible("Column width as a length, or None. Assignable.")
    @_length_property
    def width(self) -> int | None:
        self.milieu.organism.stress(1)
        кол = дети(первый(self._т._у, "w:tblGrid"), "w:gridCol")[self._i]
        return _емю_из_твипов(атр(кол, "w:w"))

    @width.setter
    def width(self, значение):
        self.milieu.organism.stress(1)
        ш = _твипы(_длина(значение, "width") or 0)
        задать(дети(первый(self._т._у, "w:tblGrid"), "w:gridCol")[self._i], "w:w", ш)
        for ряд in _сетка(self._т._у):
            if self._i < len(ряд):
                тспр = первый(ряд[self._i], "w:tcPr") or добавить(ряд[self._i],
                                                                  эл("w:tcPr"), 0)
                у = по_порядку(тспр, "w:tcW", _ПОРЯДОК_TCPR)
                задать(у, "w:type", "dxa")
                задать(у, "w:w", ш)


@typhon_type
class TableCell:
    """Ячейка таблицы: w:tc."""

    TYPHON_DESCRIPTION = (
        ("A table cell: text, paragraphs, tables, add_paragraph(), add_table(), "
        "merge(other), width, vertical_alignment."))

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел

    def _тспр(self):
        у = первый(self._у, "w:tcPr")
        if у is None:
            у = добавить(self._у, эл("w:tcPr"), 0)
        return у

    @typhon_visible("Cell text, paragraphs joined by newlines. Assigning replaces the "
                    "content with one paragraph.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        return "\n".join("".join(_текст_прогона(р) for р in _прогоны(п))
                         for п in дети(self._у, "w:p"))

    @text.setter
    def text(self, значение):
        self.milieu.organism.stress(1)
        абзацы = дети(self._у, "w:p")
        for лишний in абзацы[1:] + дети(self._у, "w:tbl"):
            убрать(лишний)
        п = Paragraph(self.milieu, self._д, абзацы[0] if абзацы else
                      добавить(self._у, эл("w:p")))
        п.text = значение

    @typhon_visible("Paragraphs of the cell, as a list.")
    @property
    def paragraphs(self) -> list:
        self.milieu.organism.stress(1)
        return [Paragraph(self.milieu, self._д, у) for у in дети(self._у, "w:p")]

    @typhon_visible("Tables nested in the cell, as a list.")
    @property
    def tables(self) -> list:
        self.milieu.organism.stress(1)
        return [Table(self.milieu, self._д, у) for у in дети(self._у, "w:tbl")]

    @typhon_visible("Add a paragraph in the cell: add_paragraph(text='', style=None).")
    def add_paragraph(self, text: str = "", style: object = None) -> "Paragraph":
        self.milieu.organism.stress(1)
        п = Paragraph(self.milieu, self._д, добавить(self._у, эл("w:p")))
        if text:
            п.add_run(text)
        if style is not None:
            п.style = style
        return п

    @typhon_visible("Nest a table in the cell: add_table(rows, cols). Returns the Table.")
    def add_table(self, rows: int, cols: int) -> "Table":
        self.milieu.organism.stress(1)
        self.milieu.organism.stress_magnitude(rows, БИТ_ДЛИНЫ)
        self.milieu.organism.stress(rows)
        ширина = self.width or 1828800
        т = добавить(self._у, _новая_таблица(rows, cols, ширина))
        добавить(self._у, эл("w:p"))
        return Table(self.milieu, self._д, т)

    @typhon_visible(
        "Merge this cell with another one; together they span the rectangle between them. "
        "Returns the merged cell; its text is the texts of both.")
    def merge(self, other_cell: "TableCell") -> "TableCell":
        self.milieu.organism.stress(1)
        if not isinstance(other_cell, TableCell):
            _не_тот_тип("merge() takes another cell of the same table")
        таблица = self._у.parent.parent
        сетка = _сетка(таблица)
        места = [(i, j) for i, ряд in enumerate(сетка) for j, тс in enumerate(ряд)
                 if тс is self._у or тс is other_cell._у]
        if len({id(т) for т in (self._у, other_cell._у)}) == 1:
            return self
        if not места or other_cell._у.parent is None or other_cell._у.parent.parent \
                is not таблица:
            _отказ("cells to merge must belong to the same table")
        r0 = min(i for i, _ in места)
        r1 = max(i for i, _ in места)
        c0 = min(j for _, j in места)
        c1 = max(j for _, j in места)
        строки = дети(таблица, "w:tr")
        якорь = сетка[r0][c0]
        тексты = []
        for i in range(r0, r1 + 1):
            ряд = _ячейки_строки(строки[i])
            первая = ряд[c0]
            # убрать ячейки правее первой в прямоугольнике
            лишние = []
            for j in range(c0 + 1, c1 + 1):
                if ряд[j] is not первая and ряд[j] not in лишние:
                    лишние.append(ряд[j])
            for тс in [первая] + лишние:
                for п in дети(тс, "w:p"):
                    т = "".join(_текст_прогона(р) for р in _прогоны(п))
                    if т and тс is not якорь:
                        тексты.append(п)
            for тс in лишние:
                убрать(тс)
            тспр = первый(первая, "w:tcPr") or добавить(первая, эл("w:tcPr"), 0)
            if c1 > c0:
                задать(по_порядку(тспр, "w:gridSpan", _ПОРЯДОК_TCPR), "w:val",
                       str(c1 - c0 + 1))
            if r1 > r0:
                вм = по_порядку(тспр, "w:vMerge", _ПОРЯДОК_TCPR)
                задать(вм, "w:val", "restart" if i == r0 else None)
            if i > r0:
                for п in дети(первая, "w:p"):
                    убрать(п)
                добавить(первая, эл("w:p"))
        for п in тексты:
            убрать(п)
            добавить(якорь, п)
        # пустые абзацы якоря перед перенесённым текстом не нужны
        абз = дети(якорь, "w:p")
        if len(абз) > 1 and not _прогоны(абз[0]):
            убрать(абз[0])
        return TableCell(self.milieu, self._д, якорь)

    @typhon_visible("Cell width as a length, or None. Assignable.")
    @_length_property
    def width(self) -> int | None:
        self.milieu.organism.stress(1)
        у = первый(self._тспр(), "w:tcW")
        if у is None or атр(у, "w:type", "dxa") != "dxa":
            return None
        return _емю_из_твипов(атр(у, "w:w"))

    @width.setter
    def width(self, значение):
        self.milieu.organism.stress(1)
        у = по_порядку(self._тспр(), "w:tcW", _ПОРЯДОК_TCPR)
        задать(у, "w:type", "dxa")
        задать(у, "w:w", _твипы(_длина(значение, "width") or 0))

    @typhon_visible("Vertical alignment: WD_ALIGN_VERTICAL.TOP, CENTER, BOTTOM or None.")
    @property
    def vertical_alignment(self) -> int | None:
        self.milieu.organism.stress(1)
        з = атр(первый(self._тспр(), "w:vAlign"), "w:val")
        return {"top": 0, "center": 1, "bottom": 3, "both": 101}.get(з)

    @vertical_alignment.setter
    def vertical_alignment(self, значение):
        self.milieu.organism.stress(1)
        тспр = self._тспр()
        у = первый(тспр, "w:vAlign")
        if значение is None:
            if у is not None:
                убрать(у)
            return
        вид = {0: "top", 1: "center", 3: "bottom", 101: "both"}.get(значение)
        if вид is None:
            _отказ("vertical_alignment must be a WD_ALIGN_VERTICAL value")
        задать(у or по_порядку(тспр, "w:vAlign", _ПОРЯДОК_TCPR), "w:val", вид)


# ── разделы, колонтитулы ──

@typhon_type
class Section:
    """Раздел документа: w:sectPr."""

    TYPHON_QUALNAME = "docx.section.Section"
    TYPHON_DESCRIPTION = (
        ("A document section: page_width, page_height, orientation, margins, "
        "header_distance, footer_distance, start_type, header, footer, "
        "different_first_page_header_footer, first_page_header, first_page_footer."))

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._узел = узел

    @property
    def _у(self):
        if self._узел is None:
            return первый(self._д._тело(), "w:sectPr")
        return self._узел

    def _свойства_для_записи(self):
        у = self._у
        if у is None:
            у = добавить(self._д._тело(), эл("w:sectPr"))
            self._узел = у
        return у

    def _атр(self, тег, имя):
        return _емю_из_твипов(атр(первый(self._у, тег), имя))

    def _задать(self, тег, имя, значение, что):
        self.milieu.organism.stress(1)
        д = _длина(значение, что)
        у = по_порядку(self._свойства_для_записи(), тег, _ПОРЯДОК_SECTPR)
        задать(у, имя, None if д is None else _твипы(д))

    def _длина_свойство(тег, имя, описание):          # noqa: N805 — фабрика свойств
        def получить(self):
            self.milieu.organism.stress(1)
            return self._атр(тег, имя)

        def поставить(self, значение):
            self._задать(тег, имя, значение, имя.split(":")[1])
        получить.__annotations__ = {"return": int | None}
        return typhon_visible(описание)(_length_property(получить, поставить))

    page_width = _длина_свойство("w:pgSz", "w:w", "Page width as a length. Assignable.")
    page_height = _длина_свойство("w:pgSz", "w:h", "Page height as a length. Assignable.")
    left_margin = _длина_свойство("w:pgMar", "w:left", "Left margin as a length. Assignable.")
    right_margin = _длина_свойство("w:pgMar", "w:right",
                                   "Right margin as a length. Assignable.")
    top_margin = _длина_свойство("w:pgMar", "w:top", "Top margin as a length. Assignable.")
    bottom_margin = _длина_свойство("w:pgMar", "w:bottom",
                                    "Bottom margin as a length. Assignable.")
    header_distance = _длина_свойство("w:pgMar", "w:header",
                                      "Distance from the page top to the header. Assignable.")
    footer_distance = _длина_свойство("w:pgMar", "w:footer",
                                      "Distance from the page bottom to the footer. "
                                      "Assignable.")
    gutter = _длина_свойство("w:pgMar", "w:gutter", "Gutter width as a length. Assignable.")
    del _длина_свойство

    @typhon_visible("Orientation: WD_ORIENT.PORTRAIT or LANDSCAPE. Assigning does not swap "
                    "width and height — set those too, as in python-docx.")
    @property
    def orientation(self) -> int:
        self.milieu.organism.stress(1)
        return 1 if атр(первый(self._у, "w:pgSz"), "w:orient") == "landscape" else 0

    @orientation.setter
    def orientation(self, значение):
        self.milieu.organism.stress(1)
        у = по_порядку(self._свойства_для_записи(), "w:pgSz", _ПОРЯДОК_SECTPR)
        задать(у, "w:orient", "landscape" if значение == 1 else None)

    @typhon_visible("How the section starts: a WD_SECTION value. Assignable.")
    @property
    def start_type(self) -> int:
        self.milieu.organism.stress(1)
        з = атр(первый(self._у, "w:type"), "w:val", "nextPage")
        return {"continuous": 0, "nextColumn": 1, "nextPage": 2, "evenPage": 3,
                "oddPage": 4}.get(з, 2)

    @start_type.setter
    def start_type(self, значение):
        self.milieu.organism.stress(1)
        вид = {0: "continuous", 1: "nextColumn", 2: None, 3: "evenPage", 4: "oddPage"}
        if значение not in вид:
            _отказ("start_type must be a WD_SECTION value")
        у = первый(self._у, "w:type")
        if вид[значение] is None:
            if у is not None:
                убрать(у)
            return
        задать(у or по_порядку(self._свойства_для_записи(), "w:type", _ПОРЯДОК_SECTPR), "w:val", вид[значение])

    @typhon_visible("Whether the first page has its own header and footer. Assignable.")
    @property
    def different_first_page_header_footer(self) -> bool:
        self.milieu.organism.stress(1)
        у = первый(self._у, "w:titlePg")
        return у is not None and _да_нет(у)

    @different_first_page_header_footer.setter
    def different_first_page_header_footer(self, значение):
        self.milieu.organism.stress(1)
        у = первый(self._у, "w:titlePg")
        if not значение:
            if у is not None:
                убрать(у)
            return
        по_порядку(self._свойства_для_записи(), "w:titlePg", _ПОРЯДОК_SECTPR)

    @typhon_visible("The default page header of this section.")
    @property
    def header(self) -> "HeaderFooter":
        self.milieu.organism.stress(1)
        return HeaderFooter(self.milieu, self._д, self, "header", "default")

    @typhon_visible("The default page footer of this section.")
    @property
    def footer(self) -> "HeaderFooter":
        self.milieu.organism.stress(1)
        return HeaderFooter(self.milieu, self._д, self, "footer", "default")

    @typhon_visible("The header of the first page (shown when "
                    "different_first_page_header_footer is True).")
    @property
    def first_page_header(self) -> "HeaderFooter":
        self.milieu.organism.stress(1)
        return HeaderFooter(self.milieu, self._д, self, "header", "first")

    @typhon_visible("The footer of the first page.")
    @property
    def first_page_footer(self) -> "HeaderFooter":
        self.milieu.organism.stress(1)
        return HeaderFooter(self.milieu, self._д, self, "footer", "first")

    @typhon_visible("The header of even pages (when the document has odd/even headers).")
    @property
    def even_page_header(self) -> "HeaderFooter":
        self.milieu.organism.stress(1)
        return HeaderFooter(self.milieu, self._д, self, "header", "even")

    @typhon_visible("The footer of even pages.")
    @property
    def even_page_footer(self) -> "HeaderFooter":
        self.milieu.organism.stress(1)
        return HeaderFooter(self.milieu, self._д, self, "footer", "even")


_ПУСТОЙ_КОЛОНТИТУЛ = (
    _ПРОЛОГ + '<w:%(т)s xmlns:w="%(w)s" xmlns:r="http://schemas.openxmlformats.org/'
    'officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/'
    'drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/'
    'drawingml/2006/main"><w:p><w:pPr><w:pStyle w:val="%(стиль)s"/></w:pPr></w:p></w:%(т)s>')


@typhon_type
class HeaderFooter:
    """Колонтитул раздела: часть header*.xml/footer*.xml по ссылке из sectPr."""

    TYPHON_DESCRIPTION = (
        ("A page header or footer: paragraphs, tables, add_paragraph(), add_table(), "
        "is_linked_to_previous. Touching paragraphs creates it when the section has none."))

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._корень(False))

    def __init__(self, milieu, документ=None, раздел=None, вид=None, какой=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._р = раздел
        self._вид = вид                  # header | footer
        self._какой = какой              # default | first | even

    def _ссылка(self):
        return _ooxml._word_reference(self._р._у, self._вид, self._какой)

    def _действующая_часть(self):
        sections = _ooxml._word_sections_for_edit(self._д._тело())
        index = sections.index(self._р._у)
        rid = _ooxml._word_effective_ref(sections, index, self._вид, self._какой)
        if rid is None:
            return None
        пакет = self._д._живой()
        имя = пакет.цель(self._д._главная, rid)
        if not имя or not пакет.есть(имя):
            _отказ("missing %s relationship %s in %s" % (self._вид, rid, self._д._главная))
        return имя

    def _часть(self, создать):
        с = self._ссылка()
        пакет = self._д._живой()
        if с is not None:
            return пакет.цель(self._д._главная, атр(с, "r:id"))
        if not создать:
            return None
        имя = пакет.свободное_имя("word/%s%%d.xml" % self._вид)
        пакет.новая_часть(имя, _ПУСТОЙ_КОЛОНТИТУЛ % {
            "т": "hdr" if self._вид == "header" else "ftr", "w": _W,
            "стиль": "Header" if self._вид == "header" else "Footer"},
            "application/vnd.openxmlformats-officedocument.wordprocessingml.%s+xml"
            % self._вид)
        rid = пакет.новое_отношение(self._д._главная, self._вид, _ooxml.part_target(self._д._главная, имя))
        раздел = self._р._свойства_для_записи()
        _либа(_ooxml._word_set_ref, раздел, self._вид, self._какой, rid, пакет.мост)
        return имя

    def _корень(self, создать=True):
        имя = self._действующая_часть()
        if имя is None and создать:
            имя = self._часть(True)
        return self._д._живой().корень(имя) if имя else None

    @typhon_visible("Whether this header/footer is taken from the previous section (none of "
                    "its own). Assign False to give it its own, True to drop it.")
    @property
    def is_linked_to_previous(self) -> bool:
        self.milieu.organism.stress(1)
        return self._ссылка() is None

    @is_linked_to_previous.setter
    def is_linked_to_previous(self, значение):
        self.milieu.organism.stress(1)
        if значение:
            с = self._ссылка()
            if с is not None:
                убрать(с)
        else:
            self._часть(True)

    @typhon_visible("Paragraphs of the header/footer, as a list (one empty paragraph in a "
                    "new one).")
    @property
    def paragraphs(self) -> list:
        self.milieu.organism.stress(1)
        return [Paragraph(self.milieu, self._д, у) for у in дети(self._корень(), "w:p")]

    @typhon_visible("Tables of the header/footer, as a list.")
    @property
    def tables(self) -> list:
        self.milieu.organism.stress(1)
        return [Table(self.milieu, self._д, у) for у in дети(self._корень(), "w:tbl")]

    @typhon_visible("Add a paragraph: add_paragraph(text='', style=None).")
    def add_paragraph(self, text: str = "", style: object = None) -> "Paragraph":
        self.milieu.organism.stress(1)
        п = Paragraph(self.milieu, self._д, добавить(self._корень(), эл("w:p")))
        if text:
            п.add_run(text)
        if style is not None:
            п.style = style
        return п

    @typhon_visible("Add a table: add_table(rows, cols, width).")
    def add_table(self, rows: int, cols: int, width: object) -> "Table":
        self.milieu.organism.stress(1)
        self.milieu.organism.stress_magnitude(rows, БИТ_ДЛИНЫ)
        self.milieu.organism.stress(rows)
        т = добавить(self._корень(), _новая_таблица(rows, cols, _длина(width, "width")))
        return Table(self.milieu, self._д, т)


# ── картинки ──

_ВИДЫ_КАРТИНОК = {"svg": ("svg", "image/svg+xml"), "png": ("png", "image/png"), "jpeg": ("jpeg", "image/jpeg"),
                  "gif": ("gif", "image/gif"), "bmp": ("bmp", "image/bmp"),
                  "tiff": ("tiff", "image/tiff")}


def _сведения_картинки(milieu, данные):
    """(вид, ширина px, высота px, dpi) — заголовок файла, без раскодирования пикселей."""
    if данные[:8] == b"\x89PNG\r\n\x1a\n" and len(данные) >= 24:
        ш = int.from_bytes(данные[16:20], "big")
        в = int.from_bytes(данные[20:24], "big")
        dpi = 72
        i = данные.find(b"pHYs")
        if 0 < i < 4096 and len(данные) >= i + 13 and данные[i + 12] == 1:
            dpi = int(round(int.from_bytes(данные[i + 4:i + 8], "big") * 0.0254)) or 72
        return "png", ш, в, dpi
    if данные[:2] == b"\xff\xd8":
        мост = _Мост(milieu.organism)
        try:
            сведения = _ooxml.jpeg_info(данные, мост)
        finally:
            мост.вернуть_всё()
        if сведения:
            dpi = 72
            if данные[6:11] == b"JFIF\x00" and данные[13] == 1:
                dpi = int.from_bytes(данные[14:16], "big") or 72
            return "jpeg", сведения[0], сведения[1], dpi
    if данные[:6] in (b"GIF87a", b"GIF89a"):
        return ("gif", int.from_bytes(данные[6:8], "little"),
                int.from_bytes(данные[8:10], "little"), 72)
    if данные[:2] == b"BM" and len(данные) >= 26:
        return ("bmp", int.from_bytes(данные[18:22], "little"),
                abs(int.from_bytes(данные[22:26], "little", signed=True)), 96)
    if данные[:4] in (b"II*\x00", b"MM\x00*") and _img is not None:
        try:
            мета = _img.probe(данные)
            кадр = мета.frame_metas[0]
            return "tiff", кадр.width, кадр.height, int(кадр.dpi_x or 72)
        except Exception:                                      # noqa: BLE001
            pass
    _отказ("Could not determine the image type: PNG, JPEG, GIF, BMP or TIFF is expected")


def _размер_картинки(ш_пкс, в_пкс, dpi, ширина, высота):
    родная_ш = int(ш_пкс * EMU_INCH / dpi)
    родная_в = int(в_пкс * EMU_INCH / dpi)
    ширина = _длина(ширина, "width")
    высота = _длина(высота, "height")
    if ширина is None and высота is None:
        return родная_ш, родная_в
    if ширина is None:
        return int(родная_ш * высота / max(родная_в, 1)), высота
    if высота is None:
        return ширина, int(родная_в * ширина / max(родная_ш, 1))
    return ширина, высота


def _подготовить_рисунок(milieu, пакет, source, width, height, svg):
    data = _прочитать(milieu, source, "image")
    if data[:256].removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
        kind = _либа(_ooxml._sniff_ext, data)
        w, h = _ooxml.svg_pixel_size(data)
        dpi = 96
    else:
        kind, w, h, dpi = _сведения_картинки(milieu, data)
    cx, cy = _размер_картинки(w, h, dpi, width, height)
    name = source if isinstance(source, str) else "stream"
    kind, stored, vector = _либа(_ooxml.prepare_picture_data, name, (kind, data),
                                 (cx / _ooxml.EMU_PER_PT, cy / _ooxml.EMU_PER_PT), svg, пакет.мост)
    return kind, stored, vector, cx, cy


def _связи_рисунка(пакет, владелец, kind, stored, vector):
    rid = _положить_картинку(пакет, владелец, stored, kind)
    svg_rid = _положить_картинку(пакет, владелец, vector, "svg") if vector is not None else None
    return _ooxml.picture_blip(rid, svg_rid)


def _положить_картинку(пакет, владелец, данные, вид):
    расш, тип = _ВИДЫ_КАРТИНОК[вид]
    папка = владелец.rpartition("/")[0]
    имя = пакет.свободное_имя((папка + "/" if папка else "") + "media/image%d." + расш)
    пакет.новая_часть(имя, данные, None)
    пакет.тип_по_расширению(расш, тип)
    return пакет.новое_отношение(владелец, "image", _ooxml.part_target(владелец, имя))


def _следующий_номер_рисунка(документ):
    пакет = документ._живой()
    наибольший = 0
    for дерево in list(пакет.деревья.values()):
        for у in дерево.find_all_ns(_XML_NS_MAP["wp"], "docPr"):
            try:
                наибольший = max(наибольший, int(атр(у, "id", "0")))
            except ValueError:
                pass
    return наибольший + 1


_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"


def _xml_картинки(пакет, blip, ширина, высота, номер):
    xml = (
        '<w:drawing xmlns:w="%s" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
        'wordprocessingDrawing" xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
        '2006/relationships"><wp:inline distT="0" distB="0" distL="0" distR="0">'
        '<wp:extent cx="%d" cy="%d"/><wp:docPr id="%d" name="Picture %d"/>'
        '<wp:cNvGraphicFramePr><a:graphicFrameLocks xmlns:a="%s" noChangeAspect="1"/>'
        '</wp:cNvGraphicFramePr><a:graphic xmlns:a="%s"><a:graphicData uri="%s">'
        '<pic:pic xmlns:pic="%s"><pic:nvPicPr><pic:cNvPr id="%d" name="image%d"/>'
        '<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill>%s<a:stretch>'
        '<a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/>'
        '<a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        '</pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing>'
        % (_W, ширина, высота, номер, номер, _A, _A, _PIC, _PIC, номер, номер, blip,
           ширина, высота))
    узел = _ooxml.parse(xml, пакет.мост).first_element()
    return узел


@typhon_type
class InlineShape:
    """Картинка в тексте: wp:inline."""

    TYPHON_QUALNAME = "docx.shape.InlineShape"
    TYPHON_DESCRIPTION = "A picture placed in the text: width and height (assignable)."

    element = _xml_property(lambda obj: obj._д, lambda obj: obj._у)

    def __init__(self, milieu, документ=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = документ
        self._у = узел

    def _размер(self, ось, значение=None):
        протяж = self._у.first_ns(_XML_NS_MAP["wp"], "extent")
        расш = self._у.find_all_ns(_XML_NS_MAP["a"], "ext")
        if значение is None:
            return int(атр(протяж, ось, "0"))
        for у in [протяж] + расш:
            if у is not None:
                задать(у, ось, str(int(значение)))

    @typhon_visible("Picture width as a length. Assignable.")
    @_length_property
    def width(self) -> int:
        self.milieu.organism.stress(1)
        return self._размер("cx")

    @width.setter
    def width(self, значение):
        self.milieu.organism.stress(1)
        self._размер("cx", _длина(значение, "width"))

    @typhon_visible("Picture height as a length. Assignable.")
    @_length_property
    def height(self) -> int:
        self.milieu.organism.stress(1)
        return self._размер("cy")

    @height.setter
    def height(self, значение):
        self.milieu.organism.stress(1)
        self._размер("cy", _длина(значение, "height"))


# ── свойства документа ──

_CORE = ("application/vnd.openxmlformats-package.core-properties+xml")
_ПУСТЫЕ_СВОЙСТВА = (
    _ПРОЛОГ + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
    'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"></cp:coreProperties>')
_ПОЛЯ_СВОЙСТВ = {"title": "dc:title", "subject": "dc:subject", "author": "dc:creator",
                 "keywords": "cp:keywords", "comments": "dc:description",
                 "category": "cp:category", "last_modified_by": "cp:lastModifiedBy",
                 "content_status": "cp:contentStatus", "language": "dc:language",
                 "identifier": "dc:identifier", "version": "cp:version",
                 "revision": "cp:revision", "created": "dcterms:created",
                 "modified": "dcterms:modified", "last_printed": "cp:lastPrinted"}


def _часть_свойств(пакет, создать):
    for _r, тип, цель, _м in пакет.отношения(""):
        if тип.endswith("/core-properties"):
            return цель.lstrip("/")
    if not создать:
        return None
    имя = "docProps/core.xml"
    пакет.новая_часть(имя, _ПУСТЫЕ_СВОЙСТВА, _CORE)
    пакет.новое_отношение("", "http://schemas.openxmlformats.org/package/2006/relationships/"
                              "metadata/core-properties", имя)
    return имя


@typhon_type
class CoreProperties:
    """Свойства документа (docProps/core.xml) — общие у docx, xlsx и pptx."""

    TYPHON_QUALNAME = "docx.opc.coreprops.CoreProperties"
    TYPHON_DESCRIPTION = (
        "Document properties: title, subject, author, keywords, comments, category, "
        "last_modified_by, content_status, language, identifier, version, revision (int), "
        "created, modified, last_printed (datetime). All assignable.")

    def __init__(self, milieu, пакет=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._п = пакет

    def _получить(self, поле):
        имя = _часть_свойств(self._п, False)
        if имя is None:
            return None if поле in ("created", "modified", "last_printed") else (
                0 if поле == "revision" else "")
        у = первый(self._п.корень(имя), _ПОЛЯ_СВОЙСТВ[поле])
        текст = _текст_узла(у) if у is not None else ""
        if поле in ("created", "modified", "last_printed"):
            if not текст:
                return None
            try:
                return _dt.datetime.strptime(текст.rstrip("Z")[:19], "%Y-%m-%dT%H:%M:%S")
            except ValueError:
                return None
        if поле == "revision":
            return int(текст) if текст.isdigit() else 0
        return текст

    def _задать(self, поле, значение):
        имя = _часть_свойств(self._п, True)
        корень = self._п.корень(имя)
        тег = _ПОЛЯ_СВОЙСТВ[поле]
        у = первый(корень, тег)
        if у is None:
            у = добавить(корень, эл(тег, {"xsi:type": "dcterms:W3CDTF"}
                                     if тег.startswith("dcterms:") else None))
        if isinstance(значение, _dt.datetime):
            значение = значение.strftime("%Y-%m-%dT%H:%M:%SZ")
        текст = "" if значение is None else str(значение)
        _оплатить_текст(self.milieu.organism, текст)
        задать_текст(у, текст)

    def _свойство(поле, описание, тип="str"):           # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            return self._получить(поле)

        def поставить(self, значение):
            self.milieu.organism.stress(1)
            self._задать(поле, значение)
        получить.__annotations__ = {"return": тип}
        return typhon_visible(описание)(property(получить, поставить))

    title = _свойство("title", "Document title. Assignable.")
    subject = _свойство("subject", "Document subject. Assignable.")
    author = _свойство("author", "Author of the document. Assignable.")
    keywords = _свойство("keywords", "Keywords of the document. Assignable.")
    comments = _свойство("comments", "Comments (description) of the document. Assignable.")
    category = _свойство("category", "Document category. Assignable.")
    last_modified_by = _свойство("last_modified_by", "Who saved the document last. "
                                                     "Assignable.")
    content_status = _свойство("content_status", "Status such as 'Draft'. Assignable.")
    language = _свойство("language", "Language of the document. Assignable.")
    identifier = _свойство("identifier", "Identifier of the document. Assignable.")
    version = _свойство("version", "Version string. Assignable.")
    revision = _свойство("revision", "Revision number as int. Assignable.", "int")
    created = _свойство("created", "Creation time as datetime, or None. Assignable.",
                        datetime | None)
    modified = _свойство("modified", "Last save time as datetime, or None. Assignable.",
                         datetime | None)
    last_printed = _свойство("last_printed", "Last print time as datetime, or None. "
                                             "Assignable.", datetime | None)
    del _свойство


# ── docx.shared, docx.enum, сам модуль ──

class _Единицы:
    """Единицы длины и цвет — общие у docx.shared и pptx.util / pptx.dml.color."""

    def _емю(self, значение, на, что):
        self.milieu.organism.stress(1)
        _число(значение, что)
        return Length(self.milieu, int(значение * на))

    @typhon_visible("Length from points: Pt(12) — a whole number of EMU (152400).")
    def Pt(self, points: float) -> "Length":
        return self._емю(points, EMU_PT, "points")

    @typhon_visible("Length from inches: Inches(1.5).")
    def Inches(self, inches: float) -> "Length":
        return self._емю(inches, EMU_INCH, "inches")

    @typhon_visible("Length from centimetres: Cm(2).")
    def Cm(self, cm: float) -> "Length":
        return self._емю(cm, EMU_CM, "cm")

    @typhon_visible("Length from millimetres: Mm(20).")
    def Mm(self, mm: float) -> "Length":
        return self._емю(mm, EMU_MM, "mm")

    @typhon_visible("Length from English Metric Units as they are: Emu(914400).")
    def Emu(self, emu: int) -> "Length":
        return self._емю(emu, 1, "emu")

    @typhon_visible("Length from twentieths of a point: Twips(240).")
    def Twips(self, twips: int) -> "Length":
        _число(twips, "twips")
        self.milieu.organism.stress(1)
        return Length(self.milieu, round(twips * EMU_TWIP))

    @typhon_visible("+::Read six hexadecimal digits into an RGBColor value.")
    def RGBColor_from_string(self, rgb_hex_str: str) -> "RGBColor":
        self.milieu.organism.stress(1)
        return RGBColor(self.milieu, _цвет_hex(rgb_hex_str))


@typhon_type
class RGBColor:
    TYPHON_DESCRIPTION = "An Office RGB color: three integer channels. str(color) returns six upper-case hexadecimal digits."

    def __init__(self, milieu, hex_value="000000"):
        self.milieu = milieu
        self._typhon_handle = None
        self._hex = hex_value

    @typhon_constructor
    def _create(self, r: int, g: int, b: int) -> None:
        self.milieu.organism.stress(1)
        if any(isinstance(c, bool) or not isinstance(c, int) or not 0 <= c <= 255 for c in (r, g, b)):
            _отказ("RGBColor() takes three integers from 0 to 255")
        self._hex = "%02X%02X%02X" % (r, g, b)

    @typhon_str
    def __str__(self):
        self.milieu.organism.stress(1)
        return self._hex

    @typhon_iter
    def _channels(self):
        self.milieu.organism.stress(1)
        return list(bytes.fromhex(self._hex))

    @typhon_getitem
    def __getitem__(self, key):
        return _элемент_списка(self._channels(), key, "RGB channel")

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return 3

    @_кит.typhon_compare("==")
    def __eq__(self, other):
        self.milieu.organism.stress(1)
        if isinstance(other, RGBColor):
            return self._hex == other._hex
        return isinstance(other, tuple) and tuple(self._channels()) == other


def _свойство_перечня(класс, описание, имя=None):
    """Перечень как член модуля: `docx.enum.text.WD_BREAK` и `from docx.enum.text import
    WD_BREAK` — оба через этот член (подмодули ведут на сам модуль). класс — имя класса
    перечня строкой: в теле класса модуля имя перечня уже занято самим членом."""
    def получить(self):
        self.milieu.organism.stress(1)
        return globals()[класс](self.milieu)
    получить.__name__ = имя or класс
    получить.__annotations__ = {"return": класс}
    return typhon_visible(описание)(property(получить))


def _свойство_себя(имя, описание, тип):
    """Подмодуль, который ведёт на сам модуль: `docx.shared` — это `docx`."""
    def получить(self):
        self.milieu.organism.stress(1)
        return self
    получить.__name__ = имя
    получить.__annotations__ = {"return": тип}
    return typhon_visible(описание)(property(получить))


def _открыть_ooxml(milieu, данные, формат, имя_пакета):
    """Пакет чужого файла. Не тот формат — как у пакета-образца: «не найден пакет»."""
    if данные[:2] != b"PK":
        _отказ("Package not found at the given path: it is not a %s file" % имя_пакета)
    пакет = _Пакет(milieu, данные)
    if пакет.пакет.format() != формат:
        пакет.закрыть()
        _отказ("file is not a %s package" % имя_пакета)
    return пакет


@typhon_type
class DocxModule(_Единицы):
    """Точка входа `docx` — модуль python-docx. Подмодули (`docx.shared`, `docx.enum.text`…)
    ведут на него же: в нём их имена."""

    TYPHON_MODULE = "docx"
    TYPHON_EXPORTS = {"RGBColor": RGBColor}
    TYPHON_DESCRIPTION = (
        "Word documents (.docx): docx.Document() for a new one, docx.Document('in.docx') "
        "to open one. Units and colors as in docx.shared (Pt, Inches, Cm, RGBColor), "
        "enumerations as in docx.enum.text, docx.enum.table, docx.enum.section and "
        "docx.enum.style (WD_ALIGN_PARAGRAPH, WD_BREAK…); `from docx.shared import Pt` and "
        "docx.shared.Pt(12) both work.")

    oxml = _свойство_себя("oxml", "office_xml::OOXML element construction and namespace helpers.", "DocxModule")
    ns = _свойство_себя("ns", "office_xml::qn(tag) expands an Office prefix.", "DocxModule")
    qn = typhon_visible("office_xml::Expand a prefixed name, for example qn('w:val').")(_xml_qn)
    OxmlElement = typhon_visible("office_xml::Create a detached element, for example OxmlElement('a:ln').")(_xml_factory)

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        "Open a .docx file — by name or a file opened with 'rb' — or make a new empty "
        "document when no file is given: Document(docx=None).")
    def Document(self, docx: object = None) -> "Document":
        self.milieu.organism.stress(1)
        if docx is None:
            return Document(self.milieu, _новый_docx(self.milieu))
        данные = _прочитать(self.milieu, docx, "document")
        return Document(self.milieu, _открыть_ooxml(self.milieu, данные, "docx",
                                                     "Word (.docx)"))

    dml = _свойство_себя("dml", "docx.enum.dml color enumerations.", "DocxModule")
    shared = _свойство_себя("shared", "docx.shared: Pt, Inches, Cm, Mm, Emu, Twips, RGBColor.", "DocxModule")
    MSO_THEME_COLOR_INDEX = _свойство_перечня("MSO_THEME_COLOR_INDEX", "Office color scheme slots.")
    MSO_THEME_COLOR = _свойство_перечня("MSO_THEME_COLOR_INDEX", "Alias for MSO_THEME_COLOR_INDEX.", "MSO_THEME_COLOR")
    enum = _свойство_себя("enum", "docx.enum: its submodules text, table, section, style.", "DocxModule")
    text = _свойство_себя("text", "docx.enum.text: WD_ALIGN_PARAGRAPH, WD_BREAK, WD_COLOR_INDEX, "
                          "WD_UNDERLINE, WD_LINE_SPACING.", "DocxModule")
    table = _свойство_себя("table", "docx.enum.table: WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL.", "DocxModule")
    section = _свойство_себя("section", "docx.enum.section: WD_ORIENT, WD_SECTION.", "DocxModule")
    style = _свойство_себя("style", "docx.enum.style: WD_STYLE_TYPE.", "DocxModule")

    WD_ALIGN_PARAGRAPH = _свойство_перечня(
        "WD_ALIGN_PARAGRAPH", "Paragraph alignment: LEFT, CENTER, RIGHT, JUSTIFY, DISTRIBUTE.")
    WD_PARAGRAPH_ALIGNMENT = _свойство_перечня(
        "WD_ALIGN_PARAGRAPH", "Same as WD_ALIGN_PARAGRAPH.", "WD_PARAGRAPH_ALIGNMENT")
    WD_BREAK = _свойство_перечня("WD_BREAK", "Break kinds: LINE, PAGE, COLUMN.")
    WD_COLOR_INDEX = _свойство_перечня(
        "WD_COLOR_INDEX", "Highlight colors: YELLOW, BRIGHT_GREEN, TURQUOISE, PINK…")
    WD_COLOR = _свойство_перечня("WD_COLOR_INDEX", "Same as WD_COLOR_INDEX.", "WD_COLOR")
    WD_UNDERLINE = _свойство_перечня(
        "WD_UNDERLINE", "Underline kinds: SINGLE, DOUBLE, DOTTED, THICK, DASH, WAVY, WORDS.")
    WD_LINE_SPACING = _свойство_перечня(
        "WD_LINE_SPACING", "Line spacing rules: SINGLE, ONE_POINT_FIVE, DOUBLE, EXACTLY…")
    WD_TABLE_ALIGNMENT = _свойство_перечня(
        "WD_TABLE_ALIGNMENT", "Table placement: LEFT, CENTER, RIGHT.")
    WD_ALIGN_VERTICAL = _свойство_перечня(
        "WD_ALIGN_VERTICAL", "Cell vertical alignment: TOP, CENTER, BOTTOM.")
    WD_CELL_VERTICAL_ALIGNMENT = _свойство_перечня(
        "WD_ALIGN_VERTICAL", "Same as WD_ALIGN_VERTICAL.", "WD_CELL_VERTICAL_ALIGNMENT")
    WD_ORIENT = _свойство_перечня("WD_ORIENT", "Orientation: PORTRAIT, LANDSCAPE.")
    WD_ORIENTATION = _свойство_перечня("WD_ORIENT", "Same as WD_ORIENT.", "WD_ORIENTATION")
    WD_SECTION = _свойство_перечня(
        "WD_SECTION", "Section start: CONTINUOUS, NEW_PAGE, NEW_COLUMN, EVEN_PAGE, ODD_PAGE.")
    WD_SECTION_START = _свойство_перечня("WD_SECTION", "Same as WD_SECTION.", "WD_SECTION_START")
    WD_STYLE_TYPE = _свойство_перечня(
        "WD_STYLE_TYPE", "Style kinds: PARAGRAPH, CHARACTER, TABLE, LIST.")


# ═════════════════════════════════════════════════════════════════════════════════════
#                                        openpyxl
# ═════════════════════════════════════════════════════════════════════════════════════

_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_CT_SHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
_CT_SST = "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
_ЭПОХА = _dt.datetime(1899, 12, 30)

# Порядок детей worksheet по схеме (CT_Worksheet) — для вставки новых частей листа.
_ПОРЯДОК_ЛИСТА = ["sheetPr", "dimension", "sheetViews", "sheetFormatPr", "cols", "sheetData",
                  "sheetCalcPr", "sheetProtection", "protectedRanges", "scenarios",
                  "autoFilter", "sortState", "dataConsolidate", "customSheetViews",
                  "mergeCells", "phoneticPr", "conditionalFormatting", "dataValidations",
                  "hyperlinks", "printOptions", "pageMargins", "pageSetup", "headerFooter",
                  "rowBreaks", "colBreaks", "customProperties", "cellWatches",
                  "ignoredErrors", "smartTags", "drawing", "legacyDrawing",
                  "legacyDrawingHF", "picture", "oleObjects", "controls", "webPublishItems",
                  "tableParts", "extLst"]
_ПОРЯДОК_ШРИФТА = ["b", "i", "strike", "condense", "extend", "outline", "shadow", "u",
                   "vertAlign", "sz", "color", "name", "family", "charset", "scheme"]

_ВСТРОЕННЫЕ_ФОРМАТЫ = {
    0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%",
    11: "0.00E+00", 12: "# ?/?", 13: "# ??/??", 14: "mm-dd-yy", 15: "d-mmm-yy",
    16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM", 19: "h:mm:ss AM/PM", 20: "h:mm",
    21: "h:mm:ss", 22: "m/d/yy h:mm", 37: "#,##0 ;(#,##0)", 38: "#,##0 ;[Red](#,##0)",
    39: "#,##0.00;(#,##0.00)", 40: "#,##0.00;[Red](#,##0.00)", 45: "mm:ss",
    46: "[h]:mm:ss", 47: "mmss.0", 48: "##0.0E+0", 49: "@"}
_ФОРМАТ_В_ИД = {в: к for к, в in _ВСТРОЕННЫЕ_ФОРМАТЫ.items()}


def _лок(узел):
    return узел.tag.rsplit(":", 1)[-1] if узел is not None and узел.tag else ""


def _сдети(узел, лок=None):
    return [д for д in узел.children if д.kind == _ЭЛ and (лок is None or д.matches(_S, лок))]


def _спервый(узел, лок):
    for д in узел.children:
        if д.matches(_S, лок):
            return д
    return None


def _префикс(узел):
    return узел.tag[:-len(_лок(узел))]


def _сэл(образец, лок, атр_=None, *дети_):
    """Элемент SpreadsheetML с тем же префиксом, что у образца (обычно без префикса)."""
    return эл(_префикс(образец) + лок, атр_, *дети_)


def _спо_порядку(родитель, лок, порядок, атр_=None):
    есть = _спервый(родитель, лок)
    if есть is not None:
        return есть
    новый = _сэл(родитель, лок, атр_)
    место = порядок.index(лок)
    for i, д in enumerate(родитель.children):
        if д.kind == _ЭЛ and _лок(д) in порядок and порядок.index(_лок(д)) > место:
            return добавить(родитель, новый, i)
    return добавить(родитель, новый)


def _буквы(n):
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 18278:
        _отказ("Invalid column index: column numbers run from 1 to 18278")
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _номер_колонки(буквы):
    if not isinstance(буквы, str) or not re.fullmatch(r"[A-Za-z]{1,3}", буквы):
        _отказ("Invalid column name: a column is one to three letters, such as 'B' or 'AA'")
    n = 0
    for с in буквы.upper():
        n = n * 26 + ord(с) - 64
    return n


_АДРЕС = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")


def _разобрать_адрес(адрес):
    м = _АДРЕС.match(адрес or "")
    if not м:
        _отказ("Invalid cell coordinates: a cell is written like 'A1'")
    return int(м.group(2)), _номер_колонки(м.group(1))


def _диапазон(текст):
    """'A1:C3' → (r1, c1, r2, c2); 'A1' — одна ячейка."""
    if not isinstance(текст, str):
        _не_тот_тип("a range is written like 'A1:C3'")
    части = текст.split(":")
    if len(части) == 1:
        r, c = _разобрать_адрес(части[0])
        return r, c, r, c
    if len(части) != 2:
        _отказ("a range is written like 'A1:C3'")
    r1, c1 = _разобрать_адрес(части[0])
    r2, c2 = _разобрать_адрес(части[1])
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def _формат_даты(код):
    """Похож ли числовой формат на дату или время (как openpyxl.is_date_format)."""
    if not код or код == "General":
        return False
    чистый = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.|_.|\*.', "", код)
    return bool(re.search(r"[dmyhs]", чистый, re.I)) and not re.fullmatch(r"[#0.,%E+\- ]*",
                                                                          чистый)


def _в_дату(число, код):
    дата = _ЭПОХА + _dt.timedelta(days=float(число))
    if float(число) < 1 and not re.search(r"[dmy]", re.sub(r'"[^"]*"', "", код), re.I):
        return дата.time()
    return дата


def _из_даты(значение):
    if isinstance(значение, _dt.datetime):
        д = значение - _ЭПОХА
        return д.days + д.seconds / 86400.0 + д.microseconds / 86400e6
    if isinstance(значение, _dt.date):
        return (_dt.datetime(значение.year, значение.month, значение.day) - _ЭПОХА).days
    if isinstance(значение, _dt.time):
        return (значение.hour * 3600 + значение.minute * 60 + значение.second) / 86400.0
    return None


def _число_из_текста(т):
    try:
        if re.fullmatch(r"-?\d+", т):
            return int(т)
        ч = float(т)
        return int(ч) if ч.is_integer() and "E" not in т.upper() and "." not in т else ч
    except ValueError:
        return т


# ── сдвиг формул (общие формулы и insert_rows openpyxl не трогает; общие — переводит) ──

_ССЫЛКА_В_ФОРМУЛЕ = re.compile(r"(\"[^\"]*\")|(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\w(])")


def _сдвинуть_формулу(формула, dr, dc):
    def сдвиг(м):
        if м.group(1):
            return м.group(1)
        кол = м.group(3)
        ряд = int(м.group(5))
        if not м.group(2):
            кол = _буквы(max(1, _номер_колонки(кол) + dc))
        if not м.group(4):
            ряд = max(1, ряд + dr)
        return "%s%s%s%s" % (м.group(2), кол, м.group(4), ряд)
    return _ССЫЛКА_В_ФОРМУЛЕ.sub(сдвиг, формула)


# ── значения стилей openpyxl ──

def _аргб(значение, что):
    """Цвет openpyxl: 'RRGGBB' или 'AARRGGBB' → 'AARRGGBB'; Color — его rgb."""
    if isinstance(значение, Color) and значение.type == "rgb":
        return значение.rgb
    if isinstance(значение, str):
        с = значение.lstrip("#").upper()
        if re.fullmatch(r"[0-9A-F]{6}", с):
            return "00" + с
        if re.fullmatch(r"[0-9A-F]{8}", с):
            return с
    _отказ("%s: colors must be aRGB hex values such as 'FFFF0000' or 'FF0000'" % что)


@typhon_type
class Color:
    """Цвет openpyxl."""

    TYPHON_QUALNAME = "openpyxl.styles.colors.Color"
    TYPHON_DESCRIPTION = "An Excel color: type identifies rgb, indexed, theme or auto; value and tint survive saving."

    def __init__(self, milieu, value="00000000", kind="rgb", tint=0.0):
        self.milieu = milieu
        self._typhon_handle = None
        self._kind = kind
        self._value = value
        self._tint = tint

    @typhon_constructor
    def _создать(self, rgb: str = "00000000", indexed: int = None, auto: bool = None,
                 theme: int = None, tint: float = 0.0) -> None:
        self.milieu.organism.stress(1)
        _число(tint, "tint")
        if not -1 <= tint <= 1:
            _отказ("tint must be between -1 and 1")
        if indexed is not None:
            _целое(indexed, "indexed")
            self._kind, self._value = "indexed", indexed
        elif theme is not None:
            _целое(theme, "theme")
            self._kind, self._value = "theme", theme
        elif auto is not None:
            self._kind, self._value = "auto", bool(auto)
        else:
            self._kind, self._value = "rgb", _аргб(rgb, "Color")
        self._tint = float(tint)

    @property
    @typhon_visible("Active color model: rgb, theme, indexed or auto.")
    def type(self) -> str:
        self.milieu.organism.stress(1)
        return self._kind

    @property
    @typhon_visible("The value of the active color model.")
    def value(self) -> str | int | bool:
        self.milieu.organism.stress(1)
        return self._value

    def _channel(kind, annotation, description):
        def read(self):
            self.milieu.organism.stress(1)
            return self._value if self._kind == kind else None
        read.__name__ = kind
        read.__annotations__ = {"return": annotation}
        return typhon_visible(description)(property(read))

    rgb = _channel("rgb", str | None, "Direct color in AARRGGBB form, or None.")
    indexed = _channel("indexed", int | None, "Legacy palette index, or None.")
    auto = _channel("auto", bool | None, "Automatic color flag, or None.")
    theme = _channel("theme", int | None, "Theme index, or None.")

    @property
    @typhon_visible("Tint from -1 to 1.")
    def tint(self) -> float:
        self.milieu.organism.stress(1)
        return self._tint

    def _xml(self, образец, лок):
        value = str(int(self._value)) if self._kind == "auto" else str(self._value)
        attrs = {self._kind: value}
        if self._tint:
            attrs["tint"] = str(self._tint)
        return _сэл(образец, лок, attrs)

    def _ключ(self):
        return (self._kind, self._value, self._tint)


def _цвет_из_узла(milieu, узел):
    if узел is None:
        return None
    tint = float(атр(узел, "tint", 0))
    for kind in ("indexed", "theme", "auto"):
        raw = атр(узел, kind)
        if raw is not None:
            value = raw in ("1", "true", "on") if kind == "auto" else int(raw)
            return Color(milieu, value, kind, tint)
    return Color(milieu, (атр(узел, "rgb") or "00000000").upper(), "rgb", tint)


def _цвет_арг(milieu, значение, что):
    if значение is None:
        return None
    if isinstance(значение, Color):
        return значение
    return Color(milieu, _аргб(значение, что))


class _Значение:
    """Основа неизменяемых значений стиля openpyxl (Font, PatternFill, Side, Border,
    Alignment): поля в словаре, сравнение по полям."""

    ПОЛЯ = ()

    def __init__(self, milieu, **поля):
        self.milieu = milieu
        self._typhon_handle = None
        self._п = dict(поля)

    def _ключ(self):
        return tuple((к, в._ключ() if hasattr(в, "_ключ") else в)
                     for к, в in sorted(self._п.items()))

    def _копия(self, **замена):
        неизвестные = set(замена) - set(self.ПОЛЯ)
        if неизвестные:
            _не_тот_тип("%s() got an unexpected keyword argument" % type(self).__name__)
        поля = dict(self._п)
        поля.update(замена)
        return type(self)(self.milieu, **поля)


def _поле(имя, описание, тип=bool | int | float | str | None):
    def получить(self):
        self.milieu.organism.stress(1)
        return self._п.get(имя)
    получить.__name__ = имя
    получить.__annotations__ = {"return": тип}
    return typhon_visible(описание)(property(получить))


def _копирование(описание, тип):
    def copy(self, **kwargs):
        self.milieu.organism.stress(1)
        return self._копия(**kwargs)
    copy.__annotations__ = {"kwargs": "object", "return": тип}
    return typhon_visible(описание)(copy)


@typhon_type
class Font(_Значение):
    TYPHON_QUALNAME = "openpyxl.styles.fonts.Font"
    TYPHON_DESCRIPTION = (
        ("Cell font: name, size, bold, italic, underline ('single', 'double'), strike, "
        "vertAlign ('superscript', 'subscript'), color (a Color; color.rgb). Immutable: "
        "assign a new Font to cell.font."))
    ПОЛЯ = ("name", "size", "bold", "italic", "underline", "strike", "vertAlign", "color",
            "family", "scheme", "charset", "outline", "shadow", "condense", "extend", "b", "i",
            "u", "sz")

    @typhon_constructor
    def _создать(self, name: str = None, size: float = None, bold: bool = None, italic: bool = None,
                underline: str = None, strike: bool = None, color: object = None,
                vertAlign: str = None, b: bool = None, i: bool = None, u: str = None,
                sz: float = None, family: int = None, scheme: str = None) -> None:
        кв = {к: з for к, з in locals().items() if к != "self" and з is not None}
        self.milieu.organism.stress(1)
        self._п = _нормализовать_стиль(type(self), self.milieu, кв)._п

    name = _поле("name", "Typeface name such as 'Calibri'.")
    size = _поле("size", "Size in points.")
    bold = _поле("bold", "Bold: True or False.")
    italic = _поле("italic", "Italic: True or False.")
    underline = _поле("underline", "Underline: None, 'single', 'double', 'singleAccounting'.")
    strike = _поле("strike", "Strikethrough: True or False.")
    vertAlign = _поле("vertAlign", "None, 'superscript' or 'subscript'.")
    color = _поле("color", "Font color as a Color, or None.", "Color")
    copy = _копирование("A copy with some fields changed: font.copy(bold=True).", "Font")

    def _xml(self, образец):
        у = _сэл(образец, "font")
        п = self._п
        for лок, ключ in (("b", "bold"), ("i", "italic"), ("strike", "strike"),
                          ("outline", "outline"), ("shadow", "shadow"),
                          ("condense", "condense"), ("extend", "extend")):
            if п.get(ключ):
                добавить(у, _сэл(образец, лок))
        if п.get("underline"):
            добавить(у, _сэл(образец, "u", None if п["underline"] == "single"
                             else {"val": п["underline"]}))
        if п.get("vertAlign"):
            добавить(у, _сэл(образец, "vertAlign", {"val": п["vertAlign"]}))
        if п.get("size") is not None:
            добавить(у, _сэл(образец, "sz", {"val": _число_текстом(п["size"])}))
        if п.get("color") is not None:
            добавить(у, п["color"]._xml(образец, "color"))
        if п.get("name"):
            добавить(у, _сэл(образец, "name", {"val": п["name"]}))
        if п.get("family") is not None:
            добавить(у, _сэл(образец, "family", {"val": _число_текстом(п["family"])}))
        if п.get("scheme"):
            добавить(у, _сэл(образец, "scheme", {"val": п["scheme"]}))
        return у


def _число_текстом(ч):
    if isinstance(ч, float) and ч.is_integer():
        return str(int(ч))
    return str(ч)


def _шрифт_из_узла(milieu, у):
    п = {}
    for д in _сдети(у):
        л = _лок(д)
        if л in ("b", "i", "strike", "outline", "shadow", "condense", "extend"):
            п[{"b": "bold", "i": "italic"}.get(л, л)] = атр(д, "val", "1") not in ("0",
                                                                                     "false")
        elif л == "u":
            п["underline"] = атр(д, "val", "single")
        elif л == "vertAlign":
            п["vertAlign"] = атр(д, "val")
        elif л == "sz":
            п["size"] = _число_из_текста(атр(д, "val", "11"))
        elif л == "color":
            п["color"] = _цвет_из_узла(milieu, д)
        elif л in ("name", "rFont"):
            п["name"] = атр(д, "val")
        elif л == "family":
            п["family"] = _число_из_текста(атр(д, "val", "2"))
        elif л == "scheme":
            п["scheme"] = атр(д, "val")
    for к in ("bold", "italic", "strike"):
        п.setdefault(к, False)
    return Font(milieu, **п)


@typhon_type
class PatternFill(_Значение):
    TYPHON_QUALNAME = "openpyxl.styles.fills.PatternFill"
    TYPHON_DESCRIPTION = (
        ("Cell fill: fill_type ('solid' and other patterns or None), start_color and "
        "end_color (also fgColor, bgColor) as Color."))
    ПОЛЯ = ("fill_type", "start_color", "end_color", "patternType", "fgColor", "bgColor")

    @typhon_constructor
    def _создать(self, patternType: str = None, fgColor: object = None, bgColor: object = None,
                fill_type: str = None, start_color: object = None, end_color: object = None) -> None:
        кв = {к: з for к, з in locals().items() if к != "self" and з is not None}
        self.milieu.organism.stress(1)
        self._п = _нормализовать_стиль(type(self), self.milieu, кв)._п

    fill_type = _поле("fill_type", "Pattern such as 'solid', or None for no fill.")
    patternType = _поле("fill_type", "Same as fill_type.")
    start_color = _поле("start_color", "Foreground color of the pattern as a Color.", "Color")
    fgColor = _поле("start_color", "Same as start_color.", "Color")
    end_color = _поле("end_color", "Background color of the pattern as a Color.", "Color")
    bgColor = _поле("end_color", "Same as end_color.", "Color")
    copy = _копирование("A copy with some fields changed.", "PatternFill")

    def _xml(self, образец):
        п = self._п
        узор = _сэл(образец, "patternFill",
                    {"patternType": п["fill_type"]} if п.get("fill_type") else None)
        if п.get("start_color") is not None:
            добавить(узор, п["start_color"]._xml(образец, "fgColor"))
        if п.get("end_color") is not None:
            добавить(узор, п["end_color"]._xml(образец, "bgColor"))
        return _сэл(образец, "fill", None, узор)


def _заливка_из_узла(milieu, у):
    узор = _спервый(у, "patternFill")
    if узор is None:
        return PatternFill(milieu, fill_type=None, start_color=Color(milieu),
                           end_color=Color(milieu))
    return PatternFill(milieu, fill_type=атр(узор, "patternType"),
                       start_color=_цвет_из_узла(milieu, _спервый(узор, "fgColor"))
                       or Color(milieu),
                       end_color=_цвет_из_узла(milieu, _спервый(узор, "bgColor"))
                       or Color(milieu))


@typhon_type
class Side(_Значение):
    TYPHON_QUALNAME = "openpyxl.styles.borders.Side"
    TYPHON_DESCRIPTION = (
        ("One border line: style ('thin', 'medium', 'thick', 'dashed', 'dotted', 'double', "
        "'hair' and others, or None) and color."))
    ПОЛЯ = ("style", "color", "border_style")

    @typhon_constructor
    def _создать(self, style: str = None, color: object = None, border_style: str = None) -> None:
        кв = {к: з for к, з in locals().items() if к != "self" and з is not None}
        self.milieu.organism.stress(1)
        self._п = _нормализовать_стиль(type(self), self.milieu, кв)._п

    style = _поле("style", "Line style such as 'thin', or None.")
    border_style = _поле("style", "Same as style.")
    color = _поле("color", "Line color as a Color, or None.", "Color")
    copy = _копирование("A copy with some fields changed.", "Side")


@typhon_type
class Border(_Значение):
    TYPHON_QUALNAME = "openpyxl.styles.borders.Border"
    TYPHON_DESCRIPTION = (
        "Cell borders: left, right, top, bottom, diagonal — each a Side.")
    ПОЛЯ = ("left", "right", "top", "bottom", "diagonal", "diagonalUp", "diagonalDown",
            "outline", "vertical", "horizontal")

    @typhon_constructor
    def _создать(self, left: "Side" = None, right: "Side" = None, top: "Side" = None,
                bottom: "Side" = None, diagonal: "Side" = None, diagonalUp: bool = None,
                diagonalDown: bool = None, outline: bool = None, vertical: "Side" = None,
                horizontal: "Side" = None) -> None:
        кв = {к: з for к, з in locals().items() if к != "self" and з is not None}
        self.milieu.organism.stress(1)
        self._п = _нормализовать_стиль(type(self), self.milieu, кв)._п

    left = _поле("left", "Left line as a Side.", "Side")
    right = _поле("right", "Right line as a Side.", "Side")
    top = _поле("top", "Top line as a Side.", "Side")
    bottom = _поле("bottom", "Bottom line as a Side.", "Side")
    diagonal = _поле("diagonal", "Diagonal line as a Side.", "Side")
    copy = _копирование("A copy with some fields changed.", "Border")

    def _xml(self, образец):
        у = _сэл(образец, "border")
        for сторона in ("left", "right", "top", "bottom", "diagonal"):
            с = self._п.get(сторона)
            линия = _сэл(образец, сторона)
            if с is not None and с._п.get("style"):
                задать(линия, "style", с._п["style"])
                if с._п.get("color") is not None:
                    добавить(линия, с._п["color"]._xml(образец, "color"))
            добавить(у, линия)
        return у


def _рамка_из_узла(milieu, у):
    п = {}
    for сторона in ("left", "right", "top", "bottom", "diagonal"):
        л = _спервый(у, сторона) or _спервый(у, {"left": "start", "right": "end"}.get(
            сторона, сторона))
        п[сторона] = Side(milieu, style=атр(л, "style"),
                          color=_цвет_из_узла(milieu, _спервый(л, "color"))
                          if л is not None else None)
    return Border(milieu, **п)


@typhon_type
class Alignment(_Значение):
    TYPHON_QUALNAME = "openpyxl.styles.alignment.Alignment"
    TYPHON_DESCRIPTION = (
        ("Cell alignment: horizontal ('left', 'center', 'right', 'justify', 'fill', "
        "'general'), vertical ('top', 'center', 'bottom'), wrap_text, shrink_to_fit, "
        "indent, text_rotation."))
    ПОЛЯ = ("horizontal", "vertical", "wrap_text", "shrink_to_fit", "indent",
            "text_rotation", "wrapText", "shrinkToFit", "textRotation")

    @typhon_constructor
    def _создать(self, horizontal: str = None, vertical: str = None, textRotation: int = None,
                wrapText: bool = None, shrinkToFit: bool = None, indent: int = None,
                text_rotation: int = None, wrap_text: bool = None, shrink_to_fit: bool = None) -> None:
        кв = {к: з for к, з in locals().items() if к != "self" and з is not None}
        self.milieu.organism.stress(1)
        self._п = _нормализовать_стиль(type(self), self.milieu, кв)._п

    horizontal = _поле("horizontal", "Horizontal alignment, or None.")
    vertical = _поле("vertical", "Vertical alignment, or None.")
    wrap_text = _поле("wrap_text", "Wrap long text: True or None.")
    wrapText = _поле("wrap_text", "Same as wrap_text.")
    shrink_to_fit = _поле("shrink_to_fit", "Shrink text to fit: True or None.")
    indent = _поле("indent", "Indent level, a whole number.")
    text_rotation = _поле("text_rotation", "Text rotation in degrees.")
    copy = _копирование("A copy with some fields changed.", "Alignment")

    def _атрибуты(self):
        п = self._п
        а = {}
        for ключ, имя in (("horizontal", "horizontal"), ("vertical", "vertical"),
                          ("text_rotation", "textRotation"), ("indent", "indent")):
            if п.get(ключ):
                а[имя] = str(п[ключ])
        for ключ, имя in (("wrap_text", "wrapText"), ("shrink_to_fit", "shrinkToFit")):
            if п.get(ключ):
                а[имя] = "1"
        return а


def _выравнивание_из_узла(milieu, у):
    if у is None:
        return Alignment(milieu)
    return Alignment(milieu, horizontal=атр(у, "horizontal"), vertical=атр(у, "vertical"),
                     wrap_text=True if атр(у, "wrapText") in ("1", "true") else None,
                     shrink_to_fit=True if атр(у, "shrinkToFit") in ("1", "true") else None,
                     indent=int(атр(у, "indent", "0") or 0),
                     text_rotation=int(атр(у, "textRotation", "0") or 0))


def _нормализовать_стиль(класс, milieu, kwargs):
    """Именованные аргументы конструктора openpyxl → поля значения (синонимы, цвета)."""
    лишнее = set(kwargs) - set(класс.ПОЛЯ)
    if лишнее:
        _не_тот_тип("%s() got an unexpected keyword argument '%s'"
                    % (класс.__name__, sorted(лишнее)[0]))
    п = dict(kwargs)
    синонимы = {"b": "bold", "i": "italic", "u": "underline", "sz": "size",
                "patternType": "fill_type", "fgColor": "start_color", "bgColor": "end_color",
                "border_style": "style", "wrapText": "wrap_text",
                "shrinkToFit": "shrink_to_fit", "textRotation": "text_rotation"}
    for с, о in синонимы.items():
        if с in п:
            п[о] = п.pop(с)
    for ключ in ("color", "start_color", "end_color"):
        if ключ in п:
            п[ключ] = _цвет_арг(milieu, п[ключ], ключ)
    if класс is PatternFill:
        п.setdefault("start_color", Color(milieu))
        п.setdefault("end_color", Color(milieu))
        п.setdefault("fill_type", None)
        if п["fill_type"] is None and (kwargs.get("start_color") or kwargs.get("fgColor")):
            п["fill_type"] = None
    if класс is Font:
        if п.get("underline") is True:
            п["underline"] = "single"
        for к in ("bold", "italic", "strike"):
            п[к] = bool(п.get(к))
    if класс is Border:
        for сторона in ("left", "right", "top", "bottom", "diagonal"):
            if п.get(сторона) is None:
                п[сторона] = Side(milieu, style=None, color=None)
            elif not isinstance(п[сторона], Side):
                _не_тот_тип("Border sides must be Side objects")
    if класс is Side and п.get("style") not in (None, "thin", "medium", "thick", "dashed",
                                                 "dotted", "double", "hair", "mediumDashed",
                                                 "dashDot", "mediumDashDot", "dashDotDot",
                                                 "mediumDashDotDot", "slantDashDot"):
        _отказ("Side style must be one of 'thin', 'medium', 'thick', 'dashed', 'dotted', "
               "'double', 'hair' and the dash-dot variants")
    return класс(milieu, **п)


# ── стили книги (xl/styles.xml) ──

class _СтилиКниги:
    def __init__(self, пакет=None, имя=None):
        self.п = пакет
        self.имя = имя
        self.корень = пакет.корень(имя)

    def _коллекция(self, лок, порядок=("numFmts", "fonts", "fills", "borders",
                                         "cellStyleXfs", "cellXfs", "cellStyles", "dxfs",
                                         "tableStyles", "colors", "extLst")):
        return _спо_порядку(self.корень, лок, list(порядок))

    def _элементы(self, лок, ребёнок):
        к = _спервый(self.корень, лок)
        return _сдети(к, ребёнок) if к is not None else []

    def xf(self, s):
        xfs = self._элементы("cellXfs", "xf")
        return xfs[s] if 0 <= s < len(xfs) else (xfs[0] if xfs else None)

    def формат(self, s):
        xf = self.xf(s)
        ид = int(атр(xf, "numFmtId", "0") or 0)
        if ид in _ВСТРОЕННЫЕ_ФОРМАТЫ:
            return _ВСТРОЕННЫЕ_ФОРМАТЫ[ид]
        for ф in self._элементы("numFmts", "numFmt"):
            if атр(ф, "numFmtId") == str(ид):
                return атр(ф, "formatCode", "General")
        return "General"

    def _найти_или_добавить(self, лок_кол, лок, узел):
        кол = self._коллекция(лок_кол)
        текст = _ooxml.serialize(узел)
        for i, есть in enumerate(_сдети(кол, лок)):
            if _ooxml.serialize(есть) == текст:
                return i
        добавить(кол, узел)
        задать(кол, "count", str(len(_сдети(кол, лок))))
        return len(_сдети(кол, лок)) - 1

    def ид_формата(self, код):
        if код in _ФОРМАТ_В_ИД:
            return _ФОРМАТ_В_ИД[код]
        кол = self._коллекция("numFmts")
        наиб = 163
        for ф in _сдети(кол, "numFmt"):
            if атр(ф, "formatCode") == код:
                return int(атр(ф, "numFmtId"))
            наиб = max(наиб, int(атр(ф, "numFmtId", "0") or 0))
        добавить(кол, _сэл(self.корень, "numFmt", {"numFmtId": str(наиб + 1),
                                                    "formatCode": код}))
        задать(кол, "count", str(len(_сдети(кол, "numFmt"))))
        return наиб + 1

    def с_заменой(self, s, **что):
        """Индекс xf, равного xf `s` с заменой частей (font, fill, border, numFmt, align)."""
        старый = self.xf(s)
        а = {к: з for к, з in (старый.attrs if старый is not None else [])}
        новый = _сэл(self.корень, "xf")
        for к, з in а.items():
            новый.attrs.append((к, з))
        for к in ("numFmtId", "fontId", "fillId", "borderId"):
            if атр(новый, к) is None:
                задать(новый, к, "0")
        if атр(новый, "xfId") is None:
            задать(новый, "xfId", "0")
        выр = _спервый(старый, "alignment") if старый is not None else None
        if "font" in что:
            задать(новый, "fontId", self._найти_или_добавить("fonts", "font",
                                                             что["font"]._xml(self.корень)))
            задать(новый, "applyFont", "1")
        if "fill" in что:
            задать(новый, "fillId", self._найти_или_добавить("fills", "fill",
                                                             что["fill"]._xml(self.корень)))
            задать(новый, "applyFill", "1")
        if "border" in что:
            задать(новый, "borderId", self._найти_или_добавить(
                "borders", "border", что["border"]._xml(self.корень)))
            задать(новый, "applyBorder", "1")
        if "number_format" in что:
            задать(новый, "numFmtId", str(self.ид_формата(что["number_format"])))
            задать(новый, "applyNumberFormat", "1")
        if "alignment" in что:
            а_выр = что["alignment"]._атрибуты()
            выр = _сэл(self.корень, "alignment", а_выр) if а_выр else None
            задать(новый, "applyAlignment", "1" if выр is not None else None)
        if выр is not None:
            копия = _ooxml.parse(_ooxml.serialize(выр), self.п.мост).first_element()
            добавить(новый, копия)
        return self._найти_или_добавить("cellXfs", "xf", новый)

    def часть(self, s, вид, milieu):
        xf = self.xf(s)
        ид = int(атр(xf, {"font": "fontId", "fill": "fillId", "border": "borderId"}[вид],
                     "0") or 0) if xf is not None else 0
        набор = self._элементы(вид + "s", вид)
        узел = набор[ид] if ид < len(набор) else (набор[0] if набор else _сэл(self.корень,
                                                                               вид))
        return {"font": _шрифт_из_узла, "fill": _заливка_из_узла,
                "border": _рамка_из_узла}[вид](milieu, узел)

    def выравнивание(self, s, milieu):
        xf = self.xf(s)
        return _выравнивание_из_узла(milieu, _спервый(xf, "alignment") if xf is not None
                                     else None)


# ── книга ──

_ПУСТОЙ_ЛИСТ = (_ПРОЛОГ + '<worksheet xmlns="%s" xmlns:r="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships"><dimension ref="A1"/><sheetViews>'
                '<sheetView workbookViewId="0"/></sheetViews><sheetFormatPr '
                'defaultRowHeight="15"/><sheetData/><pageMargins left="0.75" right="0.75" '
                'top="1" bottom="1" header="0.5" footer="0.5"/></worksheet>' % _S)


@typhon_type
class Workbook:
    """Книга Excel: пакет либы, xl/workbook.xml, общие строки, стили."""

    TYPHON_QUALNAME = "openpyxl.workbook.workbook.Workbook"
    TYPHON_DESCRIPTION = (
        ("An Excel workbook: openpyxl.Workbook() makes a new one with one sheet 'Sheet', "
        "openpyxl.load_workbook('in.xlsx') opens one. active, sheetnames, worksheets, "
        "create_sheet(), remove(), copy_worksheet(), save(). wb['Name'] is a sheet, del "
        "wb['Name'] removes it, 'Name' in wb checks it, for ws in wb walks the sheets."))

    element = _xml_property(lambda obj: obj, lambda obj: obj._корень())

    def __init__(self, milieu, пакет=None, только_значения=False):
        self.milieu = milieu
        self._typhon_handle = None
        self._пакет = пакет
        self._книга = (пакет.пакет.main_document() if пакет is not None else None) \
            or "xl/workbook.xml"
        self._только_значения = только_значения
        self._листы = {}            # имя части → Worksheet (одна обёртка на лист)
        self._строки = None          # общие строки: (список, словарь, корень, имя части)
        self._стили = None

    @typhon_constructor
    def _создать(self, write_only: bool = False, iso_dates: bool = False) -> None:
        self.milieu.organism.stress(1)
        if write_only or iso_dates:
            _отказ("Workbook supports normal editable workbooks; write_only=True and iso_dates=True are unavailable")
        данные = _заготовка(self.milieu, "xlsx", '<workbook><sheet name="Sheet"></sheet>'
                                                 '</workbook>')
        self._пакет = _Пакет(self.milieu, данные)
        self._книга = self._пакет.пакет.main_document() or "xl/workbook.xml"

    # ── внутреннее ──

    def _живой(self):
        if self._пакет is None:
            _отказ("this workbook has been closed")
        return self._пакет

    def _корень(self):
        return self._живой().корень(self._книга)

    def _узлы_листов(self):
        листы = _спервый(self._корень(), "sheets")
        return _сдети(листы, "sheet") if листы is not None else []

    def _лист_по_узлу(self, узел):
        часть = self._живой().цель(self._книга, атр(узел, "r:id"))
        лист = self._листы.get(часть)
        if лист is None:
            лист = Worksheet(self.milieu, self, часть)
            self._листы[часть] = лист
        return лист

    def _часть_вида(self, вид):
        for rid, тип, _ц, _р in self._живой().отношения(self._книга):
            if тип.endswith("/" + вид):
                return self._живой().цель(self._книга, rid)
        return None

    def _общие_строки(self):
        if self._строки is None:
            имя = self._часть_вида("sharedStrings")
            пакет = self._живой()
            if имя is None or not пакет.есть(имя):
                self._строки = ([], {}, None, None)
            else:
                корень = пакет.корень(имя)
                список = []
                for si in _сдети(корень, "si"):
                    список.append("".join(_текст_узла(т) for т in si.find_all(
                        _префикс(корень) + "t") if т.parent is si or _лок(т.parent) == "r"))
                self._строки = (список, {с: i for i, с in enumerate(список)}, корень, имя)
        return self._строки

    def _строка(self, i):
        список = self._общие_строки()[0]
        return список[i] if 0 <= i < len(список) else ""

    def _индекс_строки(self, текст):
        список, словарь, корень, имя = self._общие_строки()
        if текст in словарь:
            return словарь[текст]
        пакет = self._живой()
        if корень is None:
            имя = "xl/sharedStrings.xml"
            пакет.новая_часть(имя, _ПРОЛОГ + '<sst xmlns="%s" count="0" uniqueCount="0"/>'
                              % _S, _CT_SST)
            пакет.новое_отношение(self._книга, "sharedStrings", _ooxml.part_target(self._книга, имя))
            корень = пакет.корень(имя)
        si = _сэл(корень, "si")
        т = _сэл(корень, "t", {"xml:space": "preserve"} if текст != текст.strip() else None)
        задать_текст(т, текст)
        добавить(si, т)
        добавить(корень, si)
        список.append(текст)
        словарь[текст] = len(список) - 1
        задать(корень, "uniqueCount", str(len(список)))
        задать(корень, "count", str(len(список)))
        self._строки = (список, словарь, корень, имя)
        return словарь[текст]

    def _стили_книги(self):
        if self._стили is None:
            имя = self._часть_вида("styles")
            if имя is None:
                имя = "xl/styles.xml"
                self._живой().новая_часть(
                    имя, _ПРОЛОГ + '<styleSheet xmlns="%s"><fonts count="1"><font>'
                    '<sz val="11"/><name val="Calibri"/></font></fonts><fills count="2">'
                    '<fill><patternFill patternType="none"/></fill><fill><patternFill '
                    'patternType="gray125"/></fill></fills><borders count="1"><border><left/>'
                    '<right/><top/><bottom/><diagonal/></border></borders><cellXfs count="1">'
                    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
                    '</cellXfs></styleSheet>' % _S,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml")
                self._живой().новое_отношение(self._книга, "styles", _ooxml.part_target(self._книга, имя))
            self._стили = _СтилиКниги(self._живой(), имя)
        return self._стили

    def _имя_свободно(self, имя, кроме=None):
        return all(атр(у, "name", "").casefold() != имя.casefold() or у is кроме for у in self._узлы_листов())

    def _проверить_имя(self, имя):
        if not isinstance(имя, str) or not имя:
            _не_тот_тип("sheet title must be a non-empty str")
        if re.search(r"[\\*?:/\[\]]", имя) or len(имя) > 31:
            _отказ("Invalid character found in sheet title, or the title is longer than "
                   "31 characters")

    # ── видимое ──

    @typhon_visible("The active sheet (the first one in a new workbook). Assign a sheet or "
                    "its index to change.")
    @property
    def active(self) -> "Worksheet":
        self.milieu.organism.stress(1)
        узлы = self._узлы_листов()
        if not узлы:
            return None
        вид = self._корень().find_all(_префикс(self._корень()) + "workbookView")
        i = int(атр(вид[0], "activeTab", "0") or 0) if вид else 0
        return self._лист_по_узлу(узлы[min(i, len(узлы) - 1)])

    @active.setter
    def active(self, значение):
        self.milieu.organism.stress(1)
        узлы = self._узлы_листов()
        if isinstance(значение, Worksheet):
            if значение._книга is not self:
                _отказ("the active worksheet must belong to this workbook")
            значение._проверить_лист()
            i = [self._живой().цель(self._книга, атр(у, "r:id")) for у in узлы].index(
                значение._часть)
        elif isinstance(значение, int) and not isinstance(значение, bool):
            i = значение
        else:
            _не_тот_тип("active takes a worksheet or its index")
        if not 0 <= i < len(узлы):
            _отказ("sheet index out of range")
        корень = self._корень()
        виды = _спо_порядку(корень, "bookViews", ["fileVersion", "fileSharing", "workbookPr",
                                                   "workbookProtection", "bookViews",
                                                   "sheets", "functionGroups",
                                                   "externalReferences", "definedNames",
                                                   "calcPr"])
        вид = _спервый(виды, "workbookView") or добавить(виды, _сэл(корень, "workbookView"))
        задать(вид, "activeTab", str(i))

    @typhon_visible("Sheet names in order, as a list of str.")
    @property
    def sheetnames(self) -> list:
        self.milieu.organism.stress(1)
        return [атр(у, "name") for у in self._узлы_листов()]

    @typhon_visible("Sheets in order, as a list of Worksheet.")
    @property
    def worksheets(self) -> list:
        self.milieu.organism.stress(1)
        return [self._лист_по_узлу(у) for у in self._узлы_листов()]

    @typhon_visible("The sheet with this name (older form of wb['Name']).")
    def get_sheet_by_name(self, name: str) -> "Worksheet":
        self.milieu.organism.stress(1)
        for у in self._узлы_листов():
            if атр(у, "name") == name:
                return self._лист_по_узлу(у)
        raise FacadeRefusal("value", "Worksheet does not exist.")

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        if not isinstance(key, str):
            _не_тот_тип("a workbook is indexed by sheet name: wb['Sheet1']")
        return self.get_sheet_by_name(key)

    @typhon_delitem
    def __delitem__(self, key):
        self.milieu.organism.stress(1)
        self.remove(self[key])

    @typhon_contains
    def __contains__(self, key):
        self.milieu.organism.stress(1)
        return key in self.sheetnames

    @typhon_iter
    def _перебор(self):
        """`for ws in wb` — листы по порядку."""
        self.milieu.organism.stress(1)
        return self.worksheets

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible("Position of a sheet in the workbook, from 0.")
    def index(self, worksheet: "Worksheet") -> int:
        self.milieu.organism.stress(1)
        return self.worksheets.index(worksheet)

    @typhon_visible(
        "Add a sheet: create_sheet(title=None, index=None). Without a title it is 'Sheet1', "
        "'Sheet2'…; a taken title gets a number appended. Returns the Worksheet.")
    def create_sheet(self, title: str = None, index: int = None) -> "Worksheet":
        self.milieu.organism.stress(1)
        return self._новый_лист(title, index, _ПУСТОЙ_ЛИСТ)

    def _новый_лист(self, title, index, xml, источник=None):
        if title is None:
            n = 1
            while not self._имя_свободно("Sheet%d" % n):
                n += 1
            title = "Sheet%d" % n
        self._проверить_имя(title)
        if not self._имя_свободно(title):
            n = 1
            while not self._имя_свободно("%s%d" % (title, n)):
                n += 1
            title = "%s%d" % (title, n)
        пакет = self._живой()
        часть = пакет.свободное_имя("xl/worksheets/sheet%d.xml")
        корень = self._корень()
        листы = _спервый(корень, "sheets")
        if листы is None:
            _отказ("workbook has no sheets element")
        существующие = _сдети(листы, "sheet")
        иды = [int(атр(у, "sheetId", "0") or 0) for у in существующие]
        где = None if index is None else max(0, min(int(index), len(существующие)))
        память = пакет.мост.memory_live
        try:
            staged = пакет.пакет.new_fragment()
            staged.add_part(часть, _CT_SHEET, xml)
            if источник is not None:
                _либа(_ooxml.copy_worksheet_links, пакет.пакет, staged, источник, часть, пакет.мост)
            tree = _либа(_ooxml.parse, xml, пакет.мост)
            rid = staged.link_part(self._книга, "worksheet", часть)
            узел = _сэл(корень, "sheet", {"name": title, "sheetId": str(max(иды + [0]) + 1),
                                          "r:id": rid})
            _либа(пакет.пакет.attach_fragment, staged, {часть: tree})
        except Exception:
            пакет.мост.settle(память)
            raise
        добавить(листы, узел, где)
        self._перенести_индексы(существующие)
        return self._лист_по_узлу(узел)

    def _перенести_индексы(self, прежние):
        новые = self._узлы_листов()
        if прежние and not list(self._корень().iter_ns(_S, "workbookView")):
            if новые and новые[0] is not прежние[0]:
                виды = _спо_порядку(self._корень(), "bookViews", ["fileVersion", "fileSharing", "workbookPr",
                                          "workbookProtection", "bookViews", "sheets"])
                добавить(виды, _сэл(виды, "workbookView"))
        _либа(_ooxml.remap_sheet_indices, self._корень(), прежние, новые, self._живой().мост)

    @typhon_visible("Remove a sheet from the workbook: remove(worksheet).")
    def remove(self, worksheet: "Worksheet") -> None:
        self.milieu.organism.stress(1)
        if not isinstance(worksheet, Worksheet) or worksheet._книга is not self:
            _не_тот_тип("remove() takes a worksheet of this workbook")
        worksheet._проверить_лист()
        пакет = self._живой()
        for у in self._узлы_листов():
            if пакет.цель(self._книга, атр(у, "r:id")) == worksheet._часть:
                rid = атр(у, "r:id")
                прежние = self._узлы_листов()
                if not any(n is not у and атр(n, "state", "visible") == "visible" for n in прежние):
                    _отказ("the workbook must keep a visible worksheet")
                _либа(пакет.пакет.remove_part, worksheet._часть, (self._книга, rid))
                убрать(у)
                self._перенести_индексы(прежние)
                self._листы.pop(worksheet._часть, None)
                return

    @typhon_visible("Same as remove(worksheet) (older name).")
    def remove_sheet(self, worksheet: "Worksheet") -> None:
        self.remove(worksheet)

    @typhon_visible("Copy a sheet of this workbook to the end, titled 'Name Copy'. Returns it.")
    def copy_worksheet(self, from_worksheet: "Worksheet") -> "Worksheet":
        self.milieu.organism.stress(1)
        if not isinstance(from_worksheet, Worksheet) or from_worksheet._книга is not self:
            _не_тот_тип("copy_worksheet() takes a worksheet of this workbook")
        from_worksheet._проверить_лист()
        xml = _ooxml.serialize(from_worksheet._дерево())
        return self._новый_лист(from_worksheet.title + " Copy", None, xml, from_worksheet._часть)

    @typhon_visible("Move a sheet by offset positions: move_sheet(sheet, offset=-1).")
    def move_sheet(self, sheet: object, offset: int = 0) -> None:
        self.milieu.organism.stress(1)
        if isinstance(sheet, str):
            sheet = self.get_sheet_by_name(sheet)
        if not isinstance(sheet, Worksheet) or sheet._книга is not self:
            _не_тот_тип("move_sheet takes a worksheet of this workbook")
        sheet._проверить_лист()
        узлы = self._узлы_листов()
        пакет = self._живой()
        for у in узлы:
            if пакет.цель(self._книга, атр(у, "r:id")) == sheet._часть:
                листы = у.parent
                убрать(у)
                элементы = [д for д in листы.children if д.kind == _ЭЛ]
                поз = узлы.index(у) + int(offset)
                поз = max(0, min(поз, len(элементы)))
                if поз < len(элементы):
                    добавить(листы, у, листы.children.index(элементы[поз]))
                else:
                    добавить(листы, у)
                self._перенести_индексы(узлы)
                return

    @typhon_visible("Document properties: creator, title, subject, description, keywords, "
                    "category, lastModifiedBy, created, modified.")
    @property
    def properties(self) -> "CoreProperties":
        self.milieu.organism.stress(1)
        return CoreProperties(self.milieu, self._живой())

    @typhon_visible("Save the workbook to an .xlsx file: save('out.xlsx').")
    def save(self, filename: object) -> None:
        self.milieu.organism.stress(1)
        for лист in self._листы.values():
            лист._перед_записью()
        _записать(self.milieu, filename, self._живой().в_байты())

    @typhon_visible(
        "Free the memory held by this workbook. Optional: everything is freed when the "
        "script ends. The workbook cannot be used afterwards.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        if self._пакет is not None:
            self._пакет.закрыть()
            self._пакет = None


# ── лист ──

@typhon_type
class Worksheet:
    """Лист: дерево части worksheet и указатель ячеек (r, c) → узел c."""

    TYPHON_QUALNAME = "openpyxl.worksheet.worksheet.Worksheet"
    TYPHON_DESCRIPTION = (
        ("A worksheet: title, cell(row, column, value=None), append(row), iter_rows(), "
        "iter_cols(), rows, columns, values, max_row, max_column, merge_cells(), "
        "column_dimensions['A'].width, row_dimensions[1].height, freeze_panes, "
        "auto_filter.ref, insert_rows()/delete_rows(). ws['A1'] is a Cell (ws['A1'] = 5 "
        "sets its value), ws['A1:C3'] the rows of a block, ws['A'] a column, ws[1] a row; "
        "for row in ws walks the rows."))

    element = _xml_property(lambda obj: obj._книга, lambda obj: obj._корень(), sheet_of=lambda obj: obj)

    def __init__(self, milieu, книга=None, часть=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._книга = книга
        self._часть = часть
        self._pending_formulas = set()
        self._xml_grid_changed = False
        self._ряды = None             # r → узел row
        self._ячейки = None           # (r, c) → узел c
        self._обёртки = {}            # (r, c) → Cell

    @typhon_repr
    def __repr__(self):
        self.milieu.organism.stress(1)
        return '<Worksheet "%s">' % self.title

    @typhon_str
    def __str__(self):
        return self.__repr__()

    # ── внутреннее ──

    def _дерево(self):
        self._проверить_лист()
        return self._книга._живой().дерево(self._часть)

    def _корень(self):
        return self._дерево().first_element()

    @typhon_visible("Documents extension. Native shapes and connectors on this worksheet.")
    @property
    def drawing_shapes(self) -> "DrawingShapes":
        self.milieu.organism.stress(1)
        self._проверить_лист()
        return DrawingShapes(self.milieu, self._книга, sheet=self)

    def _данные(self):
        return _спо_порядку(self._корень(), "sheetData", _ПОРЯДОК_ЛИСТА)

    def _сбросить(self):
        self._xml_grid_changed = True
        self._ряды = None
        self._ячейки = None
        self._обёртки = {}

    def _проверить_лист(self):
        self._книга._живой()
        if self._книга._листы.get(self._часть) is not self:
            _отказ("this worksheet no longer belongs to the workbook")

    def _указатель(self):
        self._проверить_лист()
        if self._ячейки is None:
            ряды, ячейки = {}, {}
            след = 1
            data = _спервый(self._корень(), "sheetData")
            for ряд in _сдети(data, "row") if data is not None else ():
                r = int(атр(ряд, "r", str(след)) or след)
                след = r + 1
                ряды[r] = ряд
                кол = 1
                for c in _сдети(ряд, "c"):
                    адрес = атр(c, "r")
                    if адрес:
                        _r, кол = _разобрать_адрес(адрес)
                    ячейки[(r, кол)] = c
                    кол += 1
            self._ряды, self._ячейки = ряды, ячейки
            число = len(ячейки)
            self.milieu.organism.stress(число)
        return self._ряды, self._ячейки

    def _узел(self, r, c, создать):
        ряды, ячейки = self._указатель()
        у = ячейки.get((r, c))
        if у is not None or not создать:
            return у
        данные = self._данные()
        ряд = ряды.get(r)
        if ряд is None:
            ряд = _сэл(данные, "row", {"r": str(r)})
            после = [k for k in ряды if k > r]
            if после:
                добавить(данные, ряд, данные.children.index(ряды[min(после)]))
            else:
                добавить(данные, ряд)
            ряды[r] = ряд
        задать(ряд, "spans", None)
        у = _сэл(данные, "c", {"r": "%s%d" % (_буквы(c), r)})
        правее = [(k, n) for (rr, k), n in ячейки.items() if rr == r and k > c]
        if правее:
            добавить(ряд, у, ряд.children.index(min(правее)[1]))
        else:
            добавить(ряд, у)
        ячейки[(r, c)] = у
        self._xml_grid_changed = True
        return у

    def _ячейка(self, r, c):
        к = self._обёртки.get((r, c))
        if к is None:
            к = Cell(self.milieu, self, r, c)
            self._обёртки[(r, c)] = к
        return к

    def _границы(self):
        _р, ячейки = self._указатель()
        if not ячейки:
            return 1, 1, 1, 1
        rs = [r for r, _ in ячейки]
        cs = [c for _, c in ячейки]
        return min(rs), min(cs), max(rs), max(cs)

    def _значение(self, r, c):
        у = self._указатель()[1].get((r, c))
        return None if у is None else _значение_ячейки(self, у, r, c)

    def _общая_формула(self, si):
        for (r, c), у in self._указатель()[1].items():
            f = _спервый(у, "f")
            if f is not None and атр(f, "t") == "shared" and атр(f, "si") == si and \
                    _текст_узла(f):
                return _текст_узла(f), r, c
        return None

    def _formula_changed(self, formula):
        cell = formula.parent
        if cell is not None and cell.matches(_S, "c"):
            self.milieu.organism.stress(len(cell.children) + 1)
            _очистить_значение(cell, сохранить_формулу=True)
            self._pending_formulas.add(formula)

    def _перед_записью(self):
        for formula in self._pending_formulas:
            self.milieu.organism.stress(1)
            cell = formula.parent
            if (cell is not None and cell.matches(_S, "c") and formula in cell.children
                    and cell.parent is not None and cell.parent.matches(_S, "row")
                    and cell in cell.parent.children and cell.parent.parent is _спервый(self._корень(), "sheetData")):
                _либа(_ooxml.check_cell_formula, "=" + _текст_узла(formula), атр(cell, "r", "cell"))
        self._pending_formulas.clear()
        if not self._xml_grid_changed:
            return
        self._указатель()
        r1, c1, r2, c2 = self._границы()
        ссылка = "%s%d" % (_буквы(c1), r1) if (r1, c1) == (r2, c2) else \
            "%s%d:%s%d" % (_буквы(c1), r1, _буквы(c2), r2)
        задать(_спо_порядку(self._корень(), "dimension", _ПОРЯДОК_ЛИСТА), "ref", ссылка)
        self._xml_grid_changed = False

    def _int(self, значение, что):
        if isinstance(значение, bool) or not isinstance(значение, int):
            _не_тот_тип("%s must be an int" % что)
        return значение

    # ── видимое ──

    @typhon_visible("Sheet title. Assignable (31 characters at most, no []:*?/\\).")
    @property
    def title(self) -> str:
        self._проверить_лист()
        self.milieu.organism.stress(1)
        for у in self._книга._узлы_листов():
            if self._книга._живой().цель(self._книга._книга, атр(у, "r:id")) == self._часть:
                return атр(у, "name")
        return ""

    @title.setter
    def title(self, значение):
        self._проверить_лист()
        self.milieu.organism.stress(1)
        self._книга._проверить_имя(значение)
        for у in self._книга._узлы_листов():
            if self._книга._живой().цель(self._книга._книга, атр(у, "r:id")) == self._часть:
                if not self._книга._имя_свободно(значение, у):
                    _отказ("a sheet with this title already exists")
                задать(у, "name", значение)

    @typhon_visible(
        "The cell at row and column, counting from 1: cell(row, column, value=None). With a "
        "value, sets it. Returns the Cell.")
    def cell(self, row: int, column: int, value: object = None) -> "Cell":
        self._проверить_лист()
        self.milieu.organism.stress(1)
        r = self._int(row, "row")
        c = self._int(column, "column")
        if r < 1 or c < 1:
            _отказ("Row or column values must be at least 1")
        к = self._ячейка(r, c)
        if value is not None:
            к.value = value
        return к

    def _блок(self, r1, c1, r2, c2):
        return tuple(tuple(self.cell(r, c) for c in range(c1, c2 + 1))
                     for r in range(r1, r2 + 1))

    def _по_ключу(self, ключ):
        """ws['A1'] → Cell; ws['A1:C3'] → строки; ws['A'] / ws['A:C'] → столбцы;
        ws[1] / ws['1:3'] → строки — как у openpyxl."""
        if isinstance(ключ, slice):
            if not isinstance(ключ.start, str) or not isinstance(ключ.stop, str) \
                    or ключ.step is not None:
                _не_тот_тип("a range of cells is written ws['A1':'C3'] or ws['A1:C3']")
            ключ = ключ.start + ":" + ключ.stop
        if isinstance(ключ, int) and not isinstance(ключ, bool):
            r = self._int(ключ, "row")
            if r < 1:
                _отказ("Row or column values must be at least 1")
            _r1, c1, _r2, c2 = self._границы()
            return tuple(self.cell(r, c) for c in range(1, c2 + 1))
        if not isinstance(ключ, str):
            _не_тот_тип("a worksheet is indexed by an address such as 'A1', a range "
                        "'A1:C3', a column 'A' or a row number")
        ключ = ключ.replace("$", "").upper()
        части = ключ.split(":")
        if len(части) > 2 or not all(части):
            _отказ("Invalid cell coordinates: a cell is written like 'A1', a range like "
                   "'A1:C3'")
        if all(ч.isalpha() for ч in части):                       # столбцы
            c1 = _номер_колонки(части[0])
            c2 = _номер_колонки(части[-1])
            _r1, _c1, r2, _c2 = self._границы()
            столбцы = tuple(tuple(self.cell(r, c) for r in range(1, r2 + 1))
                            for c in range(min(c1, c2), max(c1, c2) + 1))
            return столбцы[0] if len(части) == 1 else столбцы
        if all(ч.isdigit() for ч in части):                       # строки
            if len(части) == 1:
                return self._по_ключу(int(части[0]))
            r1, r2 = sorted((int(части[0]), int(части[1])))
            _r1, _c1, _r2, c2 = self._границы()
            return self._блок(r1, 1, r2, c2)
        if len(части) == 1:
            r, c = _разобрать_адрес(части[0])
            return self.cell(r, c)
        r1, c1, r2, c2 = _диапазон(ключ)
        return self._блок(r1, c1, r2, c2)

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        return self._по_ключу(key)

    @typhon_setitem
    def __setitem__(self, key, value):
        self.milieu.organism.stress(1)
        if not isinstance(key, str):
            _не_тот_тип("a value is put into one cell: ws['A1'] = value")
        r, c = _разобрать_адрес(key.replace("$", ""))
        self.cell(r, c).value = value

    @typhon_iter
    def _перебор(self):
        """`for row in ws` — строки ячеек от A1 до последней занятой, как у openpyxl."""
        self.milieu.organism.stress(1)
        return self.iter_rows()

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible(
        "Add a row after the last used row: append([v1, v2, ...]) or append({'A': v, 3: v}).")
    def append(self, iterable: object) -> None:
        self.milieu.organism.stress(1)
        _р, ячейки = self._указатель()
        r = (max(r for r, _ in ячейки) + 1) if ячейки else 1
        if isinstance(iterable, dict):
            пары = []
            for к, в in iterable.items():
                c = _номер_колонки(к) if isinstance(к, str) else self._int(к, "column")
                пары.append((c, в))
        elif isinstance(iterable, (list, tuple)):
            пары = list(enumerate(iterable, 1))
        else:
            _не_тот_тип("Value must be a list, tuple, range or generator, or a dict")
        число = len(пары)
        self.milieu.organism.stress(число)
        cells = [(self.cell(r, c), value) for c, value in пары]
        for cell, value in cells:
            cell._check_value(value)
        for cell, value in cells:
            cell._write_value(value)

    def _range_iterator(self, min_row, max_row, min_col, max_col, columns, values_only):
        self.milieu.organism.stress(1)
        if all(value is None for value in (min_row, max_row, min_col, max_col)):
            if not self._указатель()[1]:
                return WorksheetIterator(self.milieu, self)
        if max_row is None or max_col is None:
            _, _, last_row, last_col = self._границы()
            max_row = last_row if max_row is None else max_row
            max_col = last_col if max_col is None else max_col
        min_row = 1 if min_row is None else min_row
        min_col = 1 if min_col is None else min_col
        for value, name in ((min_row, "min_row"), (max_row, "max_row"), (min_col, "min_col"), (max_col, "max_col")):
            self._int(value, name)
            self.milieu.organism.stress_magnitude(abs(value), БИТ_ДЛИНЫ)
            if value < 1:
                _отказ("%s must be at least 1" % name)
        rows = range(min_row, max_row + 1)
        cols = range(min_col, max_col + 1)
        return WorksheetIterator(self.milieu, self, rows, cols, columns, values_only)

    @typhon_visible("Iterate over rows as tuples. values_only=True yields tuples of values.")
    def iter_rows(self, min_row: int = None, max_row: int = None, min_col: int = None,
                  max_col: int = None, values_only: bool = False) -> "WorksheetIterator":
        return self._range_iterator(min_row, max_row, min_col, max_col, False, values_only)

    @typhon_visible("Iterate over columns as tuples. values_only=True yields tuples of values.")
    def iter_cols(self, min_col: int = None, max_col: int = None, min_row: int = None,
                  max_row: int = None, values_only: bool = False) -> "WorksheetIterator":
        return self._range_iterator(min_row, max_row, min_col, max_col, True, values_only)

    @typhon_visible("Iterate over worksheet rows, one tuple of cells at a time.")
    @property
    def rows(self) -> "WorksheetIterator":
        return self.iter_rows()

    @typhon_visible("Iterate over worksheet columns, one tuple of cells at a time.")
    @property
    def columns(self) -> "WorksheetIterator":
        return self.iter_cols()

    @typhon_visible("Iterate over tuples of values in row order.")
    @property
    def values(self) -> "WorksheetIterator":
        return self.iter_rows(values_only=True)

    @typhon_visible("Last used row number (1 for an empty sheet).")
    @property
    def max_row(self) -> int:
        self.milieu.organism.stress(1)
        return self._границы()[2]

    @typhon_visible("Last used column number (1 for an empty sheet).")
    @property
    def max_column(self) -> int:
        self.milieu.organism.stress(1)
        return self._границы()[3]

    @typhon_visible("First used row number.")
    @property
    def min_row(self) -> int:
        self.milieu.organism.stress(1)
        return self._границы()[0]

    @typhon_visible("First used column number.")
    @property
    def min_column(self) -> int:
        self.milieu.organism.stress(1)
        return self._границы()[1]

    @typhon_visible("Used range such as 'A1:C4'.")
    @property
    def dimensions(self) -> str:
        self.milieu.organism.stress(1)
        r1, c1, r2, c2 = self._границы()
        return "%s%d:%s%d" % (_буквы(c1), r1, _буквы(c2), r2)

    @typhon_visible("Workbook of this sheet.")
    @property
    def parent(self) -> "Workbook":
        self.milieu.organism.stress(1)
        return self._книга

    # объединение

    def _объединения(self, создать=False):
        к = _спервый(self._корень(), "mergeCells")
        if к is None and создать:
            к = _спо_порядку(self._корень(), "mergeCells", _ПОРЯДОК_ЛИСТА)
        return к

    def _диапазон_арг(self, range_string, start_row, start_column, end_row, end_column):
        if range_string is not None:
            return _диапазон(range_string)
        if None in (start_row, start_column, end_row, end_column):
            _не_тот_тип("give range_string='A1:B2' or all of start_row, start_column, "
                        "end_row, end_column")
        return start_row, start_column, end_row, end_column

    @typhon_visible(
        "Merge a block: merge_cells('A1:C1') or merge_cells(start_row=1, start_column=1, "
        "end_row=1, end_column=3). Only the top-left cell keeps its value.")
    def merge_cells(self, range_string: str = None, start_row: int = None,
                    start_column: int = None, end_row: int = None,
                    end_column: int = None) -> None:
        self.milieu.organism.stress(1)
        r1, c1, r2, c2 = self._диапазон_арг(range_string, start_row, start_column, end_row,
                                             end_column)
        ссылка = "%s%d:%s%d" % (_буквы(c1), r1, _буквы(c2), r2)
        к = self._объединения(True)
        if all(атр(м, "ref") != ссылка for м in _сдети(к, "mergeCell")):
            добавить(к, _сэл(к, "mergeCell", {"ref": ссылка}))
        задать(к, "count", str(len(_сдети(к, "mergeCell"))))
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                if (r, c) != (r1, c1):
                    у = self._узел(r, c, True)
                    _очистить_значение(у)

    @typhon_visible("Undo a merge: unmerge_cells('A1:C1') or by start/end row and column.")
    def unmerge_cells(self, range_string: str = None, start_row: int = None,
                      start_column: int = None, end_row: int = None,
                      end_column: int = None) -> None:
        self.milieu.organism.stress(1)
        r1, c1, r2, c2 = self._диапазон_арг(range_string, start_row, start_column, end_row,
                                             end_column)
        ссылка = "%s%d:%s%d" % (_буквы(c1), r1, _буквы(c2), r2)
        к = self._объединения()
        найдено = [м for м in (_сдети(к, "mergeCell") if к is not None else [])
                   if атр(м, "ref") == ссылка]
        if not найдено:
            _отказ("Cell range is not merged")
        for м in найдено:
            убрать(м)
        if not _сдети(к, "mergeCell"):
            убрать(к)
        else:
            задать(к, "count", str(len(_сдети(к, "mergeCell"))))

    @typhon_visible("Merged ranges: merged_cells.ranges is a list of strings like 'A1:C1'.")
    @property
    def merged_cells(self) -> "MultiCellRange":
        self.milieu.organism.stress(1)
        к = self._объединения()
        return MultiCellRange(self.milieu, [атр(м, "ref") for м in _сдети(к, "mergeCell")]
                           if к is not None else [])

    # размеры колонок и строк

    @typhon_visible("Column widths by letter: column_dimensions['A'].width = 20.")
    @property
    def column_dimensions(self) -> "DimensionHolder":
        self.milieu.organism.stress(1)
        return DimensionHolder(self.milieu, self, True)

    @typhon_visible("Row heights by number: row_dimensions[1].height = 30.")
    @property
    def row_dimensions(self) -> "DimensionHolder":
        self.milieu.organism.stress(1)
        return DimensionHolder(self.milieu, self, False)

    # закрепление, фильтр, вид

    def _вид_листа(self):
        виды = _спо_порядку(self._корень(), "sheetViews", _ПОРЯДОК_ЛИСТА)
        вид = _спервый(виды, "sheetView")
        if вид is None:
            вид = добавить(виды, _сэл(виды, "sheetView", {"workbookViewId": "0"}))
        return вид

    @typhon_visible(
        "Frozen panes as the top-left unfrozen cell such as 'A2' (freezes row 1), or None. "
        "Assign a coordinate, a Cell, or None to unfreeze.")
    @property
    def freeze_panes(self) -> str | None:
        self.milieu.organism.stress(1)
        панель = _спервый(self._вид_листа(), "pane")
        if панель is None or атр(панель, "state") not in ("frozen", "frozenSplit"):
            return None
        return атр(панель, "topLeftCell")

    @freeze_panes.setter
    def freeze_panes(self, значение):
        self.milieu.organism.stress(1)
        вид = self._вид_листа()
        for д in _сдети(вид, "pane") + _сдети(вид, "selection"):
            убрать(д)
        if isinstance(значение, Cell):
            значение = значение.coordinate
        if значение in (None, "A1"):
            return
        r, c = _разобрать_адрес(значение)
        а = {}
        if c > 1:
            а["xSplit"] = str(c - 1)
        if r > 1:
            а["ySplit"] = str(r - 1)
        а["topLeftCell"] = значение
        а["activePane"] = "bottomRight" if r > 1 and c > 1 else (
            "bottomLeft" if r > 1 else "topRight")
        а["state"] = "frozen"
        добавить(вид, _сэл(вид, "pane", а), 0)

    @typhon_visible("Autofilter of the sheet: auto_filter.ref = 'A1:D20' turns it on.")
    @property
    def auto_filter(self) -> "AutoFilter":
        self.milieu.organism.stress(1)
        return AutoFilter(self.milieu, self)

    @typhon_visible("Sheet properties: sheet_properties.tabColor = '1072BA'.")
    @property
    def sheet_properties(self) -> "SheetProperties":
        self.milieu.organism.stress(1)
        return SheetProperties(self.milieu, self)

    @typhon_visible("Sheet view: sheet_view.showGridLines, sheet_view.zoomScale.")
    @property
    def sheet_view(self) -> "SheetView":
        self.milieu.organism.stress(1)
        return SheetView(self.milieu, self)

    # вставка и удаление строк и колонок

    def _сдвиг(self, ось, с, на):
        """Сдвинуть строки (ось 0) или колонки (ось 1) от позиции `с` на `на`; удалённые
        (оказавшиеся левее/выше `с` при отрицательном сдвиге) — убрать. Формулы и
        объединения, как у openpyxl, не правятся."""
        if с < 1:
            _отказ("the starting row or column must be positive")
        if not на:
            return
        корень = self._корень()
        for tag in ("mergeCell", "tablePart", "drawing", "f", "hyperlink", "dataValidation",
                    "conditionalFormatting", "autoFilter"):
            node = next(корень.iter_ns(_S, tag), None)
            if node is not None:
                _отказ("cannot shift cells on sheet %s with %s %s" %
                       (self.title, tag, node.get("ref", node.get("sqref", ""))))
        ряды, ячейки = self._указатель()
        for ряд in _сдети(self._данные(), "row"):
            r = int(атр(ряд, "r"))
            if ось == 0:
                if на < 0 and с <= r < с - на:
                    убрать(ряд)
                    continue
                if r >= с:
                    задать(ряд, "r", str(r + на))
            for c_у in _сдети(ряд, "c"):
                rr, cc = _разобрать_адрес(атр(c_у, "r"))
                if ось == 0 and rr >= с:
                    rr += на
                if ось == 1:
                    if на < 0 and с <= cc < с - на:
                        убрать(c_у)
                        continue
                    if cc >= с:
                        cc += на
                задать(c_у, "r", "%s%d" % (_буквы(cc), rr))
            задать(ряд, "spans", None)
        self._сбросить()

    @typhon_visible("Insert empty rows before row idx: insert_rows(idx, amount=1).")
    def insert_rows(self, idx: int, amount: int = 1) -> None:
        self.milieu.organism.stress(1)
        self._сдвиг(0, self._int(idx, "idx"), self._int(amount, "amount"))

    @typhon_visible("Delete rows starting at idx: delete_rows(idx, amount=1).")
    def delete_rows(self, idx: int, amount: int = 1) -> None:
        self.milieu.organism.stress(1)
        self._сдвиг(0, self._int(idx, "idx"), -self._int(amount, "amount"))

    @typhon_visible("Insert empty columns before column idx: insert_cols(idx, amount=1).")
    def insert_cols(self, idx: int, amount: int = 1) -> None:
        self.milieu.organism.stress(1)
        self._сдвиг(1, self._int(idx, "idx"), self._int(amount, "amount"))

    @typhon_visible("Delete columns starting at idx: delete_cols(idx, amount=1).")
    def delete_cols(self, idx: int, amount: int = 1) -> None:
        self.milieu.organism.stress(1)
        self._сдвиг(1, self._int(idx, "idx"), -self._int(amount, "amount"))


def _очистить_значение(у, *, сохранить_формулу=False):
    for д in _сдети(у):
        if д.matches(_S, "v") or д.matches(_S, "is") or (not сохранить_формулу and д.matches(_S, "f")):
            убрать(д)
    задать(у, "t", None)


def _значение_ячейки(лист, у, r, c):
    книга = лист._книга
    t = атр(у, "t", "n")
    f = _спервый(у, "f")
    v = _спервый(у, "v")
    if f is not None and not книга._только_значения:
        текст = _текст_узла(f)
        if not текст and атр(f, "t") == "shared":
            мастер = лист._общая_формула(атр(f, "si"))
            if мастер is not None:
                текст = _сдвинуть_формулу(мастер[0], r - мастер[1], c - мастер[2])
        if текст or атр(f, "t") != "shared":
            return "=" + текст
    if t == "inlineStr":
        is_ = _спервый(у, "is")
        текст = "".join(_текст_узла(т) for т in is_.find_all(_префикс(у) + "t")) \
            if is_ is not None else ""
        return текст or None
    if v is None:
        return None
    текст = _текст_узла(v)
    if not текст and t not in ("str", "inlineStr"):
        return None
    if t == "s":
        try:
            return книга._строка(int(текст))
        except ValueError:
            return None
    if t in ("str", "e"):
        return текст
    if t == "b":
        return текст.strip() in ("1", "true")
    if t == "d":
        try:
            return _dt.datetime.fromisoformat(текст)
        except ValueError:
            return текст
    число = _число_из_текста(текст)
    s = int(атр(у, "s", "0") or 0)
    if s and isinstance(число, (int, float)):
        код = книга._стили_книги().формат(s)
        if _формат_даты(код):
            try:
                return _в_дату(число, код)
            except (OverflowError, ValueError):
                return число
    return число


@typhon_type
class WorksheetIterator:
    TYPHON_DESCRIPTION = "A single-pass iterator yielding one worksheet row or column at a time."

    def __init__(self, milieu, sheet=None, rows=(), cols=(), columns=False, values_only=False):
        self.milieu = milieu
        self._typhon_handle = None
        self._sheet = sheet
        self._values_only = values_only
        self._columns = columns
        self._major = iter(cols if columns else rows)
        self._minor = rows if columns else cols

    @typhon_iter
    def __iter__(self):
        self.milieu.organism.stress(1)
        return self

    @typhon_next
    def _next(self):
        self.milieu.organism.stress(1)
        index = next(self._major, None)
        if index is None:
            return STOP
        self._sheet._проверить_лист()
        self.milieu.organism.stress(len(self._minor))
        read = self._sheet._значение if self._values_only else self._sheet.cell
        if self._columns:
            return tuple(read(row, index) for row in self._minor)
        return tuple(read(index, col) for col in self._minor)


@typhon_type
class Cell:
    """Ячейка листа: координата и доступ к узлу c."""

    TYPHON_QUALNAME = "openpyxl.cell.cell.Cell"
    TYPHON_DESCRIPTION = (
        ("A cell: value (number, text, bool, date or a formula as '=SUM(A1:A3)'), "
        "coordinate, row, column, column_letter, font, fill, border, alignment, "
        "number_format, hyperlink, offset(). Styles are immutable objects from "
        "openpyxl.styles: assign a new one."))

    element = _xml_property(lambda obj: obj._лист._книга, lambda obj: obj._у(False),
                            sheet_of=lambda obj: obj._лист)

    def __init__(self, milieu, лист=None, r=None, c=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._лист = лист
        self._r = r
        self._c = c

    def _проверить(self):
        self._лист._проверить_лист()
        if self._лист._обёртки.get((self._r, self._c)) is not self:
            _отказ("this cell reference expired after a structural edit; obtain the cell from the worksheet again")

    def _у(self, создать=True):
        self._проверить()
        return self._лист._узел(self._r, self._c, создать)

    @typhon_visible("office_xml::Create the worksheet cell if absent and return its live XML element. Reading cell.element returns None for an absent cell.")
    def ensure_element(self) -> "OfficeXmlElement":
        self.milieu.organism.stress(1)
        return OfficeXmlElement(self.milieu, self._у(), _XmlOwner(self.milieu, self._лист._книга, self._лист))

    @typhon_repr
    def __repr__(self):
        self.milieu.organism.stress(1)
        return "<Cell %r.%s%d>" % (self._лист.title, _буквы(self._c), self._r)

    @typhon_str
    def __str__(self):
        return self.__repr__()

    def _s(self):
        у = self._у(False)
        return int(атр(у, "s", "0") or 0) if у is not None else 0

    def _стили(self):
        return self._лист._книга._стили_книги()

    def _сменить(self, **что):
        у = self._у()
        s = self._стили().с_заменой(self._s(), **что)
        задать(у, "s", str(s) if s else None)

    @typhon_visible("Cell value. Assign a number, text, bool, date or '=FORMULA'; None "
                    "clears it.")
    @property
    def value(self) -> int | float | str | bool | datetime | date | time | None:
        self.milieu.organism.stress(1)
        self._проверить()
        return self._лист._значение(self._r, self._c)

    @value.setter
    def value(self, значение):
        self._check_value(значение)
        self._write_value(значение)

    def _check_value(self, значение):
        self.milieu.organism.stress(1)
        if значение is not None and not isinstance(значение, (bool, int, float, str, _dt.date, _dt.time)):
            _отказ("Cannot convert this value to Excel: use numbers, text, bool, dates or None")
        if isinstance(значение, float) and not (-float("inf") < значение < float("inf")):
            _отказ("Cannot convert an infinite or NaN number to Excel")
        if isinstance(значение, str) and not значение.startswith("=") and len(значение) > 32767:
            _отказ("A cell holds at most 32,767 characters")
        if isinstance(значение, str) and len(значение) > 1 and значение.startswith("="):
            _оплатить_текст(self.milieu.organism, значение)
            _либа(_ooxml.check_cell_formula, значение, self.coordinate)

    def _write_value(self, значение):
        if isinstance(значение, str) and not (len(значение) > 1 and значение.startswith("=")):
            self.set_text(значение)
            return
        у = self._у()
        _очистить_значение(у)
        if значение is None:
            return
        if isinstance(значение, bool):
            задать(у, "t", "b")
            v = добавить(у, _сэл(у, "v"))
            задать_текст(v, "1" if значение else "0")
        elif isinstance(значение, (int, float)):
            v = добавить(у, _сэл(у, "v"))
            задать_текст(v, repr(значение) if isinstance(значение, float) else str(значение))
        elif isinstance(значение, (_dt.datetime, _dt.date, _dt.time)):
            v = добавить(у, _сэл(у, "v"))
            задать_текст(v, repr(_из_даты(значение)))
            if self._стили().формат(self._s()) == "General":
                код = ("yyyy-mm-dd h:mm:ss" if isinstance(значение, _dt.datetime) else
                       "yyyy-mm-dd" if isinstance(значение, _dt.date) else "h:mm:ss")
                self._сменить(number_format=код)
        elif isinstance(значение, str):
            f = добавить(у, _сэл(у, "f"))
            задать_текст(f, значение[1:])

    @typhon_visible("Store literal text, including a leading equals sign, in this cell.")
    def set_text(self, text: str) -> None:
        _оплатить_текст(self.milieu.organism, text)
        if len(text) > 32767:
            _отказ("A cell holds at most 32,767 characters")
        self._проверить()
        index = self._лист._книга._индекс_строки(text)
        cell = self._у()
        _очистить_значение(cell)
        задать(cell, "t", "s")
        задать_текст(добавить(cell, _сэл(cell, "v")), str(index))

    @typhon_visible("Address such as 'B3'.")
    @property
    def coordinate(self) -> str:
        self.milieu.organism.stress(1)
        return "%s%d" % (_буквы(self._c), self._r)

    @typhon_visible("Row number, from 1.")
    @property
    def row(self) -> int:
        self.milieu.organism.stress(1)
        return self._r

    @typhon_visible("Column number, from 1.")
    @property
    def column(self) -> int:
        self.milieu.organism.stress(1)
        return self._c

    @typhon_visible("Column letter such as 'B'.")
    @property
    def column_letter(self) -> str:
        self.milieu.organism.stress(1)
        return _буквы(self._c)

    @typhon_visible("Kind of value: 'n' number, 's' text, 'f' formula, 'b' bool, 'd' date, "
                    "'e' error.")
    @property
    def data_type(self) -> str:
        self.milieu.organism.stress(1)
        self._проверить()
        з = self._лист._значение(self._r, self._c)
        if isinstance(з, str) and з.startswith("="):
            return "f"
        if isinstance(з, bool):
            return "b"
        if isinstance(з, (_dt.datetime, _dt.date, _dt.time)):
            return "d"
        if isinstance(з, str):
            у = self._у(False)
            return "e" if у is not None and атр(у, "t") == "e" else "s"
        return "n"

    @typhon_visible("Whether the value is shown as a date or time.")
    @property
    def is_date(self) -> bool:
        self.milieu.organism.stress(1)
        return self.data_type == "d"

    @typhon_visible("Worksheet of this cell.")
    @property
    def parent(self) -> "Worksheet":
        self.milieu.organism.stress(1)
        return self._лист

    @typhon_visible("The cell shifted by row and column: offset(row=0, column=0).")
    def offset(self, row: int = 0, column: int = 0) -> "Cell":
        self.milieu.organism.stress(1)
        return self._лист.cell(self._r + row, self._c + column)

    @typhon_visible("Font as a Font; assign openpyxl.styles.Font(...) to change.")
    @property
    def font(self) -> "Font":
        self.milieu.organism.stress(1)
        return self._стили().часть(self._s(), "font", self.milieu)

    @font.setter
    def font(self, значение):
        self.milieu.organism.stress(1)
        if not isinstance(значение, Font):
            _не_тот_тип("font must be an openpyxl.styles.Font")
        self._сменить(font=значение)

    @typhon_visible("Fill as a PatternFill; assign PatternFill(...) to change.")
    @property
    def fill(self) -> "PatternFill":
        self.milieu.organism.stress(1)
        return self._стили().часть(self._s(), "fill", self.milieu)

    @fill.setter
    def fill(self, значение):
        self.milieu.organism.stress(1)
        if not isinstance(значение, PatternFill):
            _не_тот_тип("fill must be an openpyxl.styles.PatternFill")
        self._сменить(fill=значение)

    @typhon_visible("Borders as a Border; assign Border(left=Side(style='thin'), ...).")
    @property
    def border(self) -> "Border":
        self.milieu.organism.stress(1)
        return self._стили().часть(self._s(), "border", self.milieu)

    @border.setter
    def border(self, значение):
        self.milieu.organism.stress(1)
        if not isinstance(значение, Border):
            _не_тот_тип("border must be an openpyxl.styles.Border")
        self._сменить(border=значение)

    @typhon_visible("Alignment as an Alignment; assign Alignment(...) to change.")
    @property
    def alignment(self) -> "Alignment":
        self.milieu.organism.stress(1)
        return self._стили().выравнивание(self._s(), self.milieu)

    @alignment.setter
    def alignment(self, значение):
        self.milieu.organism.stress(1)
        if not isinstance(значение, Alignment):
            _не_тот_тип("alignment must be an openpyxl.styles.Alignment")
        self._сменить(alignment=значение)

    @typhon_visible("Number format code such as '0.00%', '#,##0', 'yyyy-mm-dd'. Assignable.")
    @property
    def number_format(self) -> str:
        self.milieu.organism.stress(1)
        return self._стили().формат(self._s())

    @number_format.setter
    def number_format(self, значение):
        self.milieu.organism.stress(1)
        if not isinstance(значение, str):
            _не_тот_тип("number_format must be a format code string")
        self._сменить(number_format=значение)

    @typhon_visible("Whether the cell has any style besides the default.")
    @property
    def has_style(self) -> bool:
        self.milieu.organism.stress(1)
        return self._s() != 0

    @typhon_visible("Hyperlink on this cell, or None. Assign a URL or a Hyperlink; assign None to clear.")
    @property
    def hyperlink(self) -> "ExcelHyperlink | None":
        self.milieu.organism.stress(1)
        self._проверить()
        links = _спервый(self._лист._корень(), "hyperlinks")
        if links is not None:
            for node in _сдети(links, "hyperlink"):
                if атр(node, "ref") == self.coordinate:
                    return ExcelHyperlink(self.milieu, self._лист, node)
        return None

    @hyperlink.setter
    def hyperlink(self, value):
        self.milieu.organism.stress(1)
        self._проверить()
        root = self._лист._корень()
        links = _спервый(root, "hyperlinks")
        new = None
        if value is not None:
            if isinstance(value, str):
                target, attrs = value, {}
            elif isinstance(value, ExcelHyperlink):
                target = value.target
                if value.id and target is None:
                    _отказ("the hyperlink relationship has no external target; specify target or location")
                attrs = {key: attr for key in ("display", "tooltip", "location")
                         if (attr := атр(value._node, key)) is not None}
            else:
                _не_тот_тип("hyperlink must be a URL string, Hyperlink or None")
            label = target or attrs.get("location")
            set_label = self.value is None and label is not None
            if set_label:
                self._check_value(label)
            new = _сэл(root, "hyperlink", dict(attrs, ref=self.coordinate))
            if links is None:
                links = _спо_порядку(root, "hyperlinks", _ПОРЯДОК_ЛИСТА)
            if set_label:
                self.value = label
            if target is not None:
                rid = self._лист._книга._живой().новое_отношение(self._лист._часть, "hyperlink", target, внешнее=True)
                задать(new, "r:id", rid)
        if links is None:
            return
        removed = set()
        for node in _сдети(links, "hyperlink"):
            if атр(node, "ref") == self.coordinate:
                removed.add(атр(node, "r:id"))
                убрать(node)
        if new is not None:
            добавить(links, new)
        elif not _сдети(links, "hyperlink"):
            убрать(links)
        _release_sheet_links(self._лист, removed)


def _release_sheet_links(sheet, ids):
    ids.discard(None)
    if not ids:
        return
    package = sheet._книга._живой()
    stack = [sheet._корень()]
    while stack and ids:
        node = stack.pop()
        package.мост.stress(1)
        ids.discard(атр(node, "r:id"))
        stack.extend(node.elements())
    for rid, role, _, mode in package.отношения(sheet._часть):
        if rid in ids and role == _RT + "hyperlink" and mode == "External":
            package.пакет.remove_link(sheet._часть, rid)


@typhon_type
class ExcelHyperlink:
    TYPHON_QUALNAME = "openpyxl.worksheet.hyperlink.ExcelHyperlink"
    TYPHON_DESCRIPTION = "An Excel cell hyperlink. target is the external URL; location is the destination inside a workbook."

    def __init__(self, milieu, sheet=None, node=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._sheet = sheet
        self._node = node if node is not None else эл("hyperlink")
        self._target = None

    @typhon_constructor
    def _create(self, ref: str, location: str = None, tooltip: str = None,
                display: str = None, id: str = None, target: str = None) -> None:
        self.milieu.organism.stress(1)
        self._node = эл("hyperlink", {k: v for k, v in (("ref", ref), ("location", location),
                        ("tooltip", tooltip), ("display", display), ("r:id", id)) if v is not None})
        self._target = target

    def _field(key, description):
        def read(self):
            self.milieu.organism.stress(1)
            return атр(self._node, key)
        def write(self, value):
            self.milieu.organism.stress(1)
            if value is not None and not isinstance(value, str):
                _не_тот_тип("hyperlink attribute must be text")
            задать(self._node, key, value)
        read.__annotations__ = {"return": "str | None"}
        return typhon_visible(description)(property(read, write))

    ref = _field("ref", "Cell reference.")
    location = _field("location", "Internal workbook destination or URL fragment.")
    tooltip = _field("tooltip", "Tooltip shown on hover.")
    display = _field("display", "Display attribute of the hyperlink.")
    del _field

    @typhon_visible("Relationship ID within the owning worksheet, or None.")
    @property
    def id(self) -> str | None:
        self.milieu.organism.stress(1)
        return атр(self._node, "r:id") or self._node.get("r:id")

    @typhon_visible("External target URL, or None for a workbook location.")
    @property
    def target(self) -> str | None:
        self.milieu.organism.stress(1)
        if self._sheet is None:
            return self._target
        rid = атр(self._node, "r:id")
        for key, role, target, mode in self._sheet._книга._живой().отношения(self._sheet._часть):
            if key == rid and role == _RT + "hyperlink" and mode == "External":
                return target
        return None

    @target.setter
    def target(self, value):
        self.milieu.organism.stress(1)
        if value is not None and not isinstance(value, str):
            _не_тот_тип("hyperlink target must be text")
        if self._sheet is None:
            self._target = value
            return
        if self._node.parent is None:
            _отказ("this hyperlink was replaced; obtain the current link from the cell")
        old = атр(self._node, "r:id")
        rid = None
        if value is not None:
            rid = self._sheet._книга._живой().новое_отношение(self._sheet._часть, "hyperlink", value, внешнее=True)
        задать(self._node, "r:id", rid)
        _release_sheet_links(self._sheet, {old})


@typhon_type
class MultiCellRange:
    TYPHON_QUALNAME = "openpyxl.worksheet.cell_range.MultiCellRange"
    TYPHON_DESCRIPTION = (
        "Merged ranges of a sheet: ranges is a list of strings like 'A1:C1'; for r in "
        "ws.merged_cells gives the same strings; 'B1' in ws.merged_cells tells whether a "
        "cell is inside a merged range.")

    def __init__(self, milieu, диапазоны=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = диапазоны

    @typhon_visible("Merged ranges as a list of strings like 'A1:C1'.")
    @property
    def ranges(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._д)

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._д)

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._д)

    @typhon_contains
    def __contains__(self, coord):
        self.milieu.organism.stress(1)
        if not isinstance(coord, str):
            _не_тот_тип("a cell or a range is written as text: 'B1' or 'A1:C1'")
        r1, c1, r2, c2 = _диапазон(coord.replace("$", ""))
        число = len(self._д)
        self.milieu.organism.stress(число)
        for д in self._д:
            a1, b1, a2, b2 = _диапазон(д)
            if a1 <= r1 and r2 <= a2 and b1 <= c1 and c2 <= b2:
                return True
        return False


def _колонки_листа(лист, создать):
    return (_спо_порядку(лист._корень(), "cols", _ПОРЯДОК_ЛИСТА) if создать
            else _спервый(лист._корень(), "cols"))


@typhon_type
class DimensionHolder:
    TYPHON_QUALNAME = "openpyxl.worksheet.dimensions.DimensionHolder"
    TYPHON_DESCRIPTION = (
        "Column or row settings of a sheet: ws.column_dimensions['B'].width = 20, "
        "ws.row_dimensions[3].height = 30. Any column letter or row number can be asked "
        "for; for key in it gives the columns or rows up to the last used one.")

    def __init__(self, milieu, лист=None, столбцы=True):
        self.milieu = milieu
        self._typhon_handle = None
        self._лист = лист
        self._столбцы = столбцы

    def _номер(self, key):
        if self._столбцы:
            if not isinstance(key, str):
                _не_тот_тип("columns are found by letter: column_dimensions['A']")
            return _номер_колонки(key)
        if isinstance(key, bool) or not isinstance(key, int) or key < 1:
            _не_тот_тип("rows are found by number from 1: row_dimensions[1]")
        return key

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        н = self._номер(key)
        if self._столбцы:
            return ColumnDimension(self.milieu, self._лист, н)
        return RowDimension(self.milieu, self._лист, н)

    def _ключи(self):
        r1, c1, r2, c2 = self._лист._границы()
        до = c2 if self._столбцы else r2
        self.milieu.organism.stress(до)
        return [_буквы(н) for н in range(1, до + 1)] if self._столбцы \
            else list(range(1, до + 1))

    @typhon_contains
    def __contains__(self, key):
        self.milieu.organism.stress(1)
        return key in self._ключи()

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._ключи())

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return self._ключи()

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible("Column letters or row numbers up to the last used one, as a list.")
    def keys(self) -> list:
        self.milieu.organism.stress(1)
        return self._ключи()

    @typhon_visible("(key, settings) pairs up to the last used column or row, as a list.")
    def items(self) -> list:
        self.milieu.organism.stress(1)
        return [(к, self[к]) for к in self._ключи()]


@typhon_type
class ColumnDimension:
    TYPHON_QUALNAME = "openpyxl.worksheet.dimensions.ColumnDimension"
    TYPHON_DESCRIPTION = "A column's width and visibility."

    def __init__(self, milieu, лист=None, c=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._лист = лист
        self._c = c

    def _узел(self, создать):
        cols = _колонки_листа(self._лист, создать)
        if cols is None:
            return None
        for у in _сдети(cols, "col"):
            if int(атр(у, "min", "0")) <= self._c <= int(атр(у, "max", "0")):
                if not создать or атр(у, "min") == атр(у, "max"):
                    return у
                # разрезать диапазон, чтобы правка касалась одной колонки
                lo, hi = int(атр(у, "min")), int(атр(у, "max"))
                i = cols.children.index(у)
                убрать(у)
                for a, b in ((lo, self._c - 1), (self._c, self._c), (self._c + 1, hi)):
                    if a <= b:
                        копия = _ooxml.parse(_ooxml.serialize(у),
                                             self._лист._книга._живой().мост).first_element()
                        задать(копия, "min", str(a))
                        задать(копия, "max", str(b))
                        добавить(cols, копия, i)
                        i += 1
                return self._узел(False)
        if not создать:
            return None
        у = _сэл(cols, "col", {"min": str(self._c), "max": str(self._c)})
        после = [д for д in _сдети(cols, "col") if int(атр(д, "min", "0")) > self._c]
        добавить(cols, у, cols.children.index(после[0]) if после else None)
        return у

    @typhon_visible("Column width in characters, or None for the default. Assignable.")
    @property
    def width(self) -> float | None:
        self.milieu.organism.stress(1)
        у = self._узел(False)
        з = атр(у, "width")
        return float(з) if з is not None else None

    @width.setter
    def width(self, значение):
        self.milieu.organism.stress(1)
        у = self._узел(True)
        задать(у, "width", None if значение is None else _число_текстом(
            float(_число(значение, "width"))))
        задать(у, "customWidth", None if значение is None else "1")
        if not [а for а in у.attrs if а[0] not in ("min", "max")]:
            убрать(у)

    @typhon_visible("Whether the column is hidden. Assignable.")
    @property
    def hidden(self) -> bool:
        self.milieu.organism.stress(1)
        return атр(self._узел(False), "hidden") in ("1", "true")

    @hidden.setter
    def hidden(self, значение):
        self.milieu.organism.stress(1)
        задать(self._узел(True), "hidden", "1" if значение else None)


@typhon_type
class RowDimension:
    TYPHON_QUALNAME = "openpyxl.worksheet.dimensions.RowDimension"
    TYPHON_DESCRIPTION = "A row's height and visibility."

    def __init__(self, milieu, лист=None, r=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._лист = лист
        self._r = r

    def _ряд(self, создать):
        ряды, _я = self._лист._указатель()
        ряд = ряды.get(self._r)
        if ряд is None and создать:
            данные = self._лист._данные()
            ряд = _сэл(данные, "row", {"r": str(self._r)})
            после = [k for k in ряды if k > self._r]
            добавить(данные, ряд, данные.children.index(ряды[min(после)]) if после else None)
            ряды[self._r] = ряд
        return ряд

    @typhon_visible("Row height in points, or None for the default. Assignable.")
    @property
    def height(self) -> float | None:
        self.milieu.organism.stress(1)
        з = атр(self._ряд(False), "ht")
        return float(з) if з is not None else None

    @height.setter
    def height(self, значение):
        self.milieu.organism.stress(1)
        ряд = self._ряд(True)
        задать(ряд, "ht", None if значение is None else _число_текстом(
            float(_число(значение, "height"))))
        задать(ряд, "customHeight", None if значение is None else "1")

    @typhon_visible("Whether the row is hidden. Assignable.")
    @property
    def hidden(self) -> bool:
        self.milieu.organism.stress(1)
        return атр(self._ряд(False), "hidden") in ("1", "true")

    @hidden.setter
    def hidden(self, значение):
        self.milieu.organism.stress(1)
        задать(self._ряд(True), "hidden", "1" if значение else None)


@typhon_type
class AutoFilter:
    TYPHON_QUALNAME = "openpyxl.worksheet.filters.AutoFilter"
    TYPHON_DESCRIPTION = "Sheet autofilter: ref is the filtered range such as 'A1:D20'."

    def __init__(self, milieu, лист=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._лист = лист

    @typhon_visible("Filtered range such as 'A1:D20', or None. Assignable.")
    @property
    def ref(self) -> str | None:
        self.milieu.organism.stress(1)
        return атр(_спервый(self._лист._корень(), "autoFilter"), "ref")

    @ref.setter
    def ref(self, значение):
        self.milieu.organism.stress(1)
        корень = self._лист._корень()
        у = _спервый(корень, "autoFilter")
        if значение is None:
            if у is not None:
                убрать(у)
            return
        _диапазон(значение)
        задать(у or _спо_порядку(корень, "autoFilter", _ПОРЯДОК_ЛИСТА), "ref", значение)


@typhon_type
class SheetProperties:
    TYPHON_DESCRIPTION = "Sheet properties: tabColor (tab color as 'RRGGBB')."

    def __init__(self, milieu, лист=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._лист = лист

    @typhon_visible("Tab color as a Color, or None. Assign 'RRGGBB'.")
    @property
    def tabColor(self) -> "Color":
        self.milieu.organism.stress(1)
        пр = _спервый(self._лист._корень(), "sheetPr")
        return _цвет_из_узла(self.milieu, _спервый(пр, "tabColor") if пр is not None
                             else None)

    @tabColor.setter
    def tabColor(self, значение):
        self.milieu.organism.stress(1)
        пр = _спо_порядку(self._лист._корень(), "sheetPr", _ПОРЯДОК_ЛИСТА)
        for у in _сдети(пр, "tabColor"):
            убрать(у)
        if значение is not None:
            добавить(пр, _сэл(пр, "tabColor", {"rgb": _аргб(значение, "tabColor")}), 0)


@typhon_type
class SheetView:
    TYPHON_QUALNAME = "openpyxl.worksheet.views.SheetView"
    TYPHON_DESCRIPTION = "Sheet view: showGridLines (bool), zoomScale (percent)."

    def __init__(self, milieu, лист=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._лист = лист

    @typhon_visible("Whether gridlines are shown. Assignable.")
    @property
    def showGridLines(self) -> bool:
        self.milieu.organism.stress(1)
        return атр(self._лист._вид_листа(), "showGridLines", "1") not in ("0", "false")

    @showGridLines.setter
    def showGridLines(self, значение):
        self.milieu.organism.stress(1)
        задать(self._лист._вид_листа(), "showGridLines", None if значение else "0")

    @typhon_visible("Zoom in percent, or None. Assignable.")
    @property
    def zoomScale(self) -> int | None:
        self.milieu.organism.stress(1)
        з = атр(self._лист._вид_листа(), "zoomScale")
        return int(з) if з else None

    @zoomScale.setter
    def zoomScale(self, значение):
        self.milieu.organism.stress(1)
        задать(self._лист._вид_листа(), "zoomScale",
               None if значение is None else str(int(значение)))


# ── openpyxl.styles, openpyxl.utils, сам модуль ──

@typhon_type
class OpenpyxlModule:
    """Точка входа `openpyxl`. Подмодули `openpyxl.styles`, `openpyxl.utils`,
    `openpyxl.utils.cell` ведут на него же."""

    TYPHON_MODULE = "openpyxl"
    TYPHON_EXPORTS = {"Workbook": Workbook, "Font": Font, "PatternFill": PatternFill,
                      "Border": Border, "Side": Side, "Alignment": Alignment, "Color": Color, "Hyperlink": ExcelHyperlink}
    TYPHON_DESCRIPTION = (
        "Excel workbooks (.xlsx): openpyxl.Workbook() for a new one, openpyxl.load_workbook("
        "'in.xlsx', data_only=False) to open one. Cell styles as in openpyxl.styles (Font, "
        "PatternFill, Border, Side, Alignment, Color), helpers as in openpyxl.utils "
        "(get_column_letter…); `from openpyxl.styles import Font` works. Formulas are "
        "stored, not calculated: with data_only=True a formula cell gives the value saved "
        "by the program that last calculated it, or None.")

    xml = _свойство_себя("xml", "office_xml::Spreadsheet XML helper module openpyxl.xml.functions.", "OpenpyxlModule")
    functions = _свойство_себя("functions", "office_xml::Element(tag) creates a spreadsheet XML element.", "OpenpyxlModule")
    Element = typhon_visible("office_xml::Create an XML element with a local or expanded name.")(_xml_factory)

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        "Open an .xlsx file — by name or a file opened with 'rb': load_workbook(filename, "
        "data_only=False). data_only=True gives saved formula results. Streaming read_only, "
        "keep_vba, rich_text and dropping external links are unavailable.")
    def load_workbook(self, filename: object, read_only: bool = False, keep_vba: bool = False,
                      data_only: bool = False, keep_links: bool = True,
                      rich_text: bool = False) -> "Workbook":
        self.milieu.organism.stress(1)
        for requested, option in ((read_only, "read_only=True"), (keep_vba, "keep_vba=True"),
                                  (not keep_links, "keep_links=False"), (rich_text, "rich_text=True")):
            if requested:
                _отказ("load_workbook does not implement %s; the workbook was not opened" % option)
        данные = _прочитать(self.milieu, filename, "workbook")
        пакет = _открыть_ooxml(self.milieu, данные, "xlsx", "Excel (.xlsx)")
        return Workbook(self.milieu, пакет, bool(data_only))

    worksheet = _свойство_себя("worksheet", "openpyxl.worksheet modules.", "OpenpyxlModule")
    hyperlink = _свойство_себя("hyperlink", "openpyxl.worksheet.hyperlink module.", "OpenpyxlModule")
    styles = _свойство_себя("styles", "openpyxl.styles: Font, PatternFill, Border, Side, "
                                      "Alignment, Color.", "OpenpyxlModule")
    utils = _свойство_себя("utils", "openpyxl.utils: get_column_letter, "
                                    "column_index_from_string, coordinate_to_tuple, "
                                    "range_boundaries.", "OpenpyxlModule")
    cell = _свойство_себя("cell", "openpyxl.utils.cell: the same helpers.", "OpenpyxlModule")

    @typhon_visible("Column letter from its number: get_column_letter(3) == 'C'.")
    def get_column_letter(self, col_idx: int) -> str:
        self.milieu.organism.stress(1)
        return _буквы(col_idx)

    @typhon_visible("Column number from its letter: column_index_from_string('C') == 3.")
    def column_index_from_string(self, col: str) -> int:
        self.milieu.organism.stress(1)
        return _номер_колонки(col)

    @typhon_visible("Row and column from an address: coordinate_to_tuple('B3') == (3, 2).")
    def coordinate_to_tuple(self, coordinate: str) -> tuple:
        self.milieu.organism.stress(1)
        return _разобрать_адрес(coordinate)

    @typhon_visible("Bounds of a range: range_boundaries('A1:C3') == (1, 1, 3, 3) — "
                    "(min_col, min_row, max_col, max_row).")
    def range_boundaries(self, range_string: str) -> tuple:
        self.milieu.organism.stress(1)
        r1, c1, r2, c2 = _диапазон(range_string)
        return c1, r1, c2, r2


# ═════════════════════════════════════════════════════════════════════════════════════
#                                       python-pptx
# ═════════════════════════════════════════════════════════════════════════════════════

_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_NS_P = 'xmlns:p="%s" xmlns:a="%s" xmlns:r="%s"' % (_P, _A, _R)
_CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
_CT_LAYOUT = "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
_CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
_CT_CHART = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"

PP_ALIGN = _перечень(
    "PP_ALIGN", "Paragraph alignment, as pptx.enum.text.PP_ALIGN.",
    _члены("Paragraph alignment: %s.", LEFT=1, CENTER=2, RIGHT=3, JUSTIFY=4, DISTRIBUTE=5))
MSO_ANCHOR = _перечень(
    "MSO_ANCHOR", "Vertical anchor of text in a shape, as pptx.enum.text.MSO_ANCHOR.",
    _члены("Text anchor: %s.", TOP=1, MIDDLE=3, BOTTOM=4))
MSO_AUTO_SIZE = _перечень(
    "MSO_AUTO_SIZE", "Text auto-size, as pptx.enum.text.MSO_AUTO_SIZE.",
    _члены("Auto-size: %s.", NONE=0, SHAPE_TO_FIT_TEXT=1, TEXT_TO_FIT_SHAPE=2))
MSO_CONNECTOR_TYPE = _перечень(
    "MSO_CONNECTOR_TYPE", "Connector kind in pptx.enum.shapes.",
    _члены("Connector kind: %s.", STRAIGHT=1, ELBOW=2, CURVE=3, MIXED=-2))
MSO_SHAPE_TYPE = _перечень(
    "MSO_SHAPE_TYPE", "Kinds of shapes, as pptx.enum.shapes.MSO_SHAPE_TYPE.",
    _члены("Shape kind: %s.", AUTO_SHAPE=1, CHART=3, GROUP=6, LINE=9, PICTURE=13,
           PLACEHOLDER=14, TEXT_BOX=17, TABLE=19))
PP_PLACEHOLDER = _перечень(
    "PP_PLACEHOLDER", "Placeholder kinds, as pptx.enum.shapes.PP_PLACEHOLDER.",
    _члены("Placeholder kind: %s.", TITLE=1, BODY=2, CENTER_TITLE=3, SUBTITLE=4, DATE=16,
           SLIDE_NUMBER=13, FOOTER=15, OBJECT=7, PICTURE=18, CHART=8, TABLE=12))

# Автофигуры: имя MSO_SHAPE → (значение, prst DrawingML).
_ФИГУРЫ = {
    "RECTANGLE": (1, "rect"), "PARALLELOGRAM": (2, "parallelogram"),
    "TRAPEZOID": (3, "trapezoid"), "DIAMOND": (4, "diamond"),
    "ROUNDED_RECTANGLE": (5, "roundRect"), "OCTAGON": (6, "octagon"),
    "ISOSCELES_TRIANGLE": (7, "triangle"), "RIGHT_TRIANGLE": (8, "rtTriangle"),
    "OVAL": (9, "ellipse"), "HEXAGON": (10, "hexagon"), "CROSS": (11, "plus"),
    "REGULAR_PENTAGON": (12, "pentagon"), "CAN": (13, "can"), "CUBE": (14, "cube"),
    "DONUT": (18, "donut"), "SMILEY_FACE": (17, "smileyFace"), "HEART": (21, "heart"),
    "LIGHTNING_BOLT": (22, "lightningBolt"), "SUN": (23, "sun"), "MOON": (24, "moon"),
    "ARC": (25, "arc"), "RIGHT_ARROW": (33, "rightArrow"), "LEFT_ARROW": (34, "leftArrow"),
    "UP_ARROW": (35, "upArrow"), "DOWN_ARROW": (36, "downArrow"),
    "LEFT_RIGHT_ARROW": (37, "leftRightArrow"), "PENTAGON": (51, "homePlate"),
    "CHEVRON": (52, "chevron"), "STAR_5_POINT": (92, "star5"), "STAR_4_POINT": (91, "star4"),
    "CLOUD": (179, "cloud"), "FLOWCHART_PROCESS": (61, "flowChartProcess"),
    "FLOWCHART_DECISION": (63, "flowChartDecision"),
    "FLOWCHART_TERMINATOR": (69, "flowChartTerminator"), "PIE": (142, "pie"),
    "RECTANGULAR_CALLOUT": (105, "wedgeRectCallout"),
    "ROUNDED_RECTANGULAR_CALLOUT": (106, "wedgeRoundRectCallout"),
    "OVAL_CALLOUT": (107, "wedgeEllipseCallout"), "FRAME": (158, "frame"),
    "PLAQUE": (28, "plaque"), "NO_SYMBOL": (19, "noSmoking"), "BLOCK_ARC": (20, "blockArc"),
    "NOTCHED_RIGHT_ARROW": (50, "notchedRightArrow"), "SNIP_1_RECTANGLE": (155, "snip1Rect"),
}
_PRST_ПО_ЗНАЧЕНИЮ = {з: п for з, п in _ФИГУРЫ.values()}
_ИМЯ_ФИГУРЫ = {п: " ".join(ч.capitalize() for ч in и.split("_")) for и, (з, п) in
               _ФИГУРЫ.items()}
MSO_SHAPE = _перечень(
    "MSO_SHAPE", "Autoshape kinds for shapes.add_shape(), as pptx.enum.shapes.MSO_SHAPE "
    "(MSO_AUTO_SHAPE_TYPE).",
    {имя: (з, "Autoshape: %s." % имя.replace("_", " ").lower()) for имя, (з, _п) in
     _ФИГУРЫ.items()})

# Диаграммы: XL_CHART_TYPE → (вид либы, направление, накопление).
_ДИАГРАММЫ = {"COLUMN_CLUSTERED": (51, "bar", "col", False),
              "COLUMN_STACKED": (52, "bar", "col", True),
              "BAR_CLUSTERED": (57, "bar", "bar", False),
              "BAR_STACKED": (58, "bar", "bar", True),
              "LINE": (4, "line", None, False), "LINE_MARKERS": (65, "line", None, False),
              "PIE": (5, "pie", None, False)}
_ДИАГРАММА_ПО_ЗНАЧЕНИЮ = {з: (в, н, с) for з, в, н, с in _ДИАГРАММЫ.values()}
XL_CHART_TYPE = _перечень(
    "XL_CHART_TYPE", "Chart kinds for shapes.add_chart(), as pptx.enum.chart.XL_CHART_TYPE: "
    "COLUMN_CLUSTERED, COLUMN_STACKED, BAR_CLUSTERED, BAR_STACKED, LINE, LINE_MARKERS, PIE. "
    "Other kinds are restricted here.",
    {имя: (з, "Chart kind: %s." % имя.replace("_", " ").lower())
     for имя, (з, _в, _н, _с) in _ДИАГРАММЫ.items()})
XL_LEGEND_POSITION = _перечень(
    "XL_LEGEND_POSITION", "Legend positions, as pptx.enum.chart.XL_LEGEND_POSITION.",
    _члены("Legend position: %s.", BOTTOM=-4107, LEFT=-4131, RIGHT=-4152, TOP=-4160,
           CORNER=2))

_АЛГН = {1: "l", 2: "ctr", 3: "r", 4: "just", 5: "dist"}
_АЛГН_ОБР = {в: к for к, в in _АЛГН.items()}

# Макеты, как в шаблоне python-pptx (4:3): имя и заполнители (тип, idx, x, y, w, h).
_МАКЕТЫ = [
    ("Title Slide", "title", [("ctrTitle", None, 685800, 2130425, 7772400, 1470025),
                              ("subTitle", 1, 1371600, 3886200, 6400800, 1752600)]),
    ("Title and Content", "obj", [("title", None, 457200, 274638, 8229600, 1143000),
                                  (None, 1, 457200, 1600200, 8229600, 4525963)]),
    ("Section Header", "secHead", [("title", None, 722313, 4406900, 7772400, 1362075),
                                   ("body", 1, 722313, 2906713, 7772400, 1500187)]),
    ("Two Content", "twoObj", [("title", None, 457200, 274638, 8229600, 1143000),
                               (None, 1, 457200, 1600200, 4038600, 4525963),
                               (None, 2, 4648200, 1600200, 4038600, 4525963)]),
    ("Comparison", "twoTxTwoObj", [("title", None, 457200, 274638, 8229600, 1143000),
                                   ("body", 1, 457200, 1535113, 4040188, 639762),
                                   (None, 2, 457200, 2174875, 4040188, 3951288),
                                   ("body", 3, 4645025, 1535113, 4041775, 639762),
                                   (None, 4, 4645025, 2174875, 4041775, 3951288)]),
    ("Title Only", "titleOnly", [("title", None, 457200, 274638, 8229600, 1143000)]),
    ("Blank", "blank", []),
    ("Content with Caption", "objTx", [("title", None, 457200, 273050, 3008313, 1162050),
                                       (None, 1, 3575050, 273050, 5111750, 5853113),
                                       ("body", 2, 457200, 1435100, 3008313, 4691063)]),
    ("Picture with Caption", "picTx", [("title", None, 1792288, 4800600, 5486400, 566738),
                                       ("pic", 1, 1792288, 612775, 5486400, 4114800),
                                       ("body", 2, 1792288, 5367338, 5486400, 804862)]),
    ("Title and Vertical Text", "vertTx", [("title", None, 457200, 274638, 8229600,
                                            1143000),
                                           ("body", 1, 457200, 1600200, 8229600, 4525963)]),
    ("Vertical Title and Text", "vertTitleAndTx", [("title", None, 6629400, 274638,
                                                    2057400, 5851525),
                                                   ("body", 1, 457200, 274638, 6019800,
                                                    5851525)]),
]


def _имя_заполнителя(тип, idx, n):
    имя = {"title": "Title", "ctrTitle": "Title", "subTitle": "Subtitle", "body":
           "Text Placeholder", "pic": "Picture Placeholder", None: "Content Placeholder",
           "obj": "Content Placeholder"}.get(тип, "Placeholder")
    return "%s %d" % (имя, n)


def _xml_заполнителя(тип, idx, n, место=None):
    ph = []
    if тип is not None:
        ph.append('type="%s"' % тип)
    if idx is not None:
        ph.append('idx="%d"' % idx)
    геом = ""
    if место is not None:
        геом = ('<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>' % место)
    # Подзаголовок титульного слайда в шаблоне python-pptx — по центру, серый, без маркера
    # (у мастера маркер есть у всех уровней основного текста).
    список = _СТИЛЬ_ПОДЗАГОЛОВКА if тип == "subTitle" else "<a:lstStyle/>"
    return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr><a:spLocks noGrp="1"/>'
            '</p:cNvSpPr><p:nvPr><p:ph %s/></p:nvPr></p:nvSpPr><p:spPr>%s</p:spPr>'
            '<p:txBody><a:bodyPr/>%s<a:p><a:endParaRPr lang="en-US"/></a:p>'
            '</p:txBody></p:sp>' % (n, _имя_заполнителя(тип, idx, n - 1), " ".join(ph),
                                    геом, список))


_СТИЛЬ_ПОДЗАГОЛОВКА = (
    '<a:lstStyle><a:lvl1pPr marL="0" indent="0" algn="ctr"><a:buNone/><a:defRPr>'
    '<a:solidFill><a:schemeClr val="tx1"><a:tint val="75000"/></a:schemeClr></a:solidFill>'
    '</a:defRPr></a:lvl1pPr></a:lstStyle>')


_ДЕРЕВО_ПУСТОЕ = ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/>'
                  '</p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" '
                  'cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm>'
                  '</p:grpSpPr>')


def _xml_макета(имя, тип, заполнители):
    тело = "".join(_xml_заполнителя(т, i, n + 2, (x, y, w, h))
                   for n, (т, i, x, y, w, h) in enumerate(заполнители))
    return (_ПРОЛОГ + '<p:sldLayout %s type="%s" preserve="1"><p:cSld name="%s"><p:spTree>%s%s'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
            '</p:sldLayout>' % (_NS_P, тип, имя, _ДЕРЕВО_ПУСТОЕ, тело))


def _новый_pptx(milieu):
    """Заготовка либы (4:3), приведённая к шаблону python-pptx: без слайдов, одиннадцать
    макетов с привычными именами и заполнителями."""
    данные = _заготовка(milieu, "pptx", '<presentation size="4:3"><slide layout="blank">'
                                        '</slide></presentation>')
    пакет = _Пакет(milieu, данные)
    главная = пакет.пакет.main_document()
    # убрать единственный слайд заготовки
    корень = пакет.корень(главная)
    список = корень.first_ns(_XML_NS_MAP["p"], "sldIdLst")
    for с in дети(список, "p:sldId"):
        _удалить_слайд(пакет, главная, с)
    # макеты: переписать три и добавить восемь, порядок — как у python-pptx
    мастер = None
    for rid, тип, цель, _р in пакет.отношения(главная):
        if тип.endswith("/slideMaster"):
            мастер = _путь_цели(главная, цель)
    старые = []
    for rid, тип, цель, _р in пакет.отношения(мастер):
        if тип.endswith("/slideLayout"):
            старые.append((rid, _путь_цели(мастер, цель)))
    кор_м = пакет.корень(мастер)
    ид_список = кор_м.first_ns(_XML_NS_MAP["p"], "sldLayoutIdLst")
    for у in дети(ид_список, "p:sldLayoutId"):
        убрать(у)
    свободные = [часть for _rid, часть in старые]
    rid_по_части = {часть: rid for rid, часть in старые}
    ид = 2147483649
    for имя, тип, заполнители in _МАКЕТЫ:
        if свободные:
            часть = свободные.pop(0)
            пакет.новая_часть(часть, _xml_макета(имя, тип, заполнители), None)
            rid = rid_по_части[часть]
        else:
            часть = пакет.свободное_имя("ppt/slideLayouts/slideLayout%d.xml")
            пакет.новая_часть(часть, _xml_макета(имя, тип, заполнители), _CT_LAYOUT)
            пакет.новое_отношение(часть, "slideMaster", "../slideMasters/" +
                                  мастер.rsplit("/", 1)[1])
            rid = пакет.новое_отношение(мастер, "slideLayout", "../slideLayouts/" +
                                        часть.rsplit("/", 1)[1])
        добавить(ид_список, эл("p:sldLayoutId", {"id": str(ид), "r:id": rid}))
        ид += 1
    _стили_мастера(пакет, кор_м)
    if not any(т.endswith("/tableStyles") for _r, т, _ц, _м in пакет.отношения(главная)):
        пакет.новая_часть("ppt/tableStyles.xml", _ПРОЛОГ + '<a:tblStyleLst xmlns:a="%s" '
                          'def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>' % _A,
                          "application/vnd.openxmlformats-officedocument.presentationml."
                          "tableStyles+xml")
        пакет.новое_отношение(главная, "tableStyles", "tableStyles.xml")
    return пакет


_МАРКЕРЫ = ("•", "–", "•", "–", "»", "•", "•", "•", "•")
_КЕГЛИ_ТЕЛА = (3200, 2800, 2400, 2000, 2000, 2000, 2000, 2000, 2000)


def _стили_мастера(пакет, мастер):
    """Текст мастера как у шаблона python-pptx: заголовок по центру 44 пт без жирного,
    тело 32/28/24/20 пт с маркерами • – • – »."""
    стили = мастер.first_ns(_XML_NS_MAP["p"], "txStyles")
    if стили is None:
        return
    заг = стили.first_ns(_XML_NS_MAP["p"], "titleStyle")
    if заг is not None:
        for у in дети(заг):
            убрать(у)
        добавить(заг, _разобрать_фрагмент(пакет, (
            '<a:lvl1pPr algn="ctr"><a:spcBef><a:spcPct val="0"/></a:spcBef><a:buNone/>'
            '<a:defRPr sz="4400" kern="1200"><a:solidFill><a:schemeClr val="tx1"/>'
            '</a:solidFill><a:latin typeface="+mj-lt"/></a:defRPr></a:lvl1pPr>')))
    тело = стили.first_ns(_XML_NS_MAP["p"], "bodyStyle")
    if тело is not None:
        for у in дети(тело):
            убрать(у)
        for i in range(9):
            отступ = 342900 + 400050 * i if i else 342900
            добавить(тело, _разобрать_фрагмент(пакет, (
                '<a:lvl%dpPr marL="%d" indent="%d" algn="l"><a:spcBef><a:spcPct val="20000"/>'
                '</a:spcBef><a:buFont typeface="Arial"/><a:buChar char="%s"/><a:defRPr '
                'sz="%d" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
                '<a:latin typeface="+mn-lt"/></a:defRPr></a:lvl%dpPr>'
                % (i + 1, отступ, -285750 if i else -342900, _МАРКЕРЫ[i], _КЕГЛИ_ТЕЛА[i],
                   i + 1))))


def _удалить_слайд(пакет, главная, узел_ид):
    # Только при подготовке пустой заготовки: убрать её единственный пробный слайд.
    rid = атр(узел_ид, "r:id")
    пакет.пакет.remove_part(пакет.цель(главная, rid), (главная, rid))
    убрать(узел_ид)


# ── текст DrawingML ──

_ПОРЯДОК_RPR_A = ["a:ln", "a:noFill", "a:solidFill", "a:gradFill", "a:blipFill",
                  "a:pattFill", "a:grpFill", "a:effectLst", "a:effectDag", "a:highlight",
                  "a:uLnTx", "a:uLn", "a:uFillTx", "a:uFill", "a:latin", "a:ea", "a:cs",
                  "a:sym", "a:hlinkClick", "a:hlinkMouseOver", "a:rtl", "a:extLst"]
_ПОРЯДОК_PPR_A = ["a:lnSpc", "a:spcBef", "a:spcAft", "a:buClrTx", "a:buClr", "a:buSzTx",
                  "a:buSzPct", "a:buSzPts", "a:buFontTx", "a:buFont", "a:buNone",
                  "a:buAutoNum", "a:buChar", "a:buBlip", "a:tabLst", "a:defRPr", "a:extLst"]
_ПОРЯДОК_SPPR = ["a:xfrm", "a:custGeom", "a:prstGeom", "a:noFill", "a:solidFill",
                 "a:gradFill", "a:blipFill", "a:pattFill", "a:grpFill", "a:ln", "a:effectLst",
                 "a:effectDag", "a:scene3d", "a:sp3d", "a:extLst"]


def _текст_абзаца_a(п):
    out = []
    for д in дети(п):
        if _имя_тега(д) in ("a:r", "a:fld"):
            т = первый(д, "a:t")
            out.append(_текст_узла(т) if т is not None else "")
        elif _имя_тега(д) == "a:br":
            out.append("\v")
    return "".join(out)


@typhon_type
class TextFont:
    """Шрифт DrawingML: a:rPr (прогона) или a:defRPr/endParaRPr (абзаца)."""

    TYPHON_DESCRIPTION = (
        "Character formatting: name, size, bold, italic, underline, color.rgb.")

    def __init__(self, milieu, rpr=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._rpr = rpr

    def _лог(self, имя):
        у = self._rpr(False)
        з = атр(у, имя)
        return None if з is None else з in ("1", "true")

    def _задать_лог(self, имя, значение):
        self.milieu.organism.stress(1)
        задать(self._rpr(True), имя, None if значение is None else ("1" if значение
                                                                     else "0"))

    @typhon_visible("Bold: True, False or None (inherited).")
    @property
    def bold(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("b")

    @bold.setter
    def bold(self, значение):
        self._задать_лог("b", значение)

    @typhon_visible("Italic: True, False or None (inherited).")
    @property
    def italic(self) -> bool | None:
        self.milieu.organism.stress(1)
        return self._лог("i")

    @italic.setter
    def italic(self, значение):
        self._задать_лог("i", значение)

    @typhon_visible("Underline: True, False or None.")
    @property
    def underline(self) -> bool | int | None:
        self.milieu.organism.stress(1)
        з = атр(self._rpr(False), "u")
        return None if з is None else з != "none"

    @underline.setter
    def underline(self, значение):
        self.milieu.organism.stress(1)
        задать(self._rpr(True), "u", None if значение is None else ("sng" if значение
                                                                     else "none"))

    @typhon_visible("Size as a length such as Pt(24), or None (inherited).")
    @_length_property
    def size(self) -> int | None:
        self.milieu.organism.stress(1)
        з = атр(self._rpr(False), "sz")
        return None if з is None else int(int(з) * EMU_PT / 100)

    @size.setter
    def size(self, значение):
        self.milieu.organism.stress(1)
        д = _длина(значение, "size")
        задать(self._rpr(True), "sz", None if д is None else str(int(round(д * 100 / EMU_PT))))

    @typhon_visible("Typeface name, or None (inherited). Assignable.")
    @property
    def name(self) -> str | None:
        self.milieu.organism.stress(1)
        у = self._rpr(False)
        лат = первый(у, "a:latin") if у is not None else None
        return атр(лат, "typeface")

    @name.setter
    def name(self, значение):
        self.milieu.organism.stress(1)
        rpr = self._rpr(True)
        лат = первый(rpr, "a:latin")
        if значение is None:
            if лат is not None:
                убрать(лат)
            return
        лат = лат or по_порядку(rpr, "a:latin", _ПОРЯДОК_RPR_A)
        задать(лат, "typeface", значение)

    @typhon_visible("Text color: color.rgb (RGBColor or None); assign RGBColor(r, g, b).")
    @property
    def color(self) -> "FillColor":
        self.milieu.organism.stress(1)
        return FillColor(self.milieu, self._rpr, _ПОРЯДОК_RPR_A)


@typhon_type
class FillColor:
    """Цвет заливки a:solidFill/a:srgbClr внутри узла (шрифт, фигура, линия)."""

    TYPHON_DESCRIPTION = "A color: rgb (RGBColor) and theme_color (MSO_THEME_COLOR_INDEX)."

    def __init__(self, milieu, владелец=None, порядок=None, ещё=(), line=None):
        self._line = line
        self.milieu = milieu
        self._typhon_handle = None
        self._в = владелец
        self._порядок = порядок
        self._ещё = list(ещё)          # те, кому цвет ставится вместе (прогоны абзаца)

    @typhon_visible("RGBColor value or None. Assign RGBColor(r, g, b).")
    @property
    def rgb(self) -> "RGBColor | None":
        self.milieu.organism.stress(1)
        у = self._в(False)
        з = первый(у, "a:solidFill") if у is not None else None
        цвет = первый(з, "a:srgbClr") if з is not None else None
        return RGBColor(self.milieu, атр(цвет, "val").upper()) if цвет is not None else None

    @rgb.setter
    def rgb(self, значение):
        self.milieu.organism.stress(1)
        цвет = _цвет_hex(значение)
        self._write_color("a:srgbClr", цвет)

    def _write_color(self, tag, value):
        if self._line is not None:
            ln = self._line._edit("fill", "solidFill")
            _ooxml.set_drawing_line_color(ln, tag.split(":")[1], value)
            return
        for владелец in [self._в] + self._ещё:
            у = владелец(True)
            for лишнее in ("a:noFill", "a:gradFill", "a:pattFill", "a:blipFill"):
                for д in дети(у, лишнее):
                    убрать(д)
            з = по_порядку(у, "a:solidFill", self._порядок)
            for д in list(дети(з)):
                убрать(д)
            добавить(з, эл(tag, {"val": value}))

    @typhon_visible("PowerPoint theme slot from MSO_THEME_COLOR_INDEX, or None.")
    @property
    def theme_color(self) -> int | None:
        self.milieu.organism.stress(1)
        у = self._в(False)
        з = первый(у, "a:solidFill") if у is not None else None
        цвет = первый(з, "a:schemeClr") if з is not None else None
        return _theme_index(атр(цвет, "val"), 2)

    @theme_color.setter
    def theme_color(self, значение):
        self.milieu.organism.stress(1)
        self._write_color("a:schemeClr", _theme_token(значение, 2))


@typhon_type
class TextRun:
    TYPHON_DESCRIPTION = "A run of text: text, font, hyperlink.address."

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._у)

    def __init__(self, milieu, презентация=None, часть=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть
        self._у = узел

    def _rpr(self, создать):
        rpr = первый(self._у, "a:rPr")
        if rpr is None and создать:
            rpr = добавить(self._у, эл("a:rPr", {"lang": "en-US", "dirty": "0"}), 0)
        return rpr

    @typhon_visible("Run text. Assignable.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        т = первый(self._у, "a:t")
        return _текст_узла(т) if т is not None else ""

    @text.setter
    def text(self, значение):
        self.milieu.organism.stress(1)
        текст = "" if значение is None else str(значение)
        _оплатить_текст(self.milieu.organism, текст)
        т = первый(self._у, "a:t") or добавить(self._у, эл("a:t"))
        задать_текст(т, текст)

    @typhon_visible("Font of the run.")
    @property
    def font(self) -> "TextFont":
        self.milieu.organism.stress(1)
        return TextFont(self.milieu, self._rpr)

    @typhon_visible("Link of the run: hyperlink.address (assignable URL).")
    @property
    def hyperlink(self) -> "Hyperlink":
        self.milieu.organism.stress(1)
        return Hyperlink(self.milieu, self)


@typhon_type
class Hyperlink:
    TYPHON_DESCRIPTION = "Link of a run: address."

    def __init__(self, milieu, прогон=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._р = прогон

    @typhon_visible("Link URL, or None. Assignable.")
    @property
    def address(self) -> str | None:
        self.milieu.organism.stress(1)
        rpr = self._р._rpr(False)
        с = первый(rpr, "a:hlinkClick") if rpr is not None else None
        if с is None:
            return None
        for r, _т, цель, _м in self._р._пр._живой().отношения(self._р._часть):
            if r == атр(с, "r:id"):
                return цель
        return None

    @address.setter
    def address(self, значение):
        self.milieu.organism.stress(1)
        rpr = self._р._rpr(True)
        for с in дети(rpr, "a:hlinkClick"):
            убрать(с)
        if значение is None:
            return
        rid = self._р._пр._живой().новое_отношение(self._р._часть, "hyperlink",
                                                    значение, внешнее=True)
        задать(по_порядку(rpr, "a:hlinkClick", _ПОРЯДОК_RPR_A), "r:id", rid)


@typhon_type
class TextParagraph:
    TYPHON_DESCRIPTION = (
        ("A paragraph of a text frame: text, runs, add_run(), add_line_break(), level "
        "(0-8), alignment (PP_ALIGN), font, space_before, space_after, line_spacing."))

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._у)

    def __init__(self, milieu, презентация=None, часть=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть
        self._у = узел

    def _ppr(self, создать=True):
        ppr = первый(self._у, "a:pPr")
        if ppr is None and создать:
            ppr = добавить(self._у, эл("a:pPr"), 0)
        return ppr

    def _конец(self):
        """Место вставки нового прогона: перед a:endParaRPr."""
        к = первый(self._у, "a:endParaRPr")
        return self._у.children.index(к) if к is not None else None

    @typhon_visible("Paragraph text; a line break shows as \\v. Assigning replaces the runs.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        return _текст_абзаца_a(self._у)

    @text.setter
    def text(self, значение):
        self.milieu.organism.stress(1)
        for д in list(дети(self._у)):
            if _имя_тега(д) in ("a:r", "a:br", "a:fld"):
                убрать(д)
        текст = "" if значение is None else str(значение)
        _оплатить_текст(self.milieu.organism, текст)
        for i, кусок in enumerate(текст.replace("\n", "\v").split("\v")):
            if i:
                добавить(self._у, эл("a:br"), self._конец())
            if кусок:
                р = эл("a:r", None, эл("a:rPr", {"lang": "en-US", "dirty": "0"}), эл("a:t"))
                задать_текст(первый(р, "a:t"), кусок)
                добавить(self._у, р, self._конец())

    @typhon_visible("Runs of the paragraph, as a list.")
    @property
    def runs(self) -> list:
        self.milieu.organism.stress(1)
        return [TextRun(self.milieu, self._пр, self._часть, у) for у in дети(self._у, "a:r")]

    @typhon_visible("Add a run at the end. Returns it; set run.text and run.font.")
    def add_run(self) -> "TextRun":
        self.milieu.organism.stress(1)
        р = эл("a:r", None, эл("a:rPr", {"lang": "en-US", "dirty": "0"}), эл("a:t"))
        добавить(self._у, р, self._конец())
        return TextRun(self.milieu, self._пр, self._часть, р)

    @typhon_visible("Add a line break (soft return) at the end.")
    def add_line_break(self) -> None:
        self.milieu.organism.stress(1)
        добавить(self._у, эл("a:br"), self._конец())

    @typhon_visible("Remove all runs; formatting stays. Returns this paragraph.")
    def clear(self) -> "TextParagraph":
        self.milieu.organism.stress(1)
        for д in list(дети(self._у)):
            if _имя_тега(д) in ("a:r", "a:br", "a:fld"):
                убрать(д)
        return self

    @typhon_visible("Indent level 0-8 (bullet level in a body placeholder). Assignable.")
    @property
    def level(self) -> int:
        self.milieu.organism.stress(1)
        return int(атр(self._ppr(False), "lvl", "0") or 0)

    @level.setter
    def level(self, значение):
        self.milieu.organism.stress(1)
        if isinstance(значение, bool) or not isinstance(значение, int) or \
                not 0 <= значение <= 8:
            _отказ("level must be an integer 0-8")
        задать(self._ppr(), "lvl", str(значение) if значение else None)

    @typhon_visible("Alignment: PP_ALIGN.LEFT, CENTER, RIGHT, JUSTIFY or None.")
    @property
    def alignment(self) -> int | None:
        self.milieu.organism.stress(1)
        return _АЛГН_ОБР.get(атр(self._ppr(False), "algn"))

    @alignment.setter
    def alignment(self, значение):
        self.milieu.organism.stress(1)
        if значение is not None and значение not in _АЛГН:
            _отказ("alignment must be a PP_ALIGN value")
        задать(self._ppr(), "algn", None if значение is None else _АЛГН[значение])

    @typhon_visible("Default font of the paragraph's text; setting it also formats the "
                    "runs already there.")
    @property
    def font(self) -> "ParagraphFont":
        self.milieu.organism.stress(1)

        def rpr(создать):
            ppr = self._ppr(создать)
            if ppr is None:
                return None
            у = первый(ppr, "a:defRPr")
            if у is None and создать:
                у = по_порядку(ppr, "a:defRPr", _ПОРЯДОК_PPR_A)
            # кегль и цвет абзаца в python-pptx касаются и его прогонов
            return у
        return ParagraphFont(self.milieu, rpr, self)

    def _интервал(self, тег):
        у = первый(self._ppr(False) or эл("a:pPr"), тег)
        if у is None:
            return None
        пт = первый(у, "a:spcPts")
        if пт is not None:
            return int(int(атр(пт, "val", "0")) * EMU_PT / 100)
        пр = первый(у, "a:spcPct")
        return int(атр(пр, "val", "100000")) / 100000.0 if пр is not None else None

    def _задать_интервал(self, тег, значение):
        ppr = self._ppr()
        for у in дети(ppr, тег):
            убрать(у)
        if значение is None:
            return
        у = по_порядку(ppr, тег, _ПОРЯДОК_PPR_A)
        if isinstance(значение, float) and значение < 10:
            добавить(у, эл("a:spcPct", {"val": str(int(значение * 100000))}))
        else:
            д = _длина(значение, "spacing")
            добавить(у, эл("a:spcPts", {"val": str(int(round(д * 100 / EMU_PT)))}))

    @typhon_visible("Space before, a length such as Pt(6), or None. Assignable.")
    @_length_property
    def space_before(self) -> int | float | None:
        self.milieu.organism.stress(1)
        return self._интервал("a:spcBef")

    @space_before.setter
    def space_before(self, значение):
        self.milieu.organism.stress(1)
        self._задать_интервал("a:spcBef", значение)

    @typhon_visible("Space after, a length such as Pt(6), or None. Assignable.")
    @_length_property
    def space_after(self) -> int | float | None:
        self.milieu.organism.stress(1)
        return self._интервал("a:spcAft")

    @space_after.setter
    def space_after(self, значение):
        self.milieu.organism.stress(1)
        self._задать_интервал("a:spcAft", значение)

    @typhon_visible("Line spacing: a float for multiples of a line (1.5) or a length, or "
                    "None. Assignable.")
    @_length_property
    def line_spacing(self) -> int | float | None:
        self.milieu.organism.stress(1)
        return self._интервал("a:lnSpc")

    @line_spacing.setter
    def line_spacing(self, значение):
        self.milieu.organism.stress(1)
        self._задать_интервал("a:lnSpc", значение)


@typhon_type
class ParagraphFont(TextFont):
    """Шрифт абзаца у python-pptx пишется в pPr/defRPr И (кегль, цвет, жирность) в каждый
    прогон абзаца — иначе PowerPoint показывает прогоны своим шрифтом. Делаем так же."""

    TYPHON_DESCRIPTION = (
        ("Default character formatting of a paragraph: name, size, bold, italic, underline,"
        " color.rgb. Applies to its runs too."))

    def __init__(self, milieu, rpr=None, абзац=None):
        super().__init__(milieu, rpr)
        self._абзац = абзац

    def _прогоны(self):
        return [TextFont(self.milieu, lambda создать, у=у: у)
                for у in [первый(р, "a:rPr") or добавить(р, эл("a:rPr", {"lang": "en-US"}), 0)
                          for р in дети(self._абзац._у, "a:r")]]

    def _задать_лог(self, имя, значение):
        super()._задать_лог(имя, значение)
        for ш in self._прогоны():
            TextFont._задать_лог(ш, имя, значение)

    @typhon_visible("Text color of the paragraph and its runs: color.rgb = RGBColor(...).")
    @property
    def color(self) -> "FillColor":
        self.milieu.organism.stress(1)
        return FillColor(self.milieu, self._rpr, _ПОРЯДОК_RPR_A,
                         [ш._rpr for ш in self._прогоны()])


for _имя_св in ("size", "name", "underline"):
    def _обёртка(имя):
        базовое = getattr(TextFont, имя)

        def поставить(self, значение):
            базовое.fset(self, значение)
            for ш in self._прогоны():
                базовое.fset(ш, значение)
        return property(базовое.fget, поставить)
    setattr(ParagraphFont, _имя_св, _обёртка(_имя_св))


@typhon_type
class TextFrame:
    TYPHON_QUALNAME = "pptx.text.text.TextFrame"
    TYPHON_DESCRIPTION = (
        ("Text of a shape: text, paragraphs, add_paragraph(), clear(), word_wrap, "
        "auto_size, vertical_anchor, margin_left/right/top/bottom."))

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._у)

    def __init__(self, milieu, презентация=None, часть=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть
        self._у = узел          # p:txBody или a:txBody

    def _абзацы(self):
        return дети(self._у, "a:p")

    def _тело(self):
        bp = первый(self._у, "a:bodyPr")
        if bp is None:
            bp = добавить(self._у, эл("a:bodyPr"), 0)
        return bp

    @typhon_visible("All text, paragraphs joined by \\n. Assigning replaces it; \\n starts a "
                    "new paragraph.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        return "\n".join(_текст_абзаца_a(п) for п in self._абзацы())

    @text.setter
    def text(self, значение):
        self.milieu.organism.stress(1)
        текст = "" if значение is None else str(значение)
        self.clear()
        части = текст.split("\n")
        первый_абз = self._абзацы()[0]
        TextParagraph(self.milieu, self._пр, self._часть, первый_абз).text = части[0]
        for кусок in части[1:]:
            self.add_paragraph().text = кусок

    @typhon_visible("Paragraphs as a list.")
    @property
    def paragraphs(self) -> list:
        self.milieu.organism.stress(1)
        return [TextParagraph(self.milieu, self._пр, self._часть, у) for у in self._абзацы()]

    @typhon_visible("Add an empty paragraph at the end. Returns it.")
    def add_paragraph(self) -> "TextParagraph":
        self.milieu.organism.stress(1)
        п = добавить(self._у, эл("a:p"))
        return TextParagraph(self.milieu, self._пр, self._часть, п)

    @typhon_visible("Remove all text, leaving one empty paragraph.")
    def clear(self) -> None:
        self.milieu.organism.stress(1)
        абзацы = self._абзацы()
        for п in абзацы[1:]:
            убрать(п)
        if абзацы:
            for д in list(дети(абзацы[0])):
                if _имя_тега(д) in ("a:r", "a:br", "a:fld"):
                    убрать(д)
        else:
            добавить(self._у, эл("a:p"))

    @typhon_visible("Whether lines wrap at the shape edge: True, False or None. Assignable.")
    @property
    def word_wrap(self) -> bool | None:
        self.milieu.organism.stress(1)
        з = атр(первый(self._у, "a:bodyPr"), "wrap")
        return None if з is None else з == "square"

    @word_wrap.setter
    def word_wrap(self, значение):
        self.milieu.organism.stress(1)
        задать(self._тело(), "wrap", None if значение is None else ("square" if значение
                                                                     else "none"))

    @typhon_visible("Auto-size: MSO_AUTO_SIZE.NONE, SHAPE_TO_FIT_TEXT, TEXT_TO_FIT_SHAPE.")
    @property
    def auto_size(self) -> int | None:
        self.milieu.organism.stress(1)
        bp = первый(self._у, "a:bodyPr")
        if bp is None:
            return None
        for тег, з in (("a:noAutofit", 0), ("a:spAutoFit", 1), ("a:normAutofit", 2)):
            if первый(bp, тег) is not None:
                return з
        return None

    @auto_size.setter
    def auto_size(self, значение):
        self.milieu.organism.stress(1)
        choices = {0: "a:noAutofit", 1: "a:spAutoFit", 2: "a:normAutofit"}
        if значение is not None and значение not in choices:
            _отказ("auto_size must be an MSO_AUTO_SIZE value")
        bp = self._тело()
        for тег in choices.values():
            for у in дети(bp, тег):
                убрать(у)
        if значение is not None:
            по_порядку(bp, choices[значение], ("a:prstTxWarp", *choices.values(),
                                               "a:scene3d", "a:sp3d", "a:flatTx", "a:extLst"))

    @typhon_visible("Vertical anchor: MSO_ANCHOR.TOP, MIDDLE, BOTTOM or None.")
    @property
    def vertical_anchor(self) -> int | None:
        self.milieu.organism.stress(1)
        return {"t": 1, "ctr": 3, "b": 4}.get(атр(первый(self._у, "a:bodyPr"), "anchor"))

    @vertical_anchor.setter
    def vertical_anchor(self, значение):
        self.milieu.organism.stress(1)
        задать(self._тело(), "anchor", None if значение is None else
               {1: "t", 3: "ctr", 4: "b"}.get(значение, "t"))

    def _поле(имя, атрибут, умолч):                      # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            з = атр(первый(self._у, "a:bodyPr"), атрибут)
            return int(з) if з is not None else умолч

        def поставить(self, значение):
            self.milieu.organism.stress(1)
            задать(self._тело(), атрибут, None if значение is None else
                   str(_длина(значение, имя)))
        получить.__annotations__ = {"return": "int"}
        return typhon_visible("Inner margin %s as a length. Assignable." % имя.split("_")[1])(
            _length_property(получить, поставить))

    margin_left = _поле("margin_left", "lIns", 91440)
    margin_right = _поле("margin_right", "rIns", 91440)
    margin_top = _поле("margin_top", "tIns", 45720)
    margin_bottom = _поле("margin_bottom", "bIns", 45720)
    del _поле

    def _fit_cell_geometry(self, holder, org):
        row = holder.parent
        table = row.parent
        frame = table
        while frame is not None and _имя_тега(frame) != "p:graphicFrame":
            frame = frame.parent
        if frame is None:
            _отказ("fit_text needs the table's graphic frame")
        extent = первый(_xfrm_фигуры(frame), "a:ext")
        rows, widths, heights = _viz.dml_table_grid(
            table, int(атр(extent, "cx", "0")) / EMU_PT,
            int(атр(extent, "cy", "0")) / EMU_PT, org.budget)
        ri = rows.index(row)
        cells = _viz.dml_table_cells(дети(row, "a:tc"), ri, len(rows), len(widths), org.budget)
        for cell, ci, end_col, end_row, covered in cells:
            if cell is holder and not covered:
                ctx = {"body_pr": _viz.dml_cell_body_pr(cell, self._у, org.budget),
                       "levels": _viz.table_text_levels(self._у, None, org.budget)}
                return sum(widths[ci:end_col]), sum(heights[ri:end_row]), ctx, None
        _отказ("fit_text needs a visible table cell; use the origin of a merged range")

    def _fit_geometry(self, org):
        package = self._пр._живой()
        holder = self._у.parent
        if _имя_тега(holder) == "a:tc":
            return self._fit_cell_geometry(holder, org)

        role = package.корень(self._часть).local()
        layout = package.пакет.related_part(self._часть, "slideLayout") if role == "sld" else None
        master = package.пакет.related_part(layout or self._часть,
                                            "notesMaster" if role == "notes" else "slideMaster")
        own = _viz.placeholder_of_shape(holder)
        matches = []
        shape = holder
        if own is not None:
            chains = [[ph for node in _фигуры_части(package, part)
                       if (ph := _viz.placeholder_of_shape(node)) is not None] for part in (layout, master)]
            matches = _viz.placeholder_chain(own, chains)
            shape = _viz.clone_shape_node(holder, org.budget)
            _viz.apply_inherited_shape(shape, _viz.resolve_placeholder_shape(own, chains), org.budget)
        rect = _viz._rect_of(shape)
        if rect is None:
            _отказ("fit_text needs a text frame with a width and height")
        _, _, width, height = rect
        defaults = _viz.parse_list_styles(self._пр._корень(), "defaultTextStyle", budget=org.budget)
        levels = _viz.pptx_text_levels(defaults, package.корень(master) if master else None,
                                       own.type if own else None, matches, holder, org.budget)
        body = _viz.pptx_body_properties(holder, matches, org.budget)
        _, _, outline = _viz.dml_shape_outline(первый(shape, "p:spPr"), width, height, org)
        return width, height, {"body_pr": body, "levels": levels}, outline

    def _fit_properties(self, body):
        for para in дети(body, "a:p"):
            ppr = первый(para, "a:pPr") or добавить(para, эл("a:pPr"), 0)
            yield по_порядку(ppr, "a:defRPr", _ПОРЯДОК_PPR_A)
            for run in дети(para):
                if _имя_тега(run) in ("a:r", "a:fld", "a:br"):
                    yield первый(run, "a:rPr") or добавить(run, эл("a:rPr"), 0)
            yield первый(para, "a:endParaRPr") or добавить(para, эл("a:endParaRPr"))

    def _fit_font(self, props, family, size, bold, italic):
        for rpr in props:
            font = TextFont(self.milieu, lambda create: rpr)
            font.name = family
            font.size = size * EMU_PT
            font.bold = bold
            font.italic = italic

    @typhon_visible("Fit all text at the largest whole point size up to max_size using the slide renderer. "
                    "Sets word_wrap=True and auto_size=NONE. Uses built-in font metrics; font_file is unsupported.")
    def fit_text(self, font_family: str = "Calibri", max_size: int = 18, bold: bool = False,
                 italic: bool = False, font_file: str = None) -> None:
        self.milieu.organism.stress(1)
        if self._у.find_ns(_XML_NS_MAP["m"], "oMath") is not None:
            _отказ("fit_text cannot measure an embedded equation; size this frame directly")
        number_field = any((field.get("type") or "").startswith("slidenum")
                           for field in self._у.iter_ns(_XML_NS_MAP["a"], "fld"))
        if not number_field and not self.text:
            return
        if font_file is not None:
            _отказ("fit_text uses built-in font metrics; omit font_file and specify font_family")
        if type(max_size) is not int or not 1 <= max_size <= 4000:
            _отказ("fit_text max_size must be a whole number from 1 to 4000 points")
        if not isinstance(font_family, str) or not font_family.strip():
            _отказ("fit_text font_family must be a non-empty typeface name")
        # Trial layouts release their scratch memory together. Parts opened lazily
        # while resolving a master remain owned and charged by the document.
        org = _viz.RenderOrg(_Мост(self.milieu.organism))
        with org.scope():
            width, height, ctx, outline = self._fit_geometry(org)
            if number_field:
                order = self._пр._части_списка(self._пр._главная, "slide", "sldIdLst", "sldId")
                if self._часть in order:
                    ctx["fields"] = {"slidenum": order.index(self._часть) + 1}
            ctx["legacy_full_baseline"] = True
            ctx["body_pr"].update(wrap=True, font_scale=1.0, ln_reduction=0.0)
            candidate = _viz.clone_shape_node(self._у, org.budget)
            props = list(self._fit_properties(candidate))
            self._fit_font(props, font_family, max_size, bold, italic)
            low, high, best = 1, max_size, 0
            size = max_size
            while low <= high:
                for rpr in props:
                    org.stress(1)
                    задать(rpr, "sz", str(100 * size))
                with org.scope():
                    fits = _либа(_viz.dml_text_fits, candidate, width, height, ctx, outline, org)
                if fits:
                    best, low = size, size + 1
                else:
                    high = size - 1
                size = (low + high) // 2
        if not best:
            _отказ("fit_text cannot fit the text at 1 point; enlarge the frame or reduce its text or margins")
        self._fit_font(self._fit_properties(self._у), font_family, best, bold, italic)
        self.word_wrap = True
        self.auto_size = 0


# ── фигуры ──

def _xfrm_фигуры(узел):
    """a:xfrm/p:xfrm фигуры (или None)."""
    if _имя_тега(узел) == "p:graphicFrame":
        return первый(узел, "p:xfrm")
    пр = первый(узел, "p:spPr") or первый(узел, "p:grpSpPr")
    return первый(пр, "a:xfrm") if пр is not None else None


def _ph(узел):
    nv = первый(узел, "p:nvSpPr") or первый(узел, "p:nvPicPr") or \
        первый(узел, "p:nvGraphicFramePr")
    nvpr = первый(nv, "p:nvPr") if nv is not None else None
    return первый(nvpr, "p:ph") if nvpr is not None else None


def _cnvpr(узел):
    for тег in ("p:nvSpPr", "p:nvPicPr", "p:nvGraphicFramePr", "p:nvGrpSpPr", "p:nvCxnSpPr"):
        nv = первый(узел, тег)
        if nv is not None:
            return первый(nv, "p:cNvPr")
    return None


@typhon_type
class AdjustmentCollection:
    """Регулировки предустановленной геометрии DrawingML."""
    TYPHON_DESCRIPTION = "Indexed geometry adjustments. Read or assign normalized values, or reset(index) to restore the preset default."

    def __init__(self, milieu, geometry=None, document=None):
        self._document = document
        self.milieu = milieu
        self._typhon_handle = None
        self._geometry = geometry

    def _defaults(self):
        self.milieu.organism.stress(1)
        if self._document is not None and self._geometry is not None:
            self._document._живой().владелец(self._geometry)
        preset = атр(self._geometry, "prst")
        return _viz.shape_def(preset).get("av", []) if preset else []

    def _entry(self, index):
        if type(index) is not int:
            _не_тот_тип("adjustment index must be an integer")
        name, default = _элемент_списка(self._defaults(), index, "adjustment index out of range")
        items = первый(self._geometry, "a:avLst")
        entry = next((gd for gd in дети(items, "a:gd") if атр(gd, "name") == name), None) if items is not None else None
        return name, default, items, entry

    @typhon_len
    def __len__(self):
        return len(self._defaults())

    @typhon_getitem
    def __getitem__(self, index):
        _, default, _, entry = self._entry(index)
        formula = атр(entry, "fmla", default).split()
        if len(formula) != 2 or formula[0] != "val":
            _отказ("adjustment has a non-literal formula")
        return int(formula[1]) / 100000

    @typhon_setitem
    def __setitem__(self, index, value):
        name, _, items, entry = self._entry(index)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            _не_тот_тип("adjustment must be a number")
        formula = "val %d" % round(value * 100000)
        if items is None:
            items = добавить(self._geometry, эл("a:avLst"), 0)
        if entry is None:
            entry = добавить(items, эл("a:gd", {"name": name}))
        задать(entry, "fmla", formula)

    @typhon_visible("Restore one adjustment to its preset default.")
    def reset(self, index: int) -> None:
        _, _, _, entry = self._entry(index)
        if entry is not None:
            убрать(entry)


def _drawing_descendants(root, budget):
    """Обход действующей ветви без изменения редактируемого дерева."""
    understood = {_XML_NS_MAP[p] for p in ("wps", "wpg", "wpc", "a", "xdr", "pic", "a14")}
    stack = [root]
    while stack:
        node = stack.pop()
        budget.stress(len(node.children) + 1)
        if node.matches(_XML_NS_MAP["mc"], "AlternateContent"):
            branch = next((child for child in дети(node, "mc:Choice")
                           if all(child.ns_map().get(p) in understood
                                  for p in атр(child, "Requires", "").split())), None)
            branch = branch if branch is not None else первый(node, "mc:Fallback")
            if branch is not None:
                stack.append(branch)
        else:
            yield node
            stack.extend(reversed(node.elements()))


def _connection_site(geometry, bounds, transform, index):
    preset = атр(geometry, "prst")
    guides = {}
    values = первый(geometry, "a:avLst")
    for gd in дети(values, "a:gd") if values is not None else ():
        formula = атр(gd, "fmla", "").split()
        if len(formula) == 2 and formula[0] == "val":
            guides[атр(gd, "name")] = int(formula[1])
    points = _viz.connection_points(preset, bounds[2], bounds[3], guides)
    if type(index) is not int or not 0 <= index < len(points):
        _отказ("invalid connection site for %s (%d sites)" % (preset, len(points)))
    xf = transform
    return _viz.shape_connection_point(bounds, index, int(атр(xf, "rot", "0")) / 60000.0,
        bool(_viz.xml_bool(атр(xf, "flipH"))), bool(_viz.xml_bool(атр(xf, "flipV"))), preset, guides)


def _bound_connector_frame(node, bounds, position, begin, budget):
    data = _viz.parse_connector(node, budget=budget)
    data.rect = bounds
    path = _viz.connector_path(data)
    if not path:
        _отказ("connector has no editable preset path")
    start, end = (position, path[-1]) if begin else (path[0], position)
    return _viz.connector_frame(start, end, data.rotation)


def _write_sheet_anchor(anchor, grid, rect):
    """Сохранить привязку к ячейкам при смене геометрии."""
    x, y, w, h = rect
    pos = первый(anchor, "xdr:pos")
    ext = первый(anchor, "xdr:ext")
    if pos is not None:
        задать(pos, "x", str(x))
        задать(pos, "y", str(y))
    if ext is not None:
        задать(ext, "cx", str(w))
        задать(ext, "cy", str(h))
    for tag, px, py in (("xdr:from", x, y), ("xdr:to", x+w, y+h)):
        marker = первый(anchor, tag)
        if marker is None:
            continue
        for axis, coord, origin in (("col", px, grid.col_x), ("row", py, grid.row_y)):
            cell = первый(marker, "xdr:" + axis)
            number = int(_ooxml.text_of(cell))
            offset = по_порядку(marker, "xdr:" + axis + "Off",
                                ("xdr:col", "xdr:colOff", "xdr:row", "xdr:rowOff"))
            offset.children.clear()
            добавить(offset, текст_узел(str(coord - round(origin(number + 1) * EMU_PT))))


def _write_connection_site(transform, flip_h, flip_v, nv, begin, target_id, index):
    задать(transform, "flipH", "1" if flip_h else None)
    задать(transform, "flipV", "1" if flip_v else None)
    site = по_порядку(nv, "a:stCxn" if begin else "a:endCxn",
                     ("a:cxnSpLocks", "a:stCxn", "a:endCxn", "a:extLst"))
    задать(site, "id", str(target_id))
    задать(site, "idx", str(index))


@typhon_type
class DrawingShape:
    TYPHON_DESCRIPTION = "An editable native Word or Excel drawing object. Inspect preset, shape_id, adjustments and element."
    element = _xml_property(lambda obj: obj._document, lambda obj: obj._node)

    def __init__(self, milieu, document=None, node=None, sheet=None):
        self._sheet = sheet
        self.milieu = milieu
        self._typhon_handle = None
        self._document = document
        self._node = node

    def _geometry(self):
        self._document._живой().владелец(self._node)
        props = self._node.first_ns(self._node.ns(), "spPr")
        return первый(props, "a:prstGeom")

    @typhon_visible("DrawingML preset name such as ellipse or bentConnector3.")
    @property
    def preset(self) -> str:
        return атр(self._geometry(), "prst", "")

    @typhon_visible("Native object ID within its drawing.")
    @property
    def shape_id(self) -> int:
        self._document._живой().владелец(self._node)
        identity = self._node.find_ns(self._node.ns(), "cNvPr")
        return int(атр(identity, "id", "0"))

    @typhon_visible("Indexed adjustments. Set adjustments[i] or call adjustments.reset(i).")
    @property
    def adjustments(self) -> "AdjustmentCollection":
        return AdjustmentCollection(self.milieu, self._geometry(), self._document)

    def _sp_properties(self, create):
        self._document._живой().владелец(self._node)
        return self._node.first_ns(self._node.ns(), "spPr")

    @typhon_visible("Outline, arrows and dash patterns. See office_lines.")
    @property
    def line(self) -> "LineFormat":
        self.milieu.organism.stress(1)
        return LineFormat(self.milieu, self._sp_properties)

    @typhon_visible("Rotation in degrees. For a three-segment elbow with a horizontal middle, set 90 before attaching both ends.")
    @property
    def rotation(self) -> float:
        xf = первый(self._sp_properties(False), "a:xfrm")
        return int(атр(xf, "rot", "0")) / 60000.0

    @rotation.setter
    def rotation(self, value):
        degrees = _число(value, "rotation")
        props = self._sp_properties(True)
        if props is None:
            _отказ("drawing shape has no shape properties")
        xf = по_порядку(props, "a:xfrm", _ПОРЯДОК_SPPR)
        задать(xf, "rot", str(_ooxml.deg60k(degrees)))

    def _container(self):
        parent = self._node.parent
        return parent.parent if parent.ns() == _XML_NS_MAP["xdr"] and parent.local().endswith("Anchor") else parent

    def _connect(self, shape, index, begin):
        geo = self._geometry()
        target_geo = shape._geometry()
        if self._container() is not shape._container():
            _отказ("target shape must belong to the same drawing container")
        nv = первый(self._node, "wps:cNvCnPr") or первый(первый(self._node, "xdr:nvCxnSpPr"), "xdr:cNvCxnSpPr")
        if nv is None or geo is None or target_geo is None:
            _отказ("binding requires a preset connector and preset target shape")
        transform = первый(geo.parent, "a:xfrm")
        target_xf = первый(target_geo.parent, "a:xfrm")
        anchor = self._node.parent
        sheet_anchor = anchor.ns() == _XML_NS_MAP["xdr"] and anchor.local().endswith("Anchor")
        grid = None
        target_anchor = shape._node.parent
        cell_anchors = ("oneCellAnchor", "twoCellAnchor")
        if any(n.ns() == _XML_NS_MAP["xdr"] and n.local() in cell_anchors for n in (anchor, target_anchor)):
            package = self._document._живой()
            styles = self._document._часть_вида("styles")
            table = _viz.parse_styles(package.дерево(styles) if styles else None, package.мост)
            grid = _viz.parse_sheet_geometry(self._sheet._дерево(), _viz._max_digit_px(table), budget=package.мост)
        def local_bounds(xf, parent):
            off, ext = первый(xf, "a:off"), первый(xf, "a:ext")
            if off is not None and ext is not None:
                return tuple(int(атр(n, k)) for n, k in ((off, "x"), (off, "y"), (ext, "cx"), (ext, "cy")))
            if parent.ns() == _XML_NS_MAP["xdr"] and parent.local().endswith("Anchor"):
                box = _viz.sheet_anchor_box(parent, grid)
                if box is not None:
                    return tuple(round(v * EMU_PT) for v in box)
            _отказ("drawing bounds are missing")
        target_bounds = local_bounds(target_xf, target_anchor)
        position = _connection_site(target_geo, target_bounds, target_xf, index)
        rect, flip_h, flip_v = _bound_connector_frame(self._node, local_bounds(transform, anchor),
                                                     position, begin, self._document._живой().мост)
        target_id = shape.shape_id
        if transform is None:
            transform = добавить(geo.parent, эл("a:xfrm"), 0)
        off = по_порядку(transform, "a:off", ("a:off", "a:ext"))
        ext = по_порядку(transform, "a:ext", ("a:off", "a:ext"))
        for node, key, value in zip((off, off, ext, ext), ("x", "y", "cx", "cy"), rect):
            задать(node, key, str(value))
        if sheet_anchor:
            _write_sheet_anchor(anchor, grid, rect)
        _write_connection_site(transform, flip_h, flip_v, nv, begin, target_id, index)

    @typhon_visible("Bind the start of this connector to a numbered site on a drawing shape.")
    def begin_connect(self, shape: "DrawingShape", cxn_pt_idx: int) -> None:
        self._connect(shape, cxn_pt_idx, True)

    @typhon_visible("Bind the end of this connector to a numbered site on a drawing shape.")
    def end_connect(self, shape: "DrawingShape", cxn_pt_idx: int) -> None:
        self._connect(shape, cxn_pt_idx, False)


@typhon_type
class DrawingShapes:
    TYPHON_DESCRIPTION = "Word canvas or worksheet drawing. Read shapes in order and add native connectors. Coordinates are in EMU."

    def __init__(self, milieu, document=None, node=None, sheet=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._document = document
        self._canvas = node
        self._sheet = sheet

    def _root(self, create=False):
        package = self._document._живой()
        if self._sheet is None:
            package.владелец(self._canvas)
            return self._canvas
        sheet = self._sheet._корень()
        drawing = _спервый(sheet, "drawing")
        if drawing is not None:
            part = package.цель(self._sheet._часть, атр(drawing, "r:id"))
            if not part or not package.есть(part):
                _отказ("worksheet drawing relationship cannot be resolved")
            return package.корень(part)
        if not create:
            return None
        template, mime, role = _ooxml.part_spec("xlsx.drawing", n="%d")
        part = package.свободное_имя(template)
        fragment = package.пакет.new_fragment()
        rid = fragment.link_part(self._sheet._часть, role, part)
        fragment.add_part(part, mime, '<xdr:wsDr xmlns:xdr="%s" xmlns:a="%s"/>' %
                          (_XML_NS_MAP["xdr"], _XML_NS_MAP["a"]))
        package.пакет.attach_fragment(fragment)
        _спо_порядку(sheet, "drawing", _ПОРЯДОК_ЛИСТА, {"r:id": rid})
        return package.корень(part)

    def _items(self):
        root = self._root()
        if root is None:
            return []
        return [DrawingShape(self.milieu, self._document, n, self._sheet)
                for n in _drawing_descendants(root, self._document._живой().мост)
                if _имя_тега(n) in ("wps:wsp", "xdr:sp", "xdr:cxnSp")]

    @typhon_len
    def __len__(self):
        return len(self._items())

    @typhon_getitem
    def __getitem__(self, index):
        return _элемент_списка(self._items(), index, "drawing shape index out of range")

    @typhon_iter
    def _iter(self):
        return self._items()

    @typhon_visible("Add a free connector with a DrawingML preset, e.g. bentConnector3. Coordinates in EMU.")
    def add_connector(self, preset: str, begin_x: object, begin_y: object,
                      end_x: object, end_y: object) -> "DrawingShape":
        coords = [_длина(v, k) for v, k in zip((begin_x, begin_y, end_x, end_y),
                                               ("begin_x", "begin_y", "end_x", "end_y"))]
        if None in coords:
            _отказ("connector endpoints require four coordinates in EMU")
        sid = self._next_id()
        xml = _либа(_ooxml.connector, self._prefix(), sid, "Connector %d" % sid, preset,
                    coords[:2], coords[2:], budget=self._document._живой().мост)
        x, y, ex, ey = coords
        return self._insert(xml, (min(x, ex), min(y, ey), abs(ex-x), abs(ey-y)))

    @typhon_visible("Add a native preset shape, e.g. ellipse or rect. Position and size are in EMU.")
    def add_shape(self, preset: str, left: object, top: object, width: object, height: object) -> "DrawingShape":
        bounds = tuple(_длина(v, k) for v, k in zip((left, top, width, height), ("left", "top", "width", "height")))
        if None in bounds or min(bounds[2:]) < 0:
            _отказ("shape needs a position and nonnegative dimensions in EMU")
        if not _viz.shape_def(preset):
            _отказ("unknown DrawingML shape preset: " + preset)
        sid = self._next_id()
        xml = _ooxml.shape(self._prefix(), sid, "%s %d" % (preset, sid),
                           _ooxml.prst_geom(preset), _ooxml.xfrm_emu(*bounds),
                           fill=_ooxml.fill_solid(("scheme", "accent1")), budget=self._document._живой().мост)
        return self._insert(xml, bounds)

    def _prefix(self):
        return "wps" if self._sheet is None else "xdr"

    def _next_id(self):
        root = self._root()
        sid = 1
        for identity in root.iter_ns("*", "cNvPr") if root is not None else ():
            self.milieu.organism.stress(1)
            sid = max(sid, int(атр(identity, "id", "0")) + 1)
        return sid

    def _insert(self, xml, bounds):
        package = self._document._живой()
        node = _ooxml.parse(_ooxml.ensure_ns_declared(xml), package.мост).first_element()
        root = self._root(True)
        if self._sheet is not None:
            x, y, w, h = bounds
            item = эл("xdr:absoluteAnchor", None,
                      эл("xdr:pos", {"x": x, "y": y}),
                      эл("xdr:ext", {"cx": w, "cy": h}),
                      node, эл("xdr:clientData"))
        else:
            item = node
        tail = root.first_ns(root.ns(), "extLst")
        добавить(root, item, root.children.index(tail) if tail is not None else None)
        return DrawingShape(self.milieu, self._document, node, self._sheet)


@typhon_type
class Shape:
    """Фигура слайда: p:sp, p:pic, p:graphicFrame, p:grpSp, p:cxnSp."""

    TYPHON_QUALNAME = "pptx.shapes.autoshape.Shape"
    TYPHON_DESCRIPTION = (
        ("A shape on a slide: shape_id, name, shape_type, left, top, width, height, "
        "rotation, has_text_frame, text_frame, text, is_placeholder, placeholder_format, "
        "fill, line, has_table, table, has_chart, chart."))

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._у)

    def __init__(self, milieu, презентация=None, слайд=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._сл = слайд               # Slide или SlideLayout (у них есть _часть)
        self._у = узел

    @typhon_visible("Geometry adjustments, including connector bends. Read or set adjustments[0].")
    @property
    def adjustments(self) -> "AdjustmentCollection":
        self.milieu.organism.stress(1)
        return AdjustmentCollection(self.milieu, первый(первый(self._у, "p:spPr"), "a:prstGeom"), self._пр)

    # положение: своё, иначе — из макета (заполнитель наследует место)

    def _xfrm(self, создать=False):
        x = _xfrm_фигуры(self._у)
        if x is None and создать:
            if _имя_тега(self._у) == "p:graphicFrame":
                x = добавить(self._у, эл("p:xfrm"), 2)
            else:
                пр = первый(self._у, "p:spPr") or первый(self._у, "p:grpSpPr")
                x = по_порядку(пр, "a:xfrm", _ПОРЯДОК_SPPR)
            место = self._унаследованное()
            добавить(x, эл("a:off", {"x": str(место[0]), "y": str(место[1])}))
            добавить(x, эл("a:ext", {"cx": str(место[2]), "cy": str(место[3])}))
        return x

    def _унаследованное(self):
        """Место заполнителя: у макета, иначе у мастера (заголовок — к заголовку, прочее —
        к телу), как у python-pptx."""
        own = _viz.placeholder_of_shape(self._у)
        if own is None or not hasattr(self._сл, "_макет_узлы"):
            return (0, 0, 0, 0)
        levels = [self._сл._макет_узлы(), self._сл._мастер_узлы() if hasattr(self._сл, "_мастер_узлы") else []]
        chains = [[ph for node in nodes if (ph := _viz.placeholder_of_shape(node)) is not None]
                  for nodes in levels]
        rect = _viz.resolve_placeholder_rect(own, chains)
        return tuple(round(v * 12700) for v in rect) if rect else (0, 0, 0, 0)

    def _место(self):
        x = self._xfrm()
        if x is None:
            return self._унаследованное()
        off, ext = первый(x, "a:off"), первый(x, "a:ext")
        return (int(атр(off, "x", "0")), int(атр(off, "y", "0")),
                int(атр(ext, "cx", "0")), int(атр(ext, "cy", "0")))

    def _задать_место(self, i, значение):
        self.milieu.organism.stress(1)
        д = _длина(значение, ("left", "top", "width", "height")[i])
        x = self._xfrm(True)
        if i < 2:
            задать(первый(x, "a:off"), ("x", "y")[i], str(д))
        else:
            задать(первый(x, "a:ext"), ("cx", "cy")[i - 2], str(д))

    def _место_свойство(i, имя):                           # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            return self._место()[i]

        def поставить(self, значение):
            self._задать_место(i, значение)
        получить.__annotations__ = {"return": "int"}
        return typhon_visible("Shape %s as a length (EMU). Assignable." % имя)(
            _length_property(получить, поставить))

    left = _место_свойство(0, "left edge")
    top = _место_свойство(1, "top edge")
    width = _место_свойство(2, "width")
    height = _место_свойство(3, "height")
    del _место_свойство

    @typhon_visible("Shape id within the slide.")
    @property
    def shape_id(self) -> int:
        self.milieu.organism.stress(1)
        return int(атр(_cnvpr(self._у), "id", "0") or 0)

    @typhon_visible("Shape name such as 'Title 1' or 'TextBox 3'. Assignable.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return атр(_cnvpr(self._у), "name", "")

    @name.setter
    def name(self, значение):
        self.milieu.organism.stress(1)
        задать(_cnvpr(self._у), "name", str(значение))

    @typhon_visible("Kind of shape: an MSO_SHAPE_TYPE value (PLACEHOLDER 14, TEXT_BOX 17, "
                    "PICTURE 13, AUTO_SHAPE 1, TABLE 19, CHART 3, GROUP 6, LINE 9).")
    @property
    def shape_type(self) -> int | None:
        self.milieu.organism.stress(1)
        т = _имя_тега(self._у)
        if _ph(self._у) is not None:
            return 14
        if т == "p:pic":
            return 13
        if т == "p:grpSp":
            return 6
        if т == "p:cxnSp":
            return 9
        if т == "p:graphicFrame":
            uri = атр(self._у.find_all_ns(_XML_NS_MAP["a"], "graphicData")[0], "uri", "") \
                if self._у.find_all_ns(_XML_NS_MAP["a"], "graphicData") else ""
            return 19 if uri.endswith("/table") else (3 if uri.endswith("/chart") else None)
        nv = первый(первый(self._у, "p:nvSpPr") or эл("x"), "p:cNvSpPr")
        if nv is not None and атр(nv, "txBox") in ("1", "true"):
            return 17
        return 1

    @typhon_visible("Rotation in degrees, clockwise. Assignable.")
    @property
    def rotation(self) -> float:
        self.milieu.organism.stress(1)
        return int(атр(self._xfrm(), "rot", "0") or 0) / 60000.0

    @rotation.setter
    def rotation(self, значение):
        self.milieu.organism.stress(1)
        задать(self._xfrm(True), "rot", str(int(float(_число(значение, "rotation")) % 360 *
                                                  60000)))

    @typhon_visible("Whether the shape can hold text (has text_frame).")
    @property
    def has_text_frame(self) -> bool:
        self.milieu.organism.stress(1)
        return _имя_тега(self._у) == "p:sp"

    @typhon_visible("Text of the shape as a TextFrame. Refused for pictures, tables, charts.")
    @property
    def text_frame(self) -> "TextFrame":
        self.milieu.organism.stress(1)
        if _имя_тега(self._у) != "p:sp":
            _отказ("shape does not have a text frame")
        тело = первый(self._у, "p:txBody")
        if тело is None:
            тело = добавить(self._у, эл("p:txBody", None, эл("a:bodyPr"), эл("a:lstStyle"),
                                        эл("a:p")))
        return TextFrame(self.milieu, self._пр, self._сл._часть, тело)

    @typhon_visible("All text of the shape (text_frame.text). Assignable.")
    @property
    def text(self) -> str:
        return self.text_frame.text

    @text.setter
    def text(self, значение):
        self.text_frame.text = значение

    @typhon_visible("Whether the shape is a placeholder of its layout.")
    @property
    def is_placeholder(self) -> bool:
        self.milieu.organism.stress(1)
        return _ph(self._у) is not None

    @typhon_visible("Placeholder details: placeholder_format.idx and .type (PP_PLACEHOLDER).")
    @property
    def placeholder_format(self) -> "PlaceholderFormat":
        self.milieu.organism.stress(1)
        ph = _ph(self._у)
        if ph is None:
            _отказ("shape is not a placeholder")
        return PlaceholderFormat(self.milieu, ph)

    @typhon_visible("Fill of the shape: fill.solid(); fill.fore_color.rgb = RGBColor(...).")
    @property
    def fill(self) -> "FillFormat":
        self.milieu.organism.stress(1)
        return FillFormat(self.milieu, self._сппр)

    def _сппр(self, создать=True):
        self._пр._живой().владелец(self._у)
        if _имя_тега(self._у) == "p:graphicFrame":
            _отказ("graphicFrame has no shape outline or fill. Use the table cells or chart properties.")
        if _имя_тега(self._у) == "p:grpSp":
            _отказ("set the outline or fill on a child in group.shapes")
        пр = первый(self._у, "p:spPr")
        if пр is None and создать:
            пр = _insert_ordered(self._у, эл("p:spPr"), "p:spPr",
                                  ("p:nvSpPr", "p:nvPicPr", "p:nvCxnSpPr", "p:blipFill",
                                   "p:spPr", "p:style", "p:txBody", "p:extLst"))
        return пр

    @typhon_visible("Outline of the shape: line.color.rgb, line.width. See office_lines.")
    @property
    def line(self) -> "LineFormat":
        self.milieu.organism.stress(1)
        return LineFormat(self.milieu, self._сппр)

    @typhon_visible("Whether the shape is a table (then .table).")
    @property
    def has_table(self) -> bool:
        self.milieu.organism.stress(1)
        return bool(self._у.find_all_ns(_XML_NS_MAP["a"], "tbl"))

    @typhon_visible("The table of a table shape.")
    @property
    def table(self) -> "SlideTable":
        self.milieu.organism.stress(1)
        т = self._у.find_all_ns(_XML_NS_MAP["a"], "tbl")
        if not т:
            _отказ("shape does not contain a table")
        return SlideTable(self.milieu, self._пр, self._сл._часть, т[0])

    @typhon_visible("Whether the shape is a chart (then .chart).")
    @property
    def has_chart(self) -> bool:
        self.milieu.organism.stress(1)
        return bool(self._у.find_all_ns(_XML_NS_MAP["c"], "chart"))

    @typhon_visible("The chart of a chart shape.")
    @property
    def chart(self) -> "PptxChart":
        self.milieu.organism.stress(1)
        с = self._у.find_all_ns(_XML_NS_MAP["c"], "chart")
        if not с:
            _отказ("shape does not contain a chart")
        часть = self._пр._живой().цель(self._сл._часть, атр(с[0], "r:id"))
        return PptxChart(self.milieu, self._пр, часть)

    @typhon_visible("Shapes inside a group shape, as a list.")
    @property
    def shapes(self) -> list:
        self.milieu.organism.stress(1)
        if _имя_тега(self._у) != "p:grpSp":
            _отказ("only a group shape has shapes")
        shapes = SlideShapes(self.milieu, self._пр, self._сл)
        return [shapes._фигура(у) for у in дети(self._у)
                if _имя_тега(у) in _ТЕГИ_ФИГУР]


@typhon_type
class Connector(Shape):
    TYPHON_QUALNAME = "pptx.shapes.connector.Connector"
    TYPHON_DESCRIPTION = "An editable line. Bind its ends with begin_connect and end_connect, and move its bends with adjustments."

    def _connect(self, shape, index, begin):
        self.milieu.organism.stress(1)
        if not isinstance(shape, Shape) or self._у.parent is not shape._у.parent:
            _отказ("target shape must belong to the same drawing container")
        geometry = первый(первый(shape._у, "p:spPr"), "a:prstGeom")
        preset = атр(geometry, "prst")
        if preset is None:
            _отказ("target has no preset connection sites")
        bounds = shape._место()
        position = _connection_site(geometry, bounds, shape._xfrm(), index)
        bounds, flip_h, flip_v = _bound_connector_frame(self._у, self._место(), position, begin,
                                                       self._пр._живой().мост)
        nv = первый(первый(self._у, "p:nvCxnSpPr"), "p:cNvCxnSpPr")
        if nv is None:
            _отказ("connector lacks nonvisual connection properties")
        target_id = shape.shape_id
        for i, coord in enumerate(bounds):
            self._задать_место(i, coord)
        transform = self._xfrm()
        _write_connection_site(transform, flip_h, flip_v, nv, begin, target_id, index)

    @typhon_visible("Attach the beginning of the line to a numbered site on a shape.")
    def begin_connect(self, shape: "Shape", cxn_pt_idx: int) -> None:
        self._connect(shape, cxn_pt_idx, True)

    @typhon_visible("Attach the end of the line to a numbered site on a shape.")
    def end_connect(self, shape: "Shape", cxn_pt_idx: int) -> None:
        self._connect(shape, cxn_pt_idx, False)


_ТЕГИ_ФИГУР = ("p:sp", "p:pic", "p:graphicFrame", "p:grpSp", "p:cxnSp")
_ТИП_PH = {"title": 1, "body": 2, "ctrTitle": 3, "subTitle": 4, "dt": 16, "sldNum": 13,
           "ftr": 15, "obj": 7, "pic": 18, "chart": 8, "tbl": 12}


@typhon_type
class PlaceholderFormat:
    TYPHON_DESCRIPTION = "Placeholder details: idx (number) and type (PP_PLACEHOLDER)."

    def __init__(self, milieu, ph=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._ph = ph

    @typhon_visible("Placeholder number on the layout (0 is the title).")
    @property
    def idx(self) -> int:
        self.milieu.organism.stress(1)
        return int(атр(self._ph, "idx", "0") or 0)

    @typhon_visible("Placeholder kind: a PP_PLACEHOLDER value.")
    @property
    def type(self) -> int:
        self.milieu.organism.stress(1)
        return _ТИП_PH.get(атр(self._ph, "type", "obj"), 7)


@typhon_type
class FillFormat:
    TYPHON_QUALNAME = "pptx.dml.fill.FillFormat"
    TYPHON_DESCRIPTION = (
        "Fill: solid() then fore_color.rgb; background() for no fill; type.")

    def __init__(self, milieu, владелец=None, line=None):
        self._line = line
        self.milieu = milieu
        self._typhon_handle = None
        self._в = владелец

    @typhon_visible("Use a solid fill; then set fore_color.rgb.")
    def solid(self) -> None:
        self.milieu.organism.stress(1)
        if self._line is not None:
            self._line._edit("fill", "solidFill")
            return
        у = self._в(True)
        for т in ("a:noFill", "a:gradFill", "a:pattFill", "a:blipFill"):
            for д in дети(у, т):
                убрать(д)
        по_порядку(у, "a:solidFill", _ПОРЯДОК_SPPR)

    @typhon_visible("No fill: the shape becomes transparent.")
    def background(self) -> None:
        self.milieu.organism.stress(1)
        if self._line is not None:
            self._line._edit("fill", "noFill")
            return
        у = self._в(True)
        for т in ("a:solidFill", "a:gradFill", "a:pattFill", "a:blipFill"):
            for д in дети(у, т):
                убрать(д)
        по_порядку(у, "a:noFill", _ПОРЯДОК_SPPR)

    @typhon_visible("Color of a solid fill: fore_color.rgb = RGBColor(...).")
    @property
    def fore_color(self) -> "FillColor":
        self.milieu.organism.stress(1)
        return FillColor(self.milieu, self._в, _ПОРЯДОК_SPPR, line=self._line)

    @typhon_visible("Fill kind: 1 solid, 5 background (none), or None when inherited.")
    @property
    def type(self) -> int | None:
        self.milieu.organism.stress(1)
        у = self._в(False)
        if у is None:
            return None
        if первый(у, "a:solidFill") is not None:
            return 1
        if первый(у, "a:noFill") is not None:
            return 5
        if первый(у, "a:gradFill") is not None:
            return 3
        return None


# Numeric values and DrawingML tokens of python-pptx MSO_LINE_DASH_STYLE.
_LINE_PRESETS = (
    ("SOLID", "solid"), ("SQUARE_DOT", "sysDash"), ("ROUND_DOT", "sysDot"),
    ("DASH", "dash"), ("DASH_DOT", "dashDot"), ("DASH_DOT_DOT", "lgDashDotDot"),
    ("LONG_DASH", "lgDash"), ("LONG_DASH_DOT", "lgDashDot"),
)
MSO_LINE_DASH_STYLE = _перечень(
    "MSO_LINE_DASH_STYLE", "PowerPoint line dash styles, also available as MSO_LINE.",
    _члены("Line style: %s.", **{name: i for i, (name, _) in enumerate(_LINE_PRESETS, 1)},
           DASH_STYLE_MIXED=-2))


@typhon_type
class LineFormat:
    TYPHON_QUALNAME = "pptx.dml.line.LineFormat"
    TYPHON_DESCRIPTION = "Office outline. See office_lines for width, dashes, bands, joins, arrows and resets."

    def __init__(self, milieu, сппр=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._сппр = сппр

    def _ln(self, создать=False):
        return первый(self._сппр(создать), "a:ln")

    @staticmethod
    def _empty(ln):
        return not ln.children and all(k == "xmlns" or k.startswith("xmlns:") for k, _ in ln.attrs)

    def _edit(self, key, value):
        old = self._ln()
        empty = old is not None and self._empty(old)
        ln = _либа(_ooxml.edit_drawing_line, old, key, value, budget=self.milieu.organism)
        if ln is None:
            return
        if old is None:
            props = self._сппр(True)
            if props is None:
                _отказ("drawing shape has no shape properties")
            _insert_ordered(props, ln, "a:ln", _ПОРЯДОК_SPPR)
        elif not empty and self._empty(ln):
            убрать(ln)
        return ln

    def _property(key, description, default=None):
        def read(self) -> str | None:
            self.milieu.organism.stress(1)
            return _ooxml.drawing_line_value(self._ln(), key) or default

        def write(self, value):
            self._edit(key, value)
        return typhon_visible(description)(property(read, write))

    compound = _property("compound", "Band layout: sng, dbl, thickThin, thinThick or tri. None inherits.")
    alignment = _property("alignment", "Stroke alignment: ctr or in (inside a closed shape).")
    cap = _property("cap", "Dash ends: flat, rnd (round), sq (square).")
    join = _property("join", "Corner: round, bevel or miter. None inherits.")
    head_end = _property("head_end", "Start arrow: triangle, stealth, diamond, oval, arrow, none.", "none")
    tail_end = _property("tail_end", "End arrow: triangle, stealth, diamond, oval, arrow, none.", "none")
    head_width = _property("head_width", "Start arrow width: sm, med, lg.")
    head_length = _property("head_length", "Start arrow length: sm, med, lg.")
    tail_width = _property("tail_width", "End arrow width: sm, med, lg.")
    tail_length = _property("tail_length", "End arrow length: sm, med, lg.")
    del _property

    @typhon_visible("MSO_LINE preset, raw DrawingML token for extra styles, or None. Assign None to inherit.")
    @property
    def dash_style(self) -> int | str | None:
        self.milieu.organism.stress(1)
        token = атр(первый(self._ln(), "a:prstDash"), "val")
        return next((i for i, (_, t) in enumerate(_LINE_PRESETS, 1) if t == token), token)

    @dash_style.setter
    def dash_style(self, value):
        if type(value) is int:
            if not 1 <= value <= len(_LINE_PRESETS):
                _отказ("dash_style requires a writable MSO_LINE preset")
            value = _LINE_PRESETS[value - 1][1]
        self._edit("dash", value)

    @typhon_visible("List of (dash, gap) pairs in multiples of width, e.g. [(2, 1)]. Replaces dash_style.")
    @property
    def custom_dash(self) -> list | None:
        self.milieu.organism.stress(1)
        dash = первый(self._ln(), "a:custDash")
        if dash is None:
            return None
        result = []
        for pair in дети(dash, "a:ds"):
            self.milieu.organism.stress(1)
            result.append((_ooxml.attr_int(pair, "d", default=0) / 100000,
                           _ooxml.attr_int(pair, "sp", default=0) / 100000))
        return result

    @custom_dash.setter
    def custom_dash(self, value):
        self._edit("custom_dash", value)

    @typhon_visible("Miter limit ratio (at least 1). Setting it selects a miter join.")
    @property
    def miter_limit(self) -> float | None:
        self.milieu.organism.stress(1)
        node = первый(self._ln(), "a:miter")
        value = _ooxml.attr_int(node, "lim") if node is not None else None
        return None if value is None else value / 100000

    @miter_limit.setter
    def miter_limit(self, value):
        self._edit("miter_limit", value)

    @typhon_visible("Inherit one property: reset('width'), 'fill', 'dash', 'cap', 'compound', 'join', 'alignment', 'head' or 'tail'.")
    def reset(self, property: str) -> None:
        key = "dash" if property == "dash_style" else property
        self._edit(key, None)

    @typhon_visible("Line color. Assign color.rgb or color.theme_color.")
    @property
    def color(self) -> "FillColor":
        return self.fill.fore_color

    @typhon_visible("Local width as Length, zero if absent. Assign Pt(2) or None to inherit.")
    @_length_property
    def width(self) -> int:
        self.milieu.organism.stress(1)
        return int(атр(self._ln(), "w", "0") or 0)

    @width.setter
    def width(self, value):
        self._edit("width", value.emu if isinstance(value, Length) else value)

    @typhon_visible("Line fill. background() hides the line and arrowheads.")
    @property
    def fill(self) -> "FillFormat":
        self.milieu.organism.stress(1)
        return FillFormat(self.milieu, self._ln, line=self)


# ── таблица на слайде ──

@typhon_type
class SlideTable:
    TYPHON_DESCRIPTION = (
        "A table on a slide: cell(row, col), rows, columns, first_row, horz_banding.")

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._у)

    def __init__(self, milieu, презентация=None, часть=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть
        self._у = узел

    def _ячейка(self, тс):
        return SlideTableCell(self.milieu, self._пр, self._часть, тс)

    @typhon_visible("The cell at (row_idx, col_idx), from 0.")
    def cell(self, row_idx: int, col_idx: int) -> "SlideTableCell":
        self.milieu.organism.stress(1)
        try:
            return self._ячейка(дети(дети(self._у, "a:tr")[row_idx], "a:tc")[col_idx])
        except (IndexError, TypeError):
            raise FacadeRefusal("value", "list index out of range")

    @typhon_visible("Rows as a list: row.cells, row.height.")
    @property
    def rows(self) -> list:
        self.milieu.organism.stress(1)
        return [SlideTableRow(self.milieu, self, у) for у in дети(self._у, "a:tr")]

    @typhon_visible("Columns as a list: column.width.")
    @property
    def columns(self) -> list:
        self.milieu.organism.stress(1)
        return [SlideTableColumn(self.milieu, у) for у in
                дети(первый(self._у, "a:tblGrid"), "a:gridCol")]

    def _флаг(имя, описание):                              # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            return атр(первый(self._у, "a:tblPr"), имя) in ("1", "true")

        def поставить(self, значение):
            self.milieu.organism.stress(1)
            пр = первый(self._у, "a:tblPr") or добавить(self._у, эл("a:tblPr"), 0)
            задать(пр, имя, "1" if значение else None)
        получить.__annotations__ = {"return": "bool"}
        return typhon_visible(описание)(property(получить, поставить))

    first_row = _флаг("firstRow", "Whether the first row is styled as a header. Assignable.")
    first_col = _флаг("firstCol", "Whether the first column is styled. Assignable.")
    last_row = _флаг("lastRow", "Whether the last row is styled as totals. Assignable.")
    horz_banding = _флаг("bandRow", "Whether rows are banded. Assignable.")
    vert_banding = _флаг("bandCol", "Whether columns are banded. Assignable.")
    del _флаг


@typhon_type
class SlideTableRow:
    TYPHON_DESCRIPTION = "A row of a slide table: cells (a list) and height."

    element = _xml_property(lambda obj: obj._т._пр, lambda obj: obj._у)

    def __init__(self, milieu, таблица=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._т = таблица
        self._у = узел

    @typhon_visible("Cells of the row, as a list.")
    @property
    def cells(self) -> list:
        self.milieu.organism.stress(1)
        return [self._т._ячейка(тс) for тс in дети(self._у, "a:tc")]

    @typhon_visible("Row height as a length. Assignable.")
    @_length_property
    def height(self) -> int:
        self.milieu.organism.stress(1)
        return int(атр(self._у, "h", "0") or 0)

    @height.setter
    def height(self, значение):
        self.milieu.organism.stress(1)
        задать(self._у, "h", str(_длина(значение, "height")))


@typhon_type
class SlideTableColumn:
    TYPHON_DESCRIPTION = "A column of a slide table: width."

    def __init__(self, milieu, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._у = узел

    @typhon_visible("Column width as a length. Assignable.")
    @_length_property
    def width(self) -> int:
        self.milieu.organism.stress(1)
        return int(атр(self._у, "w", "0") or 0)

    @width.setter
    def width(self, значение):
        self.milieu.organism.stress(1)
        задать(self._у, "w", str(_длина(значение, "width")))


@typhon_type
class SlideTableCell:
    TYPHON_DESCRIPTION = (
        ("A cell of a slide table: text, text_frame, fill, vertical_anchor, merge(other), "
        "margin_left/right/top/bottom."))

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._у)

    def __init__(self, milieu, презентация=None, часть=None, узел=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть
        self._у = узел

    def _тело(self):
        т = первый(self._у, "a:txBody")
        if т is None:
            т = добавить(self._у, эл("a:txBody", None, эл("a:bodyPr"), эл("a:lstStyle"),
                                     эл("a:p")), 0)
        return т

    def _tcpr(self, создать=True):
        у = первый(self._у, "a:tcPr")
        if у is None and создать:
            у = добавить(self._у, эл("a:tcPr"))
        return у

    @typhon_visible("Cell text. Assignable; \\n starts a new paragraph.")
    @property
    def text(self) -> str:
        return self.text_frame.text

    @text.setter
    def text(self, значение):
        self.text_frame.text = значение

    @typhon_visible("Text of the cell as a TextFrame.")
    @property
    def text_frame(self) -> "TextFrame":
        self.milieu.organism.stress(1)
        return TextFrame(self.milieu, self._пр, self._часть, self._тело())

    @typhon_visible("Fill of the cell: fill.solid(); fill.fore_color.rgb = RGBColor(...).")
    @property
    def fill(self) -> "FillFormat":
        self.milieu.organism.stress(1)
        return FillFormat(self.milieu, self._tcpr)

    @typhon_visible("Vertical anchor: MSO_ANCHOR.TOP, MIDDLE, BOTTOM or None.")
    @property
    def vertical_anchor(self) -> int | None:
        self.milieu.organism.stress(1)
        return {"t": 1, "ctr": 3, "b": 4}.get(атр(self._tcpr(False), "anchor"))

    @vertical_anchor.setter
    def vertical_anchor(self, значение):
        self.milieu.organism.stress(1)
        задать(self._tcpr(), "anchor", None if значение is None else
               {1: "t", 3: "ctr", 4: "b"}.get(значение, "t"))

    def _поле(имя, атрибут, умолч):                         # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            з = атр(self._tcpr(False), атрибут)
            return int(з) if з is not None else умолч

        def поставить(self, значение):
            self.milieu.organism.stress(1)
            задать(self._tcpr(), атрибут, str(_длина(значение, имя)))
        получить.__annotations__ = {"return": "int"}
        return typhon_visible("Inner margin %s as a length. Assignable."
                              % имя.split("_")[1])(_length_property(получить, поставить))

    margin_left = _поле("margin_left", "marL", 91440)
    margin_right = _поле("margin_right", "marR", 91440)
    margin_top = _поле("margin_top", "marT", 45720)
    margin_bottom = _поле("margin_bottom", "marB", 45720)
    del _поле

    @typhon_visible("Merge with another cell of the table: the rectangle between them "
                    "becomes one cell.")
    def merge(self, other_cell: "SlideTableCell") -> None:
        self.milieu.organism.stress(1)
        if not isinstance(other_cell, SlideTableCell):
            _не_тот_тип("merge() takes another cell of the same table")
        таблица = self._у.parent.parent
        if other_cell._у.parent is None or other_cell._у.parent.parent is not таблица:
            _отказ("cells to merge must belong to the same table")
        строки = дети(таблица, "a:tr")
        места = []
        for i, стр in enumerate(строки):
            for j, тс in enumerate(дети(стр, "a:tc")):
                if тс is self._у or тс is other_cell._у:
                    места.append((i, j))
        r0, r1 = min(i for i, _ in места), max(i for i, _ in места)
        c0, c1 = min(j for _, j in места), max(j for _, j in места)
        for i in range(r0, r1 + 1):
            for j, тс in enumerate(дети(строки[i], "a:tc")):
                if not c0 <= j <= c1:
                    continue
                for к in ("gridSpan", "rowSpan", "hMerge", "vMerge"):
                    задать(тс, к, None)
                if (i, j) == (r0, c0):
                    if c1 > c0:
                        задать(тс, "gridSpan", str(c1 - c0 + 1))
                    if r1 > r0:
                        задать(тс, "rowSpan", str(r1 - r0 + 1))
                else:
                    if j > c0:
                        задать(тс, "hMerge", "1")
                    if i > r0:
                        задать(тс, "vMerge", "1")

    @typhon_visible("Whether this cell is the top-left cell of a merged block.")
    @property
    def is_merge_origin(self) -> bool:
        self.milieu.organism.stress(1)
        return атр(self._у, "gridSpan") is not None or атр(self._у, "rowSpan") is not None

    @typhon_visible("Whether this cell is hidden under a merged block.")
    @property
    def is_spanned(self) -> bool:
        self.milieu.organism.stress(1)
        return атр(self._у, "hMerge") is not None or атр(self._у, "vMerge") is not None


# ── диаграммы (через Chart либы) ──

@typhon_type
class CategoryChartData:
    TYPHON_QUALNAME = "pptx.chart.data.CategoryChartData"
    TYPHON_DESCRIPTION = (
        "Data for shapes.add_chart(): CategoryChartData(), set categories (a list), then "
        "add_series(name, values).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._категории = []
        self._серии = []

    @typhon_constructor
    def _создать(self, number_format: str = "General") -> None:
        self.milieu.organism.stress(1)
        if number_format != "General":
            _отказ("this chart writer supports only General for chart number_format")


    @typhon_visible("Category labels as a list. Assignable.")
    @property
    def categories(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._категории)

    @categories.setter
    def categories(self, значение):
        self.milieu.organism.stress(1)
        if not isinstance(значение, (list, tuple)):
            _не_тот_тип("categories must be a list")
        число = len(значение)
        self.milieu.organism.stress(число)
        self._категории = list(значение)

    @typhon_visible("Add a series: add_series(name, values, number_format=None).")
    def add_series(self, name: str, values: list = (), number_format: str = None) -> None:
        self.milieu.organism.stress(1)
        if number_format not in (None, "General"):
            _отказ("this chart writer supports only General for series number_format")
        if not isinstance(values, (list, tuple)):
            _не_тот_тип("values must be a list of numbers")
        число = len(values)
        self.milieu.organism.stress(число)
        for в in values:
            if в is not None and (isinstance(в, bool) or not isinstance(в, (int, float))):
                _не_тот_тип("series values must be numbers or None")
        self._серии.append((str(name), list(values)))


def _спец_диаграммы(тип, данные, заголовок=None, легенда=None):
    if тип not in _ДИАГРАММА_ПО_ЗНАЧЕНИЮ:
        _отказ("chart type is restricted here: use COLUMN_CLUSTERED, COLUMN_STACKED, "
               "BAR_CLUSTERED, BAR_STACKED, LINE, LINE_MARKERS or PIE")
    if not isinstance(данные, CategoryChartData):
        _не_тот_тип("chart_data must be pptx.chart.data.CategoryChartData()")
    return {"тип": тип, "категории": list(данные._категории),
            "серии": [(и, list(з)) for и, з in данные._серии],
            "заголовок": заголовок, "легенда": легенда}


def _xml_диаграммы(пакет, спец, rid_данных):
    вид, направление, накопление = _ДИАГРАММА_ПО_ЗНАЧЕНИЮ[спец["тип"]]
    д = _ooxml.Chart(вид, title=спец["заголовок"])
    if вид == "line":
        д.markers = спец["тип"] == 65
    for имя, значения in спец["серии"]:
        точки = [(к, в if в is not None else 0) for к, в in
                 zip([str(к) for к in спец["категории"]], значения)]
        д.add_series(имя, точки)
    if направление:
        д.set_bar_direction(направление)
    if накопление:
        д.set_stacked(True)
    if спец["легенда"] is not None:
        д.set_legend(спец["легенда"])
    xml = _либа(д.to_xml, пакет.мост, rid_данных)
    данные = _либа(_ooxml.chart_embedded_xlsx, вид, спец["заголовок"], д.series, пакет.мост)
    return xml, данные


@typhon_type
class PptxChart:
    TYPHON_DESCRIPTION = (
        ("A chart: chart_type, has_title, chart_title, has_legend, legend.position. Series "
        "are set by the CategoryChartData given to add_chart()."))

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._пр._живой().корень(obj._часть))

    def __init__(self, milieu, презентация=None, часть=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть

    def _chart(self):
        return первый(self._пр._живой().корень(self._часть), "c:chart")

    def _child(self, tag, create=False):
        root = self._chart()
        if create:
            return по_порядку(root, tag, ["c:title", "c:autoTitleDeleted", "c:pivotFmts",
                             "c:view3D", "c:floor", "c:sideWall", "c:backWall", "c:plotArea",
                             "c:legend", "c:plotVisOnly", "c:dispBlanksAs", "c:showDLblsOverMax", "c:extLst"])
        return первый(root, tag)

    @typhon_visible("Chart kind: an XL_CHART_TYPE value.")
    @property
    def chart_type(self) -> int | None:
        self.milieu.organism.stress(1)
        root = self._chart()
        for tag, value in (("pieChart", 5), ("lineChart", 4), ("barChart", 51)):
            node = root.find_ns(_XML_NS_MAP["c"], tag)
            if node is not None:
                if tag == "barChart":
                    horizontal = атр(первый(node, "c:barDir"), "val") == "bar"
                    stacked = атр(первый(node, "c:grouping"), "val") == "stacked"
                    return (57 if horizontal else 51) + int(stacked)
                if tag == "lineChart" and атр(первый(node, "c:marker"), "val") in ("1", "true"):
                    return 65
                return value
        return None

    @typhon_visible("Whether the chart shows a title. Assignable.")
    @property
    def has_title(self) -> bool:
        self.milieu.organism.stress(1)
        return self._child("c:title") is not None

    @has_title.setter
    def has_title(self, значение):
        self.milieu.organism.stress(1)
        node = self._child("c:title", bool(значение))
        if node is not None and not значение:
            убрать(node)

    @typhon_visible("Chart title: chart_title.text_frame.text = 'Sales'.")
    @property
    def chart_title(self) -> "ChartTitle":
        self.milieu.organism.stress(1)
        return ChartTitle(self.milieu, self)

    @typhon_visible("Whether the chart shows a legend. Assignable.")
    @property
    def has_legend(self) -> bool:
        self.milieu.organism.stress(1)
        return self._child("c:legend") is not None

    @has_legend.setter
    def has_legend(self, значение):
        self.milieu.organism.stress(1)
        node = self._child("c:legend", bool(значение))
        if node is not None and not значение:
            убрать(node)

    @typhon_visible("The legend: legend.position (XL_LEGEND_POSITION), "
                    "legend.include_in_layout.")
    @property
    def legend(self) -> "ChartLegend":
        self.milieu.organism.stress(1)
        return ChartLegend(self.milieu, self)


@typhon_type
class ChartTitle:
    TYPHON_QUALNAME = "pptx.chart.chart.ChartTitle"
    TYPHON_DESCRIPTION = "A chart title: text_frame.text."

    def __init__(self, milieu, диаграмма=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = диаграмма

    @typhon_visible("Title text holder: text_frame.text (assignable).")
    @property
    def text_frame(self) -> "ChartTitle":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible("Title text. Assignable.")
    @property
    def text(self) -> str:
        self.milieu.organism.stress(1)
        title = self._д._child("c:title")
        return "".join(_текст_узла(n) for n in title.iter_ns(_A, "t")) if title else ""

    @text.setter
    def text(self, значение):
        self.milieu.organism.stress(1)
        title = self._д._child("c:title", True)
        tx = по_порядку(title, "c:tx", ["c:tx", "c:layout", "c:overlay", "c:spPr", "c:txPr", "c:extLst"])
        rich = первый(tx, "c:rich")
        if rich is None:
            for child in дети(tx):
                убрать(child)
            rich = добавить(tx, эл("c:rich", None, эл("a:bodyPr"), эл("a:lstStyle"), эл("a:p")))
        texts = list(rich.iter_ns(_A, "t"))
        if not texts:
            paragraph = первый(rich, "a:p") or добавить(rich, эл("a:p"))
            run = по_порядку(paragraph, "a:r", ["a:pPr", "a:r", "a:endParaRPr"])
            texts = [добавить(run, эл("a:t"))]
        for i, node in enumerate(texts):
            задать_текст(node, str(значение) if i == 0 else "")


@typhon_type
class ChartLegend:
    TYPHON_DESCRIPTION = "A chart legend: position (XL_LEGEND_POSITION), include_in_layout."

    def __init__(self, milieu, диаграмма=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = диаграмма

    @typhon_visible("Legend position: XL_LEGEND_POSITION.BOTTOM, LEFT, RIGHT, TOP. "
                    "Assignable.")
    @property
    def position(self) -> int:
        self.milieu.organism.stress(1)
        pos = первый(self._д._child("c:legend"), "c:legendPos")
        return {"b": -4107, "l": -4131, "r": -4152, "t": -4160, "tr": 2}.get(атр(pos, "val"), -4152)

    def _set(self, tag, val):
        legend = self._д._child("c:legend", True)
        node = по_порядку(legend, tag, ["c:legendPos", "c:legendEntry", "c:layout", "c:overlay", "c:spPr", "c:txPr", "c:extLst"])
        задать(node, "val", val)

    @position.setter
    def position(self, значение):
        self.milieu.organism.stress(1)
        values = {-4107: "b", -4131: "l", -4152: "r", -4160: "t", 2: "tr"}
        if значение not in values:
            _отказ("position must be an XL_LEGEND_POSITION value")
        self._set("c:legendPos", values[значение])

    @typhon_visible("Whether the legend overlays the plot area.")
    @property
    def include_in_layout(self) -> bool:
        self.milieu.organism.stress(1)
        return атр(первый(self._д._child("c:legend"), "c:overlay"), "val", "0") in ("1", "true")

    @include_in_layout.setter
    def include_in_layout(self, значение):
        self.milieu.organism.stress(1)
        self._set("c:overlay", "1" if значение else "0")


# ── слайды ──

def _дерево_фигур(корень):
    return корень.first_ns(_XML_NS_MAP["p"], "cSld").first_ns(_XML_NS_MAP["p"], "spTree")


def _новый_ид(дерево):
    иды = [int(атр(у, "id", "0") or 0) for у in дерево.find_all_ns(_XML_NS_MAP["p"], "cNvPr")]
    return max(иды + [1]) + 1


def _разобрать_фрагмент(пакет, xml):
    узел = _ooxml.parse('<p:x %s>%s</p:x>' % (_NS_P, xml), пакет.мост).first_element()
    return дети(узел)[0]


@typhon_type
class SlideShapes:
    """Фигуры слайда: дерево p:spTree."""

    TYPHON_QUALNAME = "pptx.shapes.shapetree.SlideShapes"
    TYPHON_DESCRIPTION = (
        "Shapes of a slide: title, add_textbox(), add_picture(), add_shape(), add_table(), "
        "add_chart(), placeholders. for shape in slide.shapes, slide.shapes[0] and "
        "len(slide.shapes) work.")

    def __init__(self, milieu, презентация=None, слайд=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._сл = слайд

    def _дерево(self):
        return _дерево_фигур(self._сл._корень())

    def _фигура(self, узел):
        тип = Connector if _имя_тега(узел) == "p:cxnSp" else Shape
        return тип(self.milieu, self._пр, self._сл, узел)

    def _вставить(self, xml):
        узел = _разобрать_фрагмент(self._пр._живой(), xml)
        добавить(self._дерево(), узел)
        return self._фигура(узел)

    def _место(self, left, top, width, height):
        return tuple(_длина(з, что) or 0 for з, что in
                     ((left, "left"), (top, "top"), (width, "width"), (height, "height")))

    def _все(self):
        return [self._фигура(у) for у in дети(self._дерево()) if _имя_тега(у) in _ТЕГИ_ФИГУР]

    @typhon_getitem
    def __getitem__(self, idx):
        self.milieu.organism.stress(1)
        return _элемент_списка(self._все(), idx, "shape index out of range")

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._все())

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return self._все()

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible("The title placeholder shape, or None.")
    @property
    def title(self) -> "Shape":
        self.milieu.organism.stress(1)
        for у in дети(self._дерево()):
            ph = _ph(у)
            if ph is not None and атр(ph, "type") in ("title", "ctrTitle"):
                return self._фигура(у)
        return None

    @typhon_visible("Placeholders: placeholders[1] by idx, for ph in placeholders.")
    @property
    def placeholders(self) -> "SlidePlaceholders":
        self.milieu.organism.stress(1)
        return self._сл.placeholders

    @typhon_visible("Add a text box: add_textbox(left, top, width, height). Returns the "
                    "Shape; write into shape.text_frame.")
    def add_textbox(self, left: object, top: object, width: object, height: object) -> "Shape":
        self.milieu.organism.stress(1)
        x, y, w, h = self._место(left, top, width, height)
        n = _новый_ид(self._дерево())
        return self._вставить(
            '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="TextBox %d"/><p:cNvSpPr txBox="1"/>'
            '<p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" '
            'cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
            '</p:spPr><p:txBody><a:bodyPr wrap="none"><a:spAutoFit/></a:bodyPr><a:lstStyle/>'
            '<a:p/></p:txBody></p:sp>' % (n, n - 1, x, y, w, h))

    @typhon_visible("Create a native connector between two points in EMU. Use MSO_CONNECTOR.STRAIGHT, ELBOW or CURVE. Optional preset selects a specific DrawingML path.")
    def add_connector(self, connector_type: int, begin_x: object, begin_y: object,
                      end_x: object, end_y: object, preset: str = None) -> "Connector":
        self.milieu.organism.stress(1)
        family = {1: "straight", 2: "elbow", 3: "curve"}.get(connector_type)
        if family is None:
            _отказ("connector_type must be STRAIGHT, ELBOW or CURVE")
        presets = _ooxml.CONNECTOR_PRESETS[family]
        if preset is None:
            preset = presets[0]
        elif preset not in presets:
            _отказ("supported presets for this connector type: " + ", ".join(presets))
        coords = [_длина(value, label) for value, label in
                  zip((begin_x, begin_y, end_x, end_y), ("begin_x", "begin_y", "end_x", "end_y"))]
        if None in coords:
            _отказ("connector endpoints require four coordinates in EMU")
        sid = _новый_ид(self._дерево())
        return self._вставить(_ooxml.connector(
            "p", sid, "Connector %d" % (sid - 1), preset, coords[:2], coords[2:],
            budget=self._пр._живой().мост))

    @typhon_visible(
        "Add an autoshape: add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height). "
        "Returns the Shape; it has a fill, a line and a text frame.")
    def add_shape(self, autoshape_type_id: int, left: object, top: object, width: object,
                  height: object) -> "Shape":
        self.milieu.organism.stress(1)
        prst = _PRST_ПО_ЗНАЧЕНИЮ.get(autoshape_type_id)
        if prst is None:
            _отказ("autoshape_type_id must be an MSO_SHAPE value")
        x, y, w, h = self._место(left, top, width, height)
        n = _новый_ид(self._дерево())
        return self._вставить(
            '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s %d"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            '<a:prstGeom prst="%s"><a:avLst/></a:prstGeom></p:spPr><p:style><a:lnRef idx="1">'
            '<a:schemeClr val="accent1"/></a:lnRef><a:fillRef idx="3"><a:schemeClr '
            'val="accent1"/></a:fillRef><a:effectRef idx="2"><a:schemeClr val="accent1"/>'
            '</a:effectRef><a:fontRef idx="minor"><a:schemeClr val="lt1"/></a:fontRef>'
            '</p:style><p:txBody><a:bodyPr rtlCol="0" anchor="ctr"/><a:lstStyle/><a:p>'
            '<a:pPr algn="ctr"/></a:p></p:txBody></p:sp>'
            % (n, _ИМЯ_ФИГУРЫ.get(prst, "Shape"), n - 1, x, y, w, h, prst))

    @typhon_visible(
        "Add a picture: add_picture(image_file, left, top, width=None, height=None). Give "
        "one size to keep the aspect ratio. SVG defaults to PNG. svg='vector' keeps both. Returns the Shape.")
    def add_picture(self, image_file: object, left: object, top: object, width: object = None,
                    height: object = None, svg: str = "raster") -> "Shape":
        self.milieu.organism.stress(1)
        пакет = self._пр._живой()
        x, y = _длина(left, "left") or 0, _длина(top, "top") or 0
        kind, data, vector, ширина, высота = _подготовить_рисунок(self.milieu, пакет, image_file, width, height, svg)
        blip = _связи_рисунка(пакет, self._сл._часть, kind, data, vector)
        n = _новый_ид(self._дерево())
        return self._вставить(
            '<p:pic><p:nvPicPr><p:cNvPr id="%d" name="Picture %d"/><p:cNvPicPr>'
            '<a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill>'
            '%s<a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr>'
            '<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom '
            'prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
            % (n, n - 1, blip, x, y, ширина, высота))

    @typhon_visible(
        "Add a table: add_table(rows, cols, left, top, width, height). Returns the Shape; "
        "its .table has cell(r, c).text.")
    def add_table(self, rows: int, cols: int, left: object, top: object, width: object,
                  height: object) -> "Shape":
        self.milieu.organism.stress(1)
        for з, что in ((rows, "rows"), (cols, "cols")):
            if isinstance(з, bool) or not isinstance(з, int) or з < 1:
                _не_тот_тип("%s must be a positive int" % что)
        self.milieu.organism.stress_magnitude(rows, БИТ_ДЛИНЫ)
        self.milieu.organism.stress(rows)
        self.milieu.organism.stress_magnitude(cols, БИТ_ДЛИНЫ)
        self.milieu.organism.stress(cols)
        x, y, w, h = self._место(left, top, width, height)
        n = _новый_ид(self._дерево())
        ячейка = ('<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p/></a:txBody><a:tcPr/>'
                  '</a:tc>')
        строки = "".join('<a:tr h="%d">%s</a:tr>' % (h // rows, ячейка * cols)
                         for _ in range(rows))
        сетка = "".join('<a:gridCol w="%d"/>' % (w // cols) for _ in range(cols))
        return self._вставить(
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="Table %d"/>'
            '<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr>'
            '<p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" '
            'cy="%d"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.'
            'org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1" bandRow="1"><a:tableStyleId>'
            '{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}</a:tableStyleId></a:tblPr><a:tblGrid>%s'
            '</a:tblGrid>%s</a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
            % (n, n - 1, x, y, w, h, сетка, строки))

    @typhon_visible(
        "Add a chart: add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, x, y, cx, cy, chart_data) "
        "with chart_data = pptx.chart.data.CategoryChartData(). Returns the Shape; its "
        ".chart has has_legend, legend, chart_title. The chart stays editable in PowerPoint.")
    def add_chart(self, chart_type: int, x: object, y: object, cx: object, cy: object,
                  chart_data: "CategoryChartData") -> "Shape":
        self.milieu.organism.stress(1)
        спец = _спец_диаграммы(chart_type, chart_data)
        пакет = self._пр._живой()
        часть = пакет.свободное_имя("ppt/charts/chart%d.xml")
        вложение = пакет.свободное_имя("ppt/embeddings/Microsoft_Excel_Worksheet%d.xlsx")
        X, Y, W, H = self._место(x, y, cx, cy)
        staged = пакет.пакет.new_fragment()
        rid_данных = staged.link_part(часть, "package", вложение)
        xml, данные = _xml_диаграммы(пакет, спец, rid_данных)
        staged.add_part(часть, _CT_CHART, xml)
        staged.add_part(вложение, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", данные)
        rid = staged.link_part(self._сл._часть, "chart", часть)
        пакет.пакет.attach_fragment(staged)
        n = _новый_ид(self._дерево())
        return self._вставить(
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="Chart %d"/>'
            '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="%d" '
            'y="%d"/><a:ext cx="%d" cy="%d"/></p:xfrm><a:graphic><a:graphicData '
            'uri="%s"><c:chart xmlns:c="%s" r:id="%s"/></a:graphicData></a:graphic>'
            '</p:graphicFrame>' % (n, n - 1, X, Y, W, H, _C, _C, rid))


def _фигуры_части(пакет, часть):
    if часть is None:
        return []
    return [у for у in дети(_дерево_фигур(пакет.корень(часть))) if _имя_тега(у) in _ТЕГИ_ФИГУР]


@typhon_type
class Slide:
    """Слайд: часть ppt/slides/slideN.xml."""

    TYPHON_QUALNAME = "pptx.slide.Slide"
    TYPHON_DESCRIPTION = (
        ("A slide: shapes, placeholders (by idx), slide_layout, slide_id, notes_slide, "
        "has_notes_slide, background."))

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._корень())

    def __init__(self, milieu, презентация=None, часть=None, ид=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть
        self._ид = ид

    def _корень(self):
        return self._пр._живой().корень(self._часть)

    def _макет(self):
        return self._пр._живой().пакет.related_part(self._часть, "slideLayout")

    def _макет_узлы(self):
        return _фигуры_части(self._пр._живой(), self._макет())

    def _мастер_узлы(self):
        пакет = self._пр._живой()
        макет = self._макет()
        мастер = пакет.пакет.related_part(макет, "slideMaster") if макет else None
        return _фигуры_части(пакет, мастер)

    @typhon_visible("Shapes of the slide: title, add_textbox, add_picture…; for shape in slide.shapes.")
    @property
    def shapes(self) -> "SlideShapes":
        self.milieu.organism.stress(1)
        return SlideShapes(self.milieu, self._пр, self)

    @typhon_visible("Placeholders: slide.placeholders[1].text = '...' (by idx), for ph in "
                    "slide.placeholders.")
    @property
    def placeholders(self) -> "SlidePlaceholders":
        self.milieu.organism.stress(1)
        итог = {}
        for у in дети(_дерево_фигур(self._корень())):
            ph = _ph(у)
            if ph is not None:
                итог[int(атр(ph, "idx", "0") or 0)] = Shape(self.milieu, self._пр, self, у)
        return SlidePlaceholders(self.milieu, итог)

    @typhon_visible("The layout this slide was made from.")
    @property
    def slide_layout(self) -> "SlideLayout":
        self.milieu.organism.stress(1)
        return SlideLayout(self.milieu, self._пр, self._макет())

    @typhon_visible("Unique id of the slide in the presentation.")
    @property
    def slide_id(self) -> int:
        self.milieu.organism.stress(1)
        return self._ид

    @typhon_visible("Slide name (usually empty).")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return атр(self._корень().first_ns(_XML_NS_MAP["p"], "cSld"), "name", "")

    def _часть_заметок(self, создать):
        пакет = self._пр._живой()
        for _r, тип, цель, _м in пакет.отношения(self._часть):
            if тип.endswith("/notesSlide"):
                return _путь_цели(self._часть, цель)
        if not создать:
            return None
        часть = пакет.свободное_имя("ppt/notesSlides/notesSlide%d.xml")
        пакет.новая_часть(часть, _ПРОЛОГ + '<p:notes %s><p:cSld><p:spTree>%s%s%s</p:spTree>'
                          '</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
                          '</p:notes>' % (_NS_P, _ДЕРЕВО_ПУСТОЕ,
                                          _xml_заполнителя("sldImg", None, 2),
                                          _xml_заполнителя("body", 1, 3)), _CT_NOTES)
        пакет.новое_отношение(часть, "slide", _ooxml.part_target(часть, self._часть))
        пакет.новое_отношение(self._часть, "notesSlide", _ooxml.part_target(self._часть, часть))
        return часть

    @typhon_visible("Whether the slide already has speaker notes.")
    @property
    def has_notes_slide(self) -> bool:
        self.milieu.organism.stress(1)
        return self._часть_заметок(False) is not None

    @typhon_visible("Speaker notes: notes_slide.notes_text_frame.text = '...'. Made on first "
                    "use.")
    @property
    def notes_slide(self) -> "NotesSlide":
        self.milieu.organism.stress(1)
        return NotesSlide(self.milieu, self._пр, self._часть_заметок(True))

    @typhon_visible("Slide background: background.fill.solid(); "
                    "background.fill.fore_color.rgb = RGBColor(...).")
    @property
    def background(self) -> "SlideBackground":
        self.milieu.organism.stress(1)
        return SlideBackground(self.milieu, self)


@typhon_type
class SlideBackground:
    TYPHON_DESCRIPTION = "Slide background: fill (solid(), fore_color.rgb)."

    def __init__(self, milieu, слайд=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._сл = слайд

    @typhon_visible("Fill of the background.")
    @property
    def fill(self) -> "FillFormat":
        self.milieu.organism.stress(1)

        def bgpr(создать=True):
            csld = self._сл._корень().first_ns(_XML_NS_MAP["p"], "cSld")
            bg = первый(csld, "p:bg")
            if bg is None:
                if not создать:
                    return None
                bg = добавить(csld, эл("p:bg"), 0)
            пр = первый(bg, "p:bgPr")
            if пр is None:
                if not создать:
                    return None
                for д in list(дети(bg)):
                    убрать(д)
                пр = добавить(bg, эл("p:bgPr", None, эл("a:noFill"), эл("a:effectLst")))
            return пр
        return FillFormat(self.milieu, bgpr)


@typhon_type
class NotesSlide:
    TYPHON_QUALNAME = "pptx.slide.NotesSlide"
    TYPHON_DESCRIPTION = "Speaker notes of a slide: notes_text_frame.text."

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._пр._живой().корень(obj._часть))

    def __init__(self, milieu, презентация=None, часть=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть

    @typhon_visible("Text of the notes as a TextFrame (notes_text_frame.text = '...').")
    @property
    def notes_text_frame(self) -> "TextFrame":
        self.milieu.organism.stress(1)
        дерево = _дерево_фигур(self._пр._живой().корень(self._часть))
        for у in дети(дерево, "p:sp"):
            ph = _ph(у)
            if ph is not None and атр(ph, "type") == "body":
                тело = первый(у, "p:txBody") or добавить(у, эл(
                    "p:txBody", None, эл("a:bodyPr"), эл("a:lstStyle"), эл("a:p")))
                return TextFrame(self.milieu, self._пр, self._часть, тело)
        return None


@typhon_type
class SlideLayout:
    TYPHON_QUALNAME = "pptx.slide.SlideLayout"
    TYPHON_DESCRIPTION = (
        ("A slide layout: name and placeholders (a list). Pass it to "
        "prs.slides.add_slide()."))

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._пр._живой().корень(obj._часть))

    def __init__(self, milieu, презентация=None, часть=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть

    def _макет_узлы(self):
        return []

    def _мастер_узлы(self):
        пакет = self._пр._живой()
        return _фигуры_части(пакет, пакет.пакет.related_part(self._часть, "slideMaster"))

    @typhon_visible("Master owning this layout. Follow slide_master.element.related_part_by_type('theme') for its theme.")
    @property
    def slide_master(self) -> "SlideMaster":
        пакет = self._пр._живой()
        часть = пакет.пакет.related_part(self._часть, "slideMaster")
        if not часть or not пакет.есть(часть):
            _отказ("layout %s has no slide master" % self._часть)
        return SlideMaster(self.milieu, self._пр, часть)

    @typhon_visible("Layout name such as 'Title Slide' or 'Blank'.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return атр(self._пр._живой().корень(self._часть).first_ns(_XML_NS_MAP["p"], "cSld"), "name", "")

    @typhon_visible("Placeholders of the layout, as a list of Shape.")
    @property
    def placeholders(self) -> list:
        self.milieu.organism.stress(1)
        дерево = _дерево_фигур(self._пр._живой().корень(self._часть))
        return [Shape(self.milieu, self._пр, self, у) for у in дети(дерево)
                if _ph(у) is not None]


@typhon_type
class SlidePlaceholders:
    TYPHON_QUALNAME = "pptx.shapes.shapetree.SlidePlaceholders"
    TYPHON_DESCRIPTION = (
        "Placeholders of a slide: placeholders[idx] by the placeholder's idx (1 is usually "
        "the body), for ph in placeholders, len(placeholders).")

    def __init__(self, milieu, по_номеру=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._п = dict(по_номеру or {})

    @typhon_getitem
    def __getitem__(self, idx):
        self.milieu.organism.stress(1)
        if isinstance(idx, bool) or not isinstance(idx, int):
            _не_тот_тип("placeholders are found by their idx, a whole number")
        if idx not in self._п:
            _отказ("no placeholder on this slide with this idx; the idx values are in "
                   "[ph.placeholder_format.idx for ph in slide.placeholders]")
        return self._п[idx]

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._п)

    @typhon_contains
    def __contains__(self, idx):
        self.milieu.organism.stress(1)
        return idx in self._п

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._п.values())

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())


@typhon_type
class Slides:
    TYPHON_QUALNAME = "pptx.slide.Slides"
    TYPHON_DESCRIPTION = (
        "Slides of a presentation: add_slide(layout); for slide in prs.slides, "
        "prs.slides[0] and len(prs.slides) work.")

    def __init__(self, milieu, презентация=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация

    @typhon_visible("Add a slide made from a layout: add_slide(prs.slide_layouts[1]). "
                    "Returns the Slide with the layout's placeholders.")
    def add_slide(self, slide_layout: "SlideLayout") -> "Slide":
        self.milieu.organism.stress(1)
        if not isinstance(slide_layout, SlideLayout):
            _не_тот_тип("add_slide() takes a slide layout from prs.slide_layouts")
        if slide_layout._пр is not self._пр:
            _отказ("layout belongs to another presentation; choose a layout from this presentation")
        return self._пр._новый_слайд(slide_layout._часть)

    @typhon_getitem
    def __getitem__(self, idx):
        self.milieu.organism.stress(1)
        return _элемент_списка(self._пр._слайды(), idx, "slide index out of range")

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._пр._слайды())

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return self._пр._слайды()

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible("Position of a slide, from 0.")
    def index(self, slide: "Slide") -> int:
        self.milieu.organism.stress(1)
        for i, с in enumerate(self._пр._слайды()):
            if с._часть == slide._часть:
                return i
        _отказ("slide is not in this presentation")

    @typhon_visible("The slide with this slide_id, or default when there is none.")
    def get(self, slide_id: int, default: object = None) -> "Slide":
        self.milieu.organism.stress(1)
        for с in self._пр._слайды():
            if с._ид == slide_id:
                return с
        return default


@typhon_type
class Presentation:
    """Презентация: пакет либы и ppt/presentation.xml."""

    TYPHON_QUALNAME = "pptx.presentation.Presentation"
    TYPHON_DESCRIPTION = (
        ("A PowerPoint presentation: pptx.Presentation() makes a new 4:3 one with the "
        "eleven standard layouts, pptx.Presentation('in.pptx') opens one. slides, "
        "slide_layouts (in the default template: 0 Title Slide, 1 Title and Content, 5 Title Only, 6 "
        "Blank…), slide_width, slide_height, core_properties, save()."))

    element = _xml_property(lambda obj: obj, lambda obj: obj._корень())

    def __init__(self, milieu, пакет=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пакет = пакет
        self._главная = пакет.пакет.main_document()

    def _живой(self):
        if self._пакет is None:
            _отказ("this presentation has been closed")
        return self._пакет

    def _корень(self):
        return self._живой().корень(self._главная)

    def _слайды(self):
        пакет = self._живой()
        список = self._корень().first_ns(_XML_NS_MAP["p"], "sldIdLst")
        if список is None:
            return []
        return [Slide(self.milieu, self, пакет.цель(self._главная, атр(у, "r:id")),
                      int(атр(у, "id", "0") or 0)) for у in дети(список, "p:sldId")]

    def _части_списка(self, владелец, роль, список, элемент):
        пакет = self._живой()
        editor = _ooxml.OoxmlEditor(пакет.пакет, "pptx", пакет.мост, False)
        return _либа(editor._presentation_refs, владелец, роль, список, элемент)

    def _мастера(self):
        return self._части_списка(self._главная, "slideMaster", "sldMasterIdLst", "sldMasterId")

    def _новый_слайд(self, макет):
        пакет = self._живой()
        часть = пакет.свободное_имя("ppt/slides/slide%d.xml")
        заполнители = []
        n = 2
        for у in дети(_дерево_фигур(пакет.корень(макет))):
            ph = _ph(у)
            if ph is None or атр(ph, "type") in ("dt", "ftr", "sldNum"):
                continue
            idx = атр(ph, "idx")
            заполнители.append(_xml_заполнителя(атр(ph, "type"),
                                                int(idx) if idx is not None else None, n))
            n += 1
        пакет.новая_часть(часть, _ПРОЛОГ + '<p:sld %s><p:cSld><p:spTree>%s%s</p:spTree>'
                          '</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
                          % (_NS_P, _ДЕРЕВО_ПУСТОЕ, "".join(заполнители)), _CT_SLIDE)
        пакет.новое_отношение(часть, "slideLayout", _ooxml.part_target(часть, макет))
        rid = пакет.новое_отношение(self._главная, "slide", _ooxml.part_target(self._главная, часть))
        корень = self._корень()
        список = корень.first_ns(_XML_NS_MAP["p"], "sldIdLst")
        if список is None:
            мастера = корень.first_ns(_XML_NS_MAP["p"], "sldMasterIdLst")
            список = добавить(корень, эл("p:sldIdLst"),
                              корень.children.index(мастера) + 1 if мастера is not None else 0)
        иды = [int(атр(у, "id", "0") or 0) for у in дети(список, "p:sldId")]
        ид = max(иды + [255]) + 1
        добавить(список, эл("p:sldId", {"id": str(ид), "r:id": rid}))
        return Slide(self.milieu, self, часть, ид)

    @typhon_visible("Slides: prs.slides.add_slide(layout); for slide in prs.slides.")
    @property
    def slides(self) -> "Slides":
        self.milieu.organism.stress(1)
        return Slides(self.milieu, self)

    @typhon_visible("Layouts of the first slide master. Use an index or slide_layouts.get_by_name(name).")
    @property
    def slide_layouts(self) -> "SlideLayouts":
        self.milieu.organism.stress(1)
        masters = self._мастера()
        if not masters:
            _отказ("this presentation contains no slide master")
        return SlideLayouts(self.milieu, self, masters[0])

    @typhon_visible("Slide masters as a list (usually one); each has slide_layouts.")
    @property
    def slide_masters(self) -> list:
        self.milieu.organism.stress(1)
        return [SlideMaster(self.milieu, self, м) for м in self._мастера()]

    def _размер(self, ось, значение=None):
        корень = self._корень()
        у = корень.first_ns(_XML_NS_MAP["p"], "sldSz")
        if значение is None:
            return int(атр(у, ось, "0") or 0)
        if у is None:
            у = добавить(корень, эл("p:sldSz", {"cx": "9144000", "cy": "6858000"}))
        задать(у, ось, str(значение))
        задать(у, "type", None)

    @typhon_visible("Slide width as a length (Inches(13.333) for 16:9). Assignable.")
    @_length_property
    def slide_width(self) -> int:
        self.milieu.organism.stress(1)
        return self._размер("cx")

    @slide_width.setter
    def slide_width(self, значение):
        self.milieu.organism.stress(1)
        self._размер("cx", _длина(значение, "slide_width"))

    @typhon_visible("Slide height as a length (Inches(7.5) for 16:9). Assignable.")
    @_length_property
    def slide_height(self) -> int:
        self.milieu.organism.stress(1)
        return self._размер("cy")

    @slide_height.setter
    def slide_height(self, значение):
        self.milieu.organism.stress(1)
        self._размер("cy", _длина(значение, "slide_height"))

    @typhon_visible("Document properties: title, author, subject, keywords…")
    @property
    def core_properties(self) -> "CoreProperties":
        self.milieu.organism.stress(1)
        return CoreProperties(self.milieu, self._живой())

    @typhon_visible("Save to a .pptx file: save('out.pptx').")
    def save(self, file: object) -> None:
        self.milieu.organism.stress(1)
        _записать(self.milieu, file, self._живой().в_байты())

    @typhon_visible(
        ("+::Free the memory held by this presentation. Optional: everything is freed when "
        "the script ends. The presentation cannot be used afterwards; a with block calls "
        "it at the end."))
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        if self._пакет is not None:
            self._пакет.закрыть()
            self._пакет = None


@typhon_type
class SlideLayouts:
    TYPHON_QUALNAME = "pptx.slide.SlideLayouts"
    TYPHON_DESCRIPTION = "The ordered layouts of one master. Use an index or search by layout name."

    def __init__(self, milieu, presentation=None, master=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._presentation = presentation
        self._master = master

    def _layouts(self):
        parts = self._presentation._части_списка(self._master, "slideLayout", "sldLayoutIdLst", "sldLayoutId")
        return [SlideLayout(self.milieu, self._presentation, part) for part in parts]

    @typhon_iter
    def _iter(self):
        return self._layouts()

    @typhon_len
    def __len__(self):
        return len(self._layouts())

    @typhon_getitem
    def __getitem__(self, index):
        return _элемент_списка(self._layouts(), index, "layout index out of range")

    @typhon_visible("Look up a layout by its exact name; return default if absent.")
    def get_by_name(self, name: str, default: object = None) -> SlideLayout | object:
        return next((layout for layout in self._layouts() if layout.name == name), default)

    @typhon_visible("Zero-based position of a layout in this master.")
    def index(self, slide_layout: "SlideLayout") -> int:
        for index, layout in enumerate(self._layouts()):
            if (isinstance(slide_layout, SlideLayout) and slide_layout._пр is layout._пр
                    and slide_layout._часть == layout._часть):
                return index
        _отказ("slide layout is not in this master's collection")


@typhon_type
class SlideMaster:
    TYPHON_QUALNAME = "pptx.slide.SlideMaster"
    TYPHON_DESCRIPTION = "A slide master with a name and a collection of layouts."

    element = _xml_property(lambda obj: obj._пр, lambda obj: obj._пр._живой().корень(obj._часть))

    def __init__(self, milieu, презентация=None, часть=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._пр = презентация
        self._часть = часть

    @typhon_visible("Ordered layouts belonging to this master.")
    @property
    def slide_layouts(self) -> "SlideLayouts":
        self.milieu.organism.stress(1)
        return SlideLayouts(self.milieu, self._пр, self._часть)

    @typhon_visible("Master name.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return атр(self._пр._живой().корень(self._часть).first_ns(_XML_NS_MAP["p"], "cSld"), "name", "")


# ── pptx.util, pptx.enum, pptx.chart.data, pptx.dml.color, сам модуль ──

@typhon_type
class PptxModule(_Единицы):
    """Точка входа `pptx`. Подмодули (`pptx.util`, `pptx.dml.color`, `pptx.enum.text`,
    `pptx.chart.data`…) ведут на него же."""

    TYPHON_MODULE = "pptx"
    TYPHON_EXPORTS = {"RGBColor": RGBColor, "CategoryChartData": CategoryChartData,
                      "ChartData": CategoryChartData}
    TYPHON_DESCRIPTION = (
        "PowerPoint presentations (.pptx): pptx.Presentation() for a new one, "
        "pptx.Presentation('in.pptx') to open one. Units as in pptx.util (Inches, Pt, Cm, "
        "Emu), colors as in pptx.dml.color (RGBColor), enumerations as in pptx.enum.text, "
        "pptx.enum.shapes and pptx.enum.chart (PP_ALIGN, MSO_SHAPE, XL_CHART_TYPE…), chart "
        "data as in pptx.chart.data (CategoryChartData); `from pptx.util import Inches` "
        "works.")

    oxml = _свойство_себя("oxml", "office_xml::OOXML element construction and namespace helpers.", "PptxModule")
    ns = _свойство_себя("ns", "office_xml::qn(tag) expands an Office prefix.", "PptxModule")
    qn = typhon_visible("office_xml::Expand a prefixed name, for example qn('w:val').")(_xml_qn)
    OxmlElement = typhon_visible("office_xml::Create a detached element, for example OxmlElement('a:ln').")(_xml_factory)
    xmlchemy = _свойство_себя("xmlchemy", "office_xml::Create detached DrawingML elements with OxmlElement(tag).", "PptxModule")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Open a .pptx file — by name or a file opened with 'rb' — or make a new "
                    "empty 4:3 presentation when no file is given: Presentation(pptx=None).")
    def Presentation(self, pptx: object = None) -> "Presentation":
        self.milieu.organism.stress(1)
        if pptx is None:
            return Presentation(self.milieu, _новый_pptx(self.milieu))
        данные = _прочитать(self.milieu, pptx, "presentation")
        return Presentation(self.milieu, _открыть_ooxml(self.milieu, данные, "pptx",
                                                         "PowerPoint (.pptx)"))

    @typhon_visible("Scatter chart data: restricted here — CategoryChartData with a LINE "
                    "chart draws the same points over categories.")
    def XyChartData(self, number_format: str = "General") -> None:
        self.milieu.organism.stress(1)
        _отказ("XY (scatter) charts are restricted here: use CategoryChartData with a LINE "
               "chart")

    util = _свойство_себя("util", "pptx.util: Inches, Pt, Cm, Mm, Emu.", "PptxModule")
    dml = _свойство_себя("dml", "pptx.dml: its submodule color.", "PptxModule")
    color = _свойство_себя("color", "pptx.dml.color: RGBColor.", "PptxModule")
    MSO_THEME_COLOR_INDEX = _свойство_перечня("MSO_THEME_COLOR_INDEX", "Office color scheme slots.")
    MSO_THEME_COLOR = _свойство_перечня("MSO_THEME_COLOR_INDEX", "Alias for MSO_THEME_COLOR_INDEX.", "MSO_THEME_COLOR")
    enum = _свойство_себя("enum", "pptx.enum: its submodules text, shapes, chart.", "PptxModule")
    text = _свойство_себя("text", "pptx.enum.text: PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE.", "PptxModule")
    shapes = _свойство_себя("shapes", "pptx.enum.shapes: MSO_SHAPE, MSO_SHAPE_TYPE, "
                                      "PP_PLACEHOLDER.", "PptxModule")
    chart = _свойство_себя("chart", "pptx.chart, and pptx.enum.chart: XL_CHART_TYPE, "
                                    "XL_LEGEND_POSITION.", "PptxModule")
    data = _свойство_себя("data", "pptx.chart.data: CategoryChartData.", "PptxModule")

    PP_ALIGN = _свойство_перечня(
        "PP_ALIGN", "Paragraph alignment: LEFT, CENTER, RIGHT, JUSTIFY.")
    PP_PARAGRAPH_ALIGNMENT = _свойство_перечня(
        "PP_ALIGN", "Same as PP_ALIGN.", "PP_PARAGRAPH_ALIGNMENT")
    MSO_ANCHOR = _свойство_перечня("MSO_ANCHOR", "Vertical anchor: TOP, MIDDLE, BOTTOM.")
    MSO_VERTICAL_ANCHOR = _свойство_перечня(
        "MSO_ANCHOR", "Same as MSO_ANCHOR.", "MSO_VERTICAL_ANCHOR")
    MSO_AUTO_SIZE = _свойство_перечня(
        "MSO_AUTO_SIZE", "Auto-size: NONE, SHAPE_TO_FIT_TEXT, TEXT_TO_FIT_SHAPE.")
    MSO_SHAPE = _свойство_перечня(
        "MSO_SHAPE", "Autoshape kinds: RECTANGLE, ROUNDED_RECTANGLE, OVAL, RIGHT_ARROW, "
        "CHEVRON, STAR_5_POINT…")
    MSO_AUTO_SHAPE_TYPE = _свойство_перечня(
        "MSO_SHAPE", "Same as MSO_SHAPE.", "MSO_AUTO_SHAPE_TYPE")
    MSO_LINE_DASH_STYLE = _свойство_перечня("MSO_LINE_DASH_STYLE", "Dash patterns for line.dash_style.")
    MSO_LINE = _свойство_перечня("MSO_LINE_DASH_STYLE", "Alias for MSO_LINE_DASH_STYLE.", "MSO_LINE")
    MSO_CONNECTOR_TYPE = _свойство_перечня("MSO_CONNECTOR_TYPE", "Connector kinds: STRAIGHT, ELBOW, CURVE.")
    MSO_CONNECTOR = _свойство_перечня("MSO_CONNECTOR_TYPE", "Alias for MSO_CONNECTOR_TYPE.", "MSO_CONNECTOR")
    MSO_SHAPE_TYPE = _свойство_перечня(
        "MSO_SHAPE_TYPE", "Shape kinds: PLACEHOLDER, PICTURE, TEXT_BOX, AUTO_SHAPE, TABLE, "
        "CHART.")
    PP_PLACEHOLDER = _свойство_перечня(
        "PP_PLACEHOLDER", "Placeholder kinds: TITLE, BODY, CENTER_TITLE, SUBTITLE…")
    XL_CHART_TYPE = _свойство_перечня(
        "XL_CHART_TYPE", "Chart kinds: COLUMN_CLUSTERED, BAR_CLUSTERED, LINE, PIE…")
    XL_LEGEND_POSITION = _свойство_перечня(
        "XL_LEGEND_POSITION", "Legend positions: BOTTOM, LEFT, RIGHT, TOP.")


# ═════════════════════════════════════════════════════════════════════════════════════
#                                    pypdf (и PyPDF2)
# ═════════════════════════════════════════════════════════════════════════════════════
#
# Чтение — объектная модель micropdf (`PdfPages(...).doc`: fetch, resolve, Ref, Stream,
# collect_page_nodes) и текст — microread. Запись — здесь: копия графа объектов страниц с
# новой нумерацией, свой каталог, дерево страниц и Info, классическая таблица xref.

_НЕ_ИМЯ = set(b"()<>[]{}/%#")


def _pdf_имя(имя):
    out = []
    for б in str(имя).encode("utf-8"):
        if б < 0x21 or б > 0x7E or б in _НЕ_ИМЯ:
            out.append("#%02X" % б)
        else:
            out.append(chr(б))
    return "/" + "".join(out)


def _pdf_строка(данные):
    if isinstance(данные, str):
        try:
            данные = данные.encode("latin-1") if all(ord(с) < 128 for с in данные) else \
                b"\xfe\xff" + данные.encode("utf-16-be")
        except UnicodeEncodeError:
            данные = b"\xfe\xff" + данные.encode("utf-16-be")
    if all(32 <= б < 127 for б in данные):
        return "(" + данные.decode("latin-1").replace("\\", "\\\\").replace(
            "(", "\\(").replace(")", "\\)") + ")"
    return "<" + данные.hex() + ">"


def _pdf_число(ч):
    if isinstance(ч, bool):
        return "true" if ч else "false"
    if isinstance(ч, int):
        return str(ч)
    т = ("%.6f" % ч).rstrip("0").rstrip(".")
    return т if т not in ("", "-0") else "0"


def _pdf_текст_строки(данные):
    """Текстовая строка PDF (Info) → str: UTF-16 с меткой или PDFDocEncoding (≈ latin-1)."""
    if isinstance(данные, str):
        return данные
    if not isinstance(данные, (bytes, bytearray)):
        return данные
    if данные[:2] == b"\xfe\xff":
        return данные[2:].decode("utf-16-be", "replace")
    if данные[:3] == b"\xef\xbb\xbf":
        return данные[3:].decode("utf-8", "replace")
    return данные.decode("latin-1")


class _ПисательPDF:
    """Сборка PDF: объекты по номерам, копия из читателей с памятью перенумерации."""

    def __init__(self, организм=None):
        self.организм = организм
        self.объекты = {}             # номер → сериализованное тело (bytes)
        self.номера = {}              # (id(doc), num, gen) → новый номер
        self.следующий = 1

    def номер(self):
        n = self.следующий
        self.следующий += 1
        return n

    def тело(self, значение, doc=None, глубина=0):
        """Значение модели micropdf → текст PDF; ссылки из doc копируются по требованию."""
        self.организм.stress(1)
        if глубина > 64:
            return "null"
        if значение is None:
            return "null"
        if isinstance(значение, bool) or isinstance(значение, (int, float)):
            return _pdf_число(значение)
        if isinstance(значение, (bytes, bytearray)):
            return _pdf_строка(bytes(значение))
        if isinstance(значение, str):
            return _pdf_имя(значение)
        if isinstance(значение, _pdf.Ref):
            if doc is None:                       # ссылка остаётся той же (дописывание)
                return "%d %d R" % (значение.num, значение.gen)
            return "%d 0 R" % self.скопировать(doc, значение)
        if isinstance(значение, list):
            return "[" + " ".join(self.тело(в, doc, глубина + 1) for в in значение) + "]"
        if isinstance(значение, dict):
            return "<<" + "".join(" %s %s" % (_pdf_имя(к), self.тело(в, doc, глубина + 1))
                                  for к, в in значение.items()) + " >>"
        if isinstance(значение, _pdf.Stream):
            return None
        return "null"

    def поток(self, словарь, сырьё, doc=None):
        с = dict(словарь)
        с["Length"] = len(сырьё)
        с.pop("DecodeParms", None) if not с.get("Filter") else None
        return (self.тело(с, doc).encode("latin-1") + b"\nstream\n" + bytes(сырьё) +
                b"\nendstream")

    def скопировать(self, doc, ref):
        ключ = (id(doc), ref.num, ref.gen)
        if ключ in self.номера:
            return self.номера[ключ]
        n = self.номер()
        self.номера[ключ] = n
        obj, заряд = doc.fetch(ref.num, ref.gen)
        try:
            if isinstance(obj, _pdf.Stream):
                self.объекты[n] = self.поток(obj.dict, obj.raw, doc)
            else:
                self.объекты[n] = self.тело(obj, doc).encode("latin-1")
        finally:
            doc.b.release(заряд)
        return n

    def положить(self, n, тело):
        self.объекты[n] = тело.encode("latin-1") if isinstance(тело, str) else тело

    def байты(self, корень, инфо):
        out = [b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"]
        смещения = {}
        поз = len(out[0])
        for n in sorted(self.объекты):
            кусок = b"%d 0 obj\n" % n + self.объекты[n] + b"\nendobj\n"
            смещения[n] = поз
            поз += len(кусок)
            out.append(кусок)
            длина = len(кусок)
            self.организм.stress(длина)
        всего = max(self.объекты) + 1 if self.объекты else 1
        xref = [b"xref\n0 %d\n0000000000 65535 f \n" % всего]
        for n in range(1, всего):
            if n in смещения:
                xref.append(b"%010d 00000 n \n" % смещения[n])
            else:
                xref.append(b"0000000000 65535 f \n")
        out.extend(xref)
        хвост = "trailer\n<< /Size %d /Root %d 0 R%s >>\nstartxref\n%d\n%%%%EOF\n" % (
            всего, корень, (" /Info %d 0 R" % инфо) if инфо else "", поз)
        out.append(хвост.encode("latin-1"))
        return b"".join(out)


@typhon_type
class RectangleObject:
    TYPHON_QUALNAME = "pypdf.generic.RectangleObject"
    TYPHON_DESCRIPTION = (
        ("A page box: left, bottom, right, top, width, height (points), lower_left, "
        "upper_right."))

    def __init__(self, milieu, прям=None):
        self.milieu = milieu
        self._typhon_handle = None
        x0, y0, x1, y1 = (float(в) for в in прям)
        self._п = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    def _в(i, описание):                                     # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            return self._п[i]
        получить.__annotations__ = {"return": "float"}
        return typhon_visible(описание)(property(получить))

    left = _в(0, "Left edge in points.")
    bottom = _в(1, "Bottom edge in points.")
    right = _в(2, "Right edge in points.")
    top = _в(3, "Top edge in points.")
    del _в

    @typhon_visible("Width in points.")
    @property
    def width(self) -> float:
        self.milieu.organism.stress(1)
        return self._п[2] - self._п[0]

    @typhon_visible("Height in points.")
    @property
    def height(self) -> float:
        self.milieu.organism.stress(1)
        return self._п[3] - self._п[1]

    @typhon_visible("Lower-left corner as (x, y).")
    @property
    def lower_left(self) -> tuple:
        self.milieu.organism.stress(1)
        return (self._п[0], self._п[1])

    @typhon_visible("Upper-right corner as (x, y).")
    @property
    def upper_right(self) -> tuple:
        self.milieu.organism.stress(1)
        return (self._п[2], self._п[3])


@typhon_type
class ImageFile:
    TYPHON_QUALNAME = "pypdf.ImageFile"
    TYPHON_DESCRIPTION = "An extracted PDF image with a file name and encoded file bytes."

    def __init__(self, milieu, reader=None, key=None, source=None, resources=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._reader = reader
        self._key = key
        self._source = source
        self._resources = resources
        self._data = None
        self._name = None

    def _decode(self):
        if self._data is not None:
            return
        kind, payload = _либа(self._reader._модели.image_pixels, self._source, self._resources)
        if kind == "jpeg":
            ext, data = "jpg", payload
        else:
            if _img is None:
                _отказ("extracting this PDF image requires the PNG encoder")
            width, height, samples = payload
            budget = self._reader._мост
            budget.charge(len(samples))
            try:
                frame = _img.make_frame(width, height, "bgra8", samples)
                data = _img.encode_png(frame, homeostasis=_ИмгМост(self.milieu.organism))
            finally:
                budget.release(len(samples))
            ext = "png"
        self._reader._мост.charge(len(data))
        self._data = bytes(data)
        self._name = self._key[-1].lstrip("/") + "." + ext

    @typhon_visible("File name including its image extension.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        self._decode()
        return self._name

    @typhon_visible("Encoded image bytes, suitable for writing to a file.")
    @property
    def data(self) -> bytes:
        self.milieu.organism.stress(1)
        self._decode()
        return self._data


@typhon_type
class PageImages:
    TYPHON_QUALNAME = "pypdf.PageImages"
    TYPHON_DESCRIPTION = "Images of one page. Index by number, resource name, or a path of names inside forms."

    def __init__(self, milieu, page=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._resources = {}
        self._ordered = []
        self._reader = page._чит
        if page._пустая is not None:
            return
        self._reader._док()
        budget = self._reader._мост
        held = 0
        try:
            for key, source, resources in self._reader._модели.image_resources(page._исх):
                size = 128 + sum(len(name) * 4 for name in key)
                if isinstance(source, bytes):
                    size += len(source)
                elif isinstance(source, _pdf.Stream):
                    size += len(source.raw)
                budget.charge(size)
                held += size
                file = ImageFile(milieu, self._reader, key, source, resources)
                self._resources[key] = file
                self._ordered.append(file)
        except BaseException:
            budget.release(held)
            raise

    @typhon_visible("Resource names; nested forms use lists of names, inline images use ~0~, ~1~, ...")
    def keys(self) -> list:
        self.milieu.organism.stress(1 + len(self._resources))
        return [k[0] if len(k) == 1 else list(k) for k in self._resources]

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._resources)

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        if isinstance(key, (int, slice)):
            return _элемент_списка(self._ordered, key, "page image")
        if isinstance(key, str):
            key = [key]
        if not isinstance(key, (list, tuple)) or not all(isinstance(part, str) for part in key):
            _не_тот_тип("use an image index, resource name or a path of names")
        found = self._resources.get(tuple(key))
        if found is None:
            _отказ("image resource not found; see page.images.keys()")
        return found

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1 + len(self._ordered))
        return list(self._ordered)


@typhon_type
class PageObject:
    """Страница: ссылка в документе читателя + свои правки (поворот), или пустая."""

    TYPHON_QUALNAME = "pypdf.PageObject"
    TYPHON_DESCRIPTION = (
        ("A PDF page: extract_text(), mediabox, cropbox, rotation, rotate(angle), "
        "page_number, images."))

    def __init__(self, milieu, читатель=None, ref=None, наследуемое=None, номер=None, пустая=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._чит = читатель
        self._ref = ref
        self._насл = наследуемое or {}
        self._номер = номер
        self._поворот = None           # своя правка /Rotate
        self._пустая = пустая         # (ширина, высота) у add_blank_page
        self._текст = None
        self._images = None
        self._import = None
        self._исх = номер              # номер в документе читателя (и у копий в писателе)

    def _словарь(self):
        if self._пустая is not None:
            return {}
        doc = self._чит._док()
        d = doc.resolve(self._ref)
        return d if isinstance(d, dict) else {}

    def _коробка(self, имя):
        if self._пустая is not None:
            return [0, 0, self._пустая[0], self._пустая[1]]
        doc = self._чит._док()
        d = self._словарь()
        з = d.get(имя, self._насл.get(имя))
        з = doc.resolve(з)
        if isinstance(з, list) and len(з) == 4:
            return [doc.resolve(в) for в in з]
        return [0, 0, 612, 792] if имя == "MediaBox" else self._коробка("MediaBox")

    @typhon_visible("Page box as a RectangleObject (width, height in points).")
    @property
    def mediabox(self) -> "RectangleObject":
        self.milieu.organism.stress(1)
        return RectangleObject(self.milieu, self._коробка("MediaBox"))

    @typhon_visible("Visible box as a RectangleObject (the mediabox when not set).")
    @property
    def cropbox(self) -> "RectangleObject":
        self.milieu.organism.stress(1)
        return RectangleObject(self.milieu, self._коробка("CropBox"))

    @typhon_visible("Rotation in degrees (0, 90, 180, 270).")
    @property
    def rotation(self) -> int:
        self.milieu.organism.stress(1)
        if self._поворот is not None:
            return self._поворот
        if self._пустая is not None:
            return 0
        з = self._чит._док().resolve(self._словарь().get("Rotate", self._насл.get("Rotate",
                                                                                   0)))
        return int(з or 0) % 360

    @typhon_visible("Turn the page clockwise by a multiple of 90: rotate(90). Returns the "
                    "page.")
    def rotate(self, angle: int) -> "PageObject":
        self.milieu.organism.stress(1)
        if isinstance(angle, bool) or not isinstance(angle, int) or angle % 90:
            _отказ("Rotation angle must be a multiple of 90")
        self._поворот = (self.rotation + angle) % 360
        return self

    @typhon_visible("Page number in its document, from 0 (None for a new blank page).")
    @property
    def page_number(self) -> int | None:
        self.milieu.organism.stress(1)
        return self._номер

    @typhon_visible("Text of the page. extraction_mode='layout' keeps the physical line and column spacing.")
    def extract_text(self, extraction_mode: str = "plain", **kwargs) -> str:
        self.milieu.organism.stress(1)
        if extraction_mode not in ("plain", "layout"):
            _отказ("extract_text extraction_mode must be 'plain' or 'layout'")
        if kwargs:
            _отказ("extract_text does not implement these options: " + ", ".join(sorted(kwargs)))
        if self._пустая is not None:
            return ""
        раскладка = extraction_mode == "layout"
        if self._текст is None or раскладка:
            мост = _Мост(self.milieu.organism)
            try:
                пределы = _read.Limits(source_numbers=(self._исх + 1,), pdf_media=False,
                                       pdf_text_layout=раскладка)
                док = _viz.Document(self._чит._данные, "pdf", мост, _РЕЕСТР, limits=пределы)
                док.cache["password"] = self._чит._пароль
                md = _либа(док.markdown)
            finally:
                мост.вернуть_всё()
            if раскладка:
                return md
            self._текст = _md_в_текст(md)
        return self._текст

    @typhon_visible("Page image resources including inline images. Each image has name and encoded data.")
    @property
    def images(self) -> "PageImages":
        self.milieu.organism.stress(1)
        if self._images is None:
            self._images = _либа(PageImages, self.milieu, self)
        return self._images


def _md_в_текст(md):
    """markdown microread → простой текст, как у pypdf: без разметки, строки — \\n."""
    строки = []
    for строка in md.split("\n"):
        с = re.sub(r"^#{1,6}\s+", "", строка)
        с = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda м: м.group(1) or м.group(2), с)
        с = re.sub(r"(?<!\w)\*(.+?)\*(?!\w)", r"\1", с)
        с = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>])", r"\1", с)
        строки.append(с)
    текст = re.sub(r"\n{2,}", "\n", "\n".join(строки)).strip("\n")
    return текст + "\n" if текст else ""


def _исходный_поворот(страница):
    """Поворот страницы в её файле (без правки скрипта)."""
    свой = страница._поворот
    страница._поворот = None
    try:
        return страница.rotation
    finally:
        страница._поворот = свой


def _пустой_pdf(организм, размер):
    п = _ПисательPDF(организм)
    корень, дерево, лист, содержимое = п.номер(), п.номер(), п.номер(), п.номер()
    п.положить(содержимое, п.поток({}, b""))
    п.положить(лист, "<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %s %s] /Resources << >> "
                     "/Contents %d 0 R >>" % (дерево, _pdf_число(размер[0]),
                                               _pdf_число(размер[1]), содержимое))
    п.положить(дерево, "<< /Type /Pages /Kids [%d 0 R] /Count 1 >>" % лист)
    п.положить(корень, "<< /Type /Catalog /Pages %d 0 R >>" % дерево)
    return п.байты(корень, None)


def _дописать(milieu, данные, повороты, мета):
    """Дописывание к PDF: новые словари повёрнутых страниц (те же номера объектов) и новый
    /Info; своя таблица xref и трейлер с /Prev на прежнюю."""
    мост = _Мост(milieu.organism)
    try:
        стр = _либа(_pdf.PdfPages, данные, мост)
        doc = стр.doc
        узлы = _либа(_pdf.collect_page_nodes, doc, мост)
        п = _ПисательPDF(milieu.organism)
        тела = {}
        for i, угол in повороты.items():
            ref = узлы[i][0]
            словарь = dict(doc.resolve(ref))
            словарь["Rotate"] = угол
            тела[ref.num] = (ref.gen, п.тело(словарь).encode("latin-1"))
        размер = int(doc.trailer.get("Size", 0) or 0)
        ид_инфо = max([размер - 1] + [к for к in doc.xref if isinstance(к, int)]) + 1
        тела[ид_инфо] = (0, ("<<" + "".join(
            " %s %s" % (_pdf_имя(к[1:]), _pdf_строка(str(в)) if в is not None else "null")
            for к, в in мета.items()) + " >>").encode("latin-1"))
        корень = doc.trailer.get("Root")
    finally:
        мост.вернуть_всё()
    м = re.findall(rb"startxref\s+(\d+)", данные[-1024:])
    прежняя = int(м[-1]) if м else 0
    out = [данные if данные.endswith(b"\n") else данные + b"\n"]
    поз = len(out[0])
    смещения = {}
    for n in sorted(тела):
        gen, тело = тела[n]
        кусок = b"%d %d obj\n" % (n, gen) + тело + b"\nendobj\n"
        смещения[n] = (поз, gen)
        поз += len(кусок)
        out.append(кусок)
    xref = [b"xref\n0 1\n0000000000 65535 f \n"]
    for n in sorted(смещения):
        xref.append(b"%d 1\n%010d %05d n \n" % (n, смещения[n][0], смещения[n][1]))
    out.extend(xref)
    out.append(("trailer\n<< /Size %d /Root %d %d R /Info %d 0 R /Prev %d >>\nstartxref\n"
                "%d\n%%%%EOF\n" % (max(ид_инфо + 1, размер), корень.num, корень.gen,
                                     ид_инфо, прежняя, поз)).encode("latin-1"))
    return b"".join(out)


@typhon_type
class DocumentInformation:
    TYPHON_QUALNAME = "pypdf.generic.DocumentInformation"
    TYPHON_DESCRIPTION = (
        "PDF metadata: title, author, subject, creator, producer, creation_date, "
        "modification_date; as a dict too — metadata['/Title'], get('/Title'), items(), "
        "'/Title' in metadata.")

    def __init__(self, milieu, словарь=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._с = словарь

    def _поле(ключ, описание):                              # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            return self._с.get("/" + ключ)
        получить.__annotations__ = {"return": str | None}
        return typhon_visible(описание)(property(получить))

    title = _поле("Title", "Document title, or None.")
    author = _поле("Author", "Author, or None.")
    subject = _поле("Subject", "Subject, or None.")
    creator = _поле("Creator", "Program that made the original document, or None.")
    producer = _поле("Producer", "Program that wrote the PDF, or None.")
    keywords = _поле("Keywords", "Keywords, or None.")
    del _поле

    @typhon_visible("Creation date as datetime, or None.")
    @property
    def creation_date(self) -> datetime | None:
        self.milieu.organism.stress(1)
        return _pdf_дата(self._с.get("/CreationDate"))

    @typhon_visible("Last modification date as datetime, or None.")
    @property
    def modification_date(self) -> datetime | None:
        self.milieu.organism.stress(1)
        return _pdf_дата(self._с.get("/ModDate"))

    @typhon_visible("A field by its PDF name: get('/Title', default=None).")
    def get(self, key: str, default: object = None) -> str | int | None:
        self.milieu.organism.stress(1)
        return self._с.get(key, default)

    @typhon_visible("All fields as a list of (name, value) pairs.")
    def items(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._с.items())

    @typhon_visible("Field names as a list such as ['/Title', '/Author'].")
    def keys(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._с)

    @typhon_visible("Field values as a list.")
    def values(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._с.values())

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        if key not in self._с:
            _отказ("this field is not in the metadata: metadata.get(key) gives None for a "
                   "missing field, metadata.keys() lists those present")
        return self._с[key]

    @typhon_contains
    def __contains__(self, key):
        self.milieu.organism.stress(1)
        return key in self._с

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._с)

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._с)

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())


def _pdf_дата(з):
    if not isinstance(з, str):
        return None
    м = re.match(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", з)
    if not м:
        return None
    части = [int(ч) if ч else д for ч, д in zip(м.groups(), (1, 1, 1, 0, 0, 0))]
    try:
        return _dt.datetime(*части)
    except ValueError:
        return None


@typhon_type
class PdfReader:
    """Читатель PDF: байты, документ micropdf, страницы."""

    TYPHON_QUALNAME = "pypdf.PdfReader"
    TYPHON_DESCRIPTION = (
        "Reads a PDF: PdfReader('in.pdf', password=None), or a file opened with 'rb'. pages "
        "(a list), metadata, is_encrypted, decrypt(password), get_num_pages(), "
        "get_page(i). Works in a with block.")

    def __init__(self, milieu, данные=None, пароль=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._данные = b""
        self._мост = _Мост(milieu.organism)
        self._пароль = None
        self._документ = None
        self._страницы = None
        self._зашифрован = False
        if данные is not None:
            self._загрузить(данные, пароль)

    @typhon_constructor
    def _создать(self, stream: object, strict: bool = False, password: object = None) -> None:
        self.milieu.organism.stress(1)
        if strict:
            _отказ("strict=True is not supported by the PDF reader")
        self._загрузить(_прочитать(self.milieu, stream, "PDF"), password)

    def _загрузить(self, данные, пароль):
        self._данные = данные
        self._мост.charge(len(данные))         # байты файла живут, пока жив читатель
        self._пароль = пароль
        self._зашифрован = b"/Encrypt" in данные[-4096:] or b"/Encrypt" in данные[:4096]
        if данные[:5] != b"%PDF-" and b"%PDF-" not in данные[:1024]:
            _отказ("Stream has ended unexpectedly: this is not a PDF file")
        try:
            self._док()
        except FacadeRefusal:
            if not self._зашифрован:
                raise

    def _док(self):
        if self._документ is None:
            try:
                стр = _pdf.PdfPages(self._данные, self._мост, password=self._пароль or "")
            except _ИСЧЕРПАНИЕ:
                raise
            except _ОШИБКИ_ЛИБ as беда:
                if self._зашифрован:
                    _отказ("File has not been decrypted: call decrypt(password) first")
                _отказ(_текст_либы(беда))
            self._документ = стр.doc
            self._модели = стр
        return self._документ

    def _список(self):
        if self._страницы is None:
            doc = self._док()
            узлы = _либа(_pdf.collect_page_nodes, doc, self._мост)
            число = len(узлы)
            self.milieu.organism.stress(число)
            self._страницы = [PageObject(self.milieu, self, ref, насл, i)
                              for i, (ref, насл) in enumerate(узлы)]
        return self._страницы

    def _страницы_в_pdf(self, номера):
        """Страницы этого файла → новый PDF (micropdf.extract_pdf_pages: ресурсы, ссылки,
        закладки, поля форм переносятся либой)."""
        длина = len(self._данные)
        _оплатить(self.milieu.organism, длина)
        return _либа(_pdf.extract_pdf_pages, self._данные, list(номера),
                     password=self._пароль or None)

    @typhon_visible("Pages as a list of PageObject.")
    @property
    def pages(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._список())

    @typhon_visible("Number of pages.")
    def get_num_pages(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._список())

    @typhon_visible("Page by number, from 0.")
    def get_page(self, page_number: int) -> "PageObject":
        self.milieu.organism.stress(1)
        try:
            return self._список()[page_number]
        except (IndexError, TypeError):
            raise FacadeRefusal("value", "sequence index out of range")

    @typhon_visible("Document metadata as DocumentInformation (title, author…), or None.")
    @property
    def metadata(self) -> "DocumentInformation":
        self.milieu.organism.stress(1)
        doc = self._док()
        инфо = doc.resolve(doc.trailer.get("Info"))
        if not isinstance(инфо, dict):
            return None
        return DocumentInformation(self.milieu, {"/" + к: _pdf_текст_строки(doc.resolve(в))
                                                 for к, в in инфо.items()})

    @typhon_visible("Whether the file is encrypted.")
    @property
    def is_encrypted(self) -> bool:
        self.milieu.organism.stress(1)
        return self._зашифрован

    @typhon_visible("Unlock an encrypted file: decrypt(password). Returns 1 on success, 0 "
                    "on a wrong password.")
    def decrypt(self, password: str) -> int:
        self.milieu.organism.stress(1)
        self._пароль = password
        self._документ = None
        self._страницы = None
        try:
            self._док()
            return 1
        except FacadeRefusal:
            return 0

    @typhon_visible("Free the memory of this reader. Optional; it is freed at the end.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        self._документ = None
        self._страницы = None
        self._мост.вернуть_всё()


@typhon_type
class PdfWriter:
    TYPHON_QUALNAME = "pypdf.PdfWriter"
    TYPHON_DESCRIPTION = (
        "Writes a PDF: PdfWriter(), or PdfWriter(clone_from='in.pdf') to start with the pages "
        "of a file. add_page(page), insert_page(page, index), add_blank_page(width, height), "
        "append('in.pdf' or reader, pages=None), pages, add_metadata({'/Title': ...}), "
        "write('out.pdf' or a file opened with 'wb'). Works in a with block.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._страницы = []
        self._мета = {"/Producer": "pypdf"}

    @typhon_constructor
    def _создать(self, fileobj: object = "", clone_from: object = None) -> None:
        self.milieu.organism.stress(1)
        источник = clone_from if clone_from is not None else (fileobj or None)
        if источник:
            self.append(источник)

    def _читатель(self, источник):
        if isinstance(источник, PdfReader):
            return источник
        return PdfReader(self.milieu, _прочитать(self.milieu, источник, "PDF"))

    def _копия(self, страница):
        if not isinstance(страница, PageObject):
            _не_тот_тип("expected a page from PdfReader.pages")
        к = PageObject(self.milieu, страница._чит, страница._ref, страница._насл, None,
                       страница._пустая)
        к._поворот = страница._поворот
        к._исх = страница._исх
        return к

    @typhon_visible("Add a page at the end. Returns the page as stored in the writer.")
    def add_page(self, page: "PageObject") -> "PageObject":
        self.milieu.organism.stress(1)
        к = self._копия(page)
        self._страницы.append(к)
        return к

    @typhon_visible("Insert a page at a position: insert_page(page, index=0).")
    def insert_page(self, page: "PageObject", index: int = 0) -> "PageObject":
        self.milieu.organism.stress(1)
        к = self._копия(page)
        self._страницы.insert(index, к)
        return к

    @typhon_visible("Add an empty page: add_blank_page(width=None, height=None) in points; "
                    "without sizes it takes the size of the last page.")
    def add_blank_page(self, width: float = None, height: float = None) -> "PageObject":
        self.milieu.organism.stress(1)
        if width is None or height is None:
            if not self._страницы:
                _отказ("Page width and height must be given when the writer has no pages")
            m = self._страницы[-1].mediabox
            width, height = width or m.width, height or m.height
        к = PageObject(self.milieu, None, None, None, None, (float(width), float(height)))
        self._страницы.append(к)
        return к

    @typhon_visible(
        "Append pages of another PDF: append('in.pdf' or a PdfReader, pages=None). pages "
        "is a list of indices or a range tuple. outline_item adds a bookmark; import_outline=False skips source bookmarks.")
    def append(self, fileobj: object, outline_item: object = None, pages: object = None,
               import_outline: bool = True) -> None:
        self.milieu.organism.stress(1)
        self._insert_file(len(self._страницы), fileobj, outline_item, pages, import_outline)

    @typhon_visible("Insert pages before position. pages, outline_item and import_outline work as in append().")
    def merge(self, position: int, fileobj: object, outline_item: object = None,
              pages: object = None, import_outline: bool = True) -> None:
        self.milieu.organism.stress(1)
        self._insert_file(position, fileobj, outline_item, pages, import_outline)

    def _insert_file(self, position, fileobj, outline_item, pages, import_outline):
        if pages is None and isinstance(outline_item, (list, tuple)):
            pages, outline_item = outline_item, None
        if outline_item is not None and not isinstance(outline_item, str):
            _не_тот_тип("outline_item must be a bookmark title or None")
        чит = self._читатель(fileobj)
        все = чит._список()
        if pages is None:
            выбор = все
        elif isinstance(pages, tuple) and len(pages) in (2, 3):
            if any(type(i) is not int for i in pages) or (len(pages) == 3 and not pages[2]):
                _отказ("pages range requires integer bounds and a nonzero step")
            выбор = все[slice(*pages)]
        elif isinstance(pages, list):
            if any(type(i) is not int or not -len(все) <= i < len(все) for i in pages):
                _отказ("pages contains an invalid page index for a PDF of %d pages" % len(все))
            выбор = [все[i] for i in pages]
        else:
            _не_тот_тип("pages must be a list of indices or a (start, stop[, step]) tuple")
        группа = _pdf.PdfMergePart(чит._данные, password=чит._пароль, outline_item=outline_item,
                                    import_outline=import_outline)
        добавлены = [self._копия(с) for с in выбор]
        for с in добавлены:
            с._import = группа
        self._страницы[position:position] = добавлены

    @typhon_visible("Same as append() (older name).")
    def append_pages_from_reader(self, reader: "PdfReader") -> None:
        self.append(reader)

    @typhon_visible("Pages of the writer, as a list.")
    @property
    def pages(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._страницы)

    @typhon_visible("Remove a page by number: remove_page(index).")
    def remove_page(self, page: int) -> None:
        self.milieu.organism.stress(1)
        try:
            del self._страницы[page]
        except (IndexError, TypeError):
            raise FacadeRefusal("value", "sequence index out of range")

    @typhon_visible("Set metadata: add_metadata({'/Title': 'Report', '/Author': 'Me'}).")
    def add_metadata(self, infos: dict) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(infos, dict):
            _не_тот_тип("add_metadata() takes a dict like {'/Title': 'Report'}")
        for к, в in infos.items():
            if not isinstance(к, str):
                _не_тот_тип("metadata keys are names such as '/Title'")
            self._мета[к if к.startswith("/") else "/" + к] = в

    @typhon_visible("Encrypt the output: restricted here; the PDF is written without a "
                    "password.")
    def encrypt(self, user_password: str = "", owner_password: str = None,
                use_128bit: bool = True, algorithm: str = None) -> None:
        self.milieu.organism.stress(1)
        _отказ("PDF encryption is not available")

    def _байты(self):
        """Склейка — micropdf.merge_pdf (страницы с ресурсами, ссылками, закладками, полями
        форм); пустые страницы — маленький PDF отсюда; поворот, заданный скриптом, и
        сведения документа — дописыванием (incremental update) поверх результата либы."""
        части, номера, размещение = [], {}, []
        for с in self._страницы:
            чит = с._чит
            источник = с._import or чит or с
            ключ = id(источник)
            if ключ not in номера:
                номера[ключ] = len(части)
                данные = чит._данные if чит else _пустой_pdf(self.milieu.organism, с._пустая)
                _оплатить(self.milieu.organism, len(данные))
                части.append(_pdf.PdfMergePart(
                    данные, [], чит._пароль if чит else None,
                    с._import.outline_item if с._import else None,
                    с._import.import_outline if с._import else False))
            номер = номера[ключ]
            страницы = части[номер].pages
            размещение.append((номер, len(страницы)))
            страницы.append(с._исх if чит else 0)
        начала = []
        всего = 0
        for часть in части:
            начала.append(всего)
            всего += len(часть.pages)
        порядок = [начала[номер] + смещение for номер, смещение in размещение]
        склеено = _либа(_pdf.merge_pdf, части, page_order=порядок)
        повороты = {}
        for i, с in enumerate(self._страницы):
            if с._поворот is None:
                continue
            исходный = 0 if с._пустая is not None else _исходный_поворот(с)
            if с._поворот != исходный:
                повороты[i] = с._поворот
        return _дописать(self.milieu, склеено, повороты, self._мета)

    @typhon_visible("Write the PDF to a file: write('out.pdf').")
    def write(self, stream: object) -> None:
        self.milieu.organism.stress(1)
        if not self._страницы:
            _отказ("cannot write a PDF without pages")
        _записать(self.milieu, stream, self._байты())

    @typhon_visible("Free the writer. Optional.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        self._страницы = []


@typhon_type
class PdfMerger:
    TYPHON_QUALNAME = "PyPDF2.PdfMerger"
    TYPHON_DESCRIPTION = (
        "Joins PDFs: PdfMerger(), append('a.pdf'), merge(position, 'b.pdf'), "
        "write('out.pdf'), close(). Works in a with block.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._п = PdfWriter(milieu)

    @typhon_constructor
    def _создать(self, strict: bool = False, fileobj: object = "") -> None:
        self.milieu.organism.stress(1)
        if strict:
            _отказ("strict=True is not supported by the PDF reader")
        if fileobj:
            _отказ("pass the output file to merger.write(fileobj)")

    @typhon_visible("Append all or some pages: append(fileobj, pages=None).")
    def append(self, fileobj: object, outline_item: object = None, pages: object = None,
               import_outline: bool = True) -> None:
        self._п.append(fileobj, outline_item, pages, import_outline)

    @typhon_visible("Insert pages of a file at a page position: merge(position, fileobj).")
    def merge(self, position: int, fileobj: object, outline_item: object = None,
              pages: object = None, import_outline: bool = True) -> None:
        self.milieu.organism.stress(1)
        self._п.merge(position, fileobj, outline_item, pages, import_outline)

    @typhon_visible("Set metadata: add_metadata({'/Title': ...}).")
    def add_metadata(self, infos: dict) -> None:
        self._п.add_metadata(infos)

    @typhon_visible("Write the joined PDF: write('out.pdf').")
    def write(self, fileobj: object) -> None:
        self._п.write(fileobj)

    @typhon_visible("Finish; the merger cannot be used afterwards.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        self._п._страницы = []


_СТАРЫЕ_ИМЕНА = {"PdfFileReader": "PdfReader", "PdfFileWriter": "PdfWriter",
                 "PdfFileMerger": "PdfMerger"}


class _СтарыеИменаPDF:
    """Имена, которые PyPDF2 3.0 убрал: отказ с заменой, как у самого пакета."""

    def _старое(self, имя):
        self.milieu.organism.stress(1)
        _отказ("%s is deprecated and was removed in PyPDF2 3.0.0. Use %s instead."
               % (имя, _СТАРЫЕ_ИМЕНА[имя]))

    @typhon_visible("Old name, removed in PyPDF2 3.0: use PdfReader.")
    def PdfFileReader(self, *args, **kwargs) -> None:
        self._старое("PdfFileReader")

    @typhon_visible("Old name, removed in PyPDF2 3.0: use PdfWriter.")
    def PdfFileWriter(self, *args, **kwargs) -> None:
        self._старое("PdfFileWriter")

    @typhon_visible("Old name, removed in PyPDF2 3.0: use PdfMerger.")
    def PdfFileMerger(self, *args, **kwargs) -> None:
        self._старое("PdfFileMerger")


@typhon_type
class PypdfModule(_СтарыеИменаPDF):
    """Точка входа `pypdf`."""

    TYPHON_MODULE = "pypdf"
    TYPHON_EXPORTS = {"PdfReader": PdfReader, "PdfWriter": PdfWriter}
    TYPHON_DESCRIPTION = (
        "PDF files, pypdf 5: pypdf.PdfReader('in.pdf') to read pages, text and metadata; "
        "pypdf.PdfWriter() to join, split, rotate pages and set metadata.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Removed in pypdf 5.0: use PdfWriter (append files, then write).")
    def PdfMerger(self, *args, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _отказ("PdfMerger is deprecated and was removed in pypdf 5.0.0. Use PdfWriter "
               "instead.")


@typhon_type
class PyPDF2Module(_СтарыеИменаPDF):
    """Точка входа `PyPDF2` — то же, что pypdf, и PdfMerger."""

    TYPHON_MODULE = "PyPDF2"
    TYPHON_EXPORTS = {"PdfReader": PdfReader, "PdfWriter": PdfWriter, "PdfMerger": PdfMerger}
    TYPHON_DESCRIPTION = "PDF files, PyPDF2 3.0: PdfReader, PdfWriter and PdfMerger."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None


# ═════════════════════════════════════════════════════════════════════════════════════
#                                   markitdown и doctools
# ═════════════════════════════════════════════════════════════════════════════════════

_ФОРМАТЫ_РАСШ = {"docx": "docx", "pptx": "pptx", "xlsx": "xlsx", "pdf": "pdf"}
_ТЕКСТОВЫЕ = ("txt", "md", "markdown", "csv", "tsv", "json", "xml", "html", "htm", "yaml",
              "yml", "log", "rst", "ini", "toml")
_РЕЖИМЫ = {"ignore": _read.Mode.IGNORE, "report": _read.Mode.REPORT,
           "extract": _read.Mode.EXTRACT}


def _открыть_документ(milieu, данные, пароль=None, скрытое=None, вторичное=None, спорное=True):
    """Документ семейства с общим реестром и мостом существа (create/open ядра — своё
    существо, поэтому сборка здесь, публичными классами)."""
    мост = _Мост(milieu.organism)
    пределы = None
    if скрытое is not None or вторичное is not None or not спорное:
        пределы = _read.Limits(
            hidden=_read.HiddenConfig.all(_РЕЖИМЫ[скрытое]) if скрытое else None,
            secondary=_read.SecondaryConfig.all(_РЕЖИМЫ[вторичное]) if вторичное else None,
            pdf_show_uncertain=спорное, pdf_media=False)
    plain = данные
    for расшифровщик in _РЕЕСТР.decryptors:
        открытое = _либа(расшифровщик, данные, пароль, мост)
        if открытое is not None:
            plain = открытое
            break
    формат = None
    for нюхач in _РЕЕСТР.sniffers:
        формат = _либа(нюхач, plain, мост)
        if формат:
            break
    if формат is None:
        мост.вернуть_всё()
        _отказ("the file is not a DOCX, PPTX, XLSX or PDF document")
    док = _viz.Document(plain, формат, мост, _РЕЕСТР, limits=пределы)
    док.cache["password"] = пароль
    return док, мост


def _таблица_csv(текст, разделитель):
    import csv
    import io
    строки = list(csv.reader(io.StringIO(текст), delimiter=разделитель))
    if not строки:
        return ""
    ширина = max(len(с) for с in строки)
    строки = [с + [""] * (ширина - len(с)) for с in строки]
    out = ["| " + " | ".join(строки[0]) + " |", "| " + " | ".join(["---"] * ширина) + " |"]
    out += ["| " + " | ".join(с) + " |" for с in строки[1:]]
    return "\n".join(out)


@typhon_type
class DocumentConverterResult:
    TYPHON_QUALNAME = "markitdown.DocumentConverterResult"
    TYPHON_DESCRIPTION = ("Result of MarkItDown.convert(): text_content and markdown (the "
                          "same text), title.")

    def __init__(self, milieu, текст=None, заголовок=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._т = текст
        self._з = заголовок

    @typhon_visible("The document as Markdown text.")
    @property
    def text_content(self) -> str:
        self.milieu.organism.stress(1)
        return self._т

    @typhon_visible("The document as Markdown text (same as text_content).")
    @property
    def markdown(self) -> str:
        self.milieu.organism.stress(1)
        return self._т

    @typhon_visible("Document title when known, else None.")
    @property
    def title(self) -> str | None:
        self.milieu.organism.stress(1)
        return self._з


@typhon_type
class MarkItDown:
    TYPHON_QUALNAME = "markitdown.MarkItDown"
    TYPHON_DESCRIPTION = (
        "Converts files to Markdown: MarkItDown().convert('file') for DOCX, PPTX, XLSX, PDF "
        "and text files (TXT, MD, CSV, JSON, HTML). Returns a result with text_content.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_constructor
    def _создать(self, enable_plugins: bool = False, **kwargs) -> None:
        self.milieu.organism.stress(1)
        if enable_plugins or kwargs:
            _отказ("MarkItDown supports local conversion with built-in converters only; "
                   "unsupported options: " + ", ".join(sorted([*kwargs] + (["enable_plugins"] if enable_plugins else []))))

    @typhon_visible("Convert a local file or stream to Markdown. file_extension (e.g. .tsv) hints the text format. Returns a "
                    "DocumentConverterResult (.text_content).")
    def convert(self, source: object, file_extension: str = None, **kwargs) -> "DocumentConverterResult":
        self.milieu.organism.stress(1)
        if kwargs:
            _отказ("unsupported conversion options: " + ", ".join(sorted(kwargs)))
        if file_extension is not None and not isinstance(file_extension, str):
            _не_тот_тип("file_extension must be a suffix such as '.csv'")
        if is_script_file(source):
            имя = script_file_name(source) or ""
        elif isinstance(source, str):
            имя = source
            if re.match(r"^[a-z]+://", source):
                _отказ("network sources are restricted here: download is not available, "
                       "convert a local file")
        else:
            _не_тот_тип("convert() takes a file name or a file opened with 'rb'")
        данные = _прочитать(self.milieu, source)
        расш = имя.rsplit(".", 1)[-1].lower() if "." in имя else ""
        if file_extension is not None:
            расш = file_extension.lower().lstrip(".")
        if расш in _ТЕКСТОВЫЕ and данные[:2] != b"PK" and данные[:5] != b"%PDF-":
            текст = данные.decode("utf-8", "replace")
            if расш in ("csv", "tsv"):
                текст = _таблица_csv(текст, "\t" if расш == "tsv" else ",")
            elif расш in ("html", "htm"):
                текст = _html_в_md(текст)
            return DocumentConverterResult(self.milieu, текст)
        док, мост = _открыть_документ(self.milieu, данные, None, "ignore", "ignore")
        try:
            md = _либа(док.markdown)
        finally:
            мост.вернуть_всё()
        заголовок = None
        м = re.match(r"#\s+(.+)", md)
        if м:
            заголовок = м.group(1).strip()
        return DocumentConverterResult(self.milieu, md, заголовок)

    @typhon_visible("Same as convert() for a local file.")
    def convert_local(self, path: str, **kwargs) -> "DocumentConverterResult":
        return self.convert(path, **kwargs)


def _html_в_md(html):
    """Грубо: заголовки, абзацы, списки, жирный — разметкой; прочие теги прочь."""
    т = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", html)
    for n in range(1, 7):
        т = re.sub(r"(?is)<h%d[^>]*>(.*?)</h%d>" % (n, n),
                   lambda м, n=n: "\n\n" + "#" * n + " " + м.group(1).strip() + "\n\n", т)
    т = re.sub(r"(?is)<(b|strong)[^>]*>(.*?)</\1>", r"**\2**", т)
    т = re.sub(r"(?is)<(i|em)[^>]*>(.*?)</\1>", r"*\2*", т)
    т = re.sub(r"(?is)<li[^>]*>", "\n- ", т)
    т = re.sub(r"(?is)<br\s*/?>", "\n", т)
    т = re.sub(r"(?is)</?(p|div|ul|ol|tr|table|section|article)[^>]*>", "\n\n", т)
    т = re.sub(r"(?s)<[^>]+>", "", т)
    т = _ooxml.unescape(т)
    return re.sub(r"\n{3,}", "\n\n", т).strip()


@typhon_type
class MarkitdownModule:
    TYPHON_MODULE = "markitdown"
    TYPHON_EXPORTS = {"MarkItDown": MarkItDown}
    TYPHON_DESCRIPTION = ("Files to Markdown: markitdown.MarkItDown().convert('file')"
                          ".text_content.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None


# ── doctools: своё ──

_ГОСТ = ("gost-7.32", "gost-2.105-eskd", "gost-r-7.0.97")
def _картинки_разметки(milieu, html, формат, budget):
    root = _либа(_ooxml.parse_tree, html, budget)
    blobs, sources = set(), {}
    stack = [root]
    while stack:
        node = stack.pop()
        budget.stress(1)
        if node.tag == "blob":
            blobs.add(node.attrs.get("id"))
        elif node.tag == "img" and node.attrs.get("src"):
            sources[node.attrs["src"]] = None
        stack.extend(reversed(node.children))
    images = {}
    for src in sources:
        if src in blobs or src.startswith(("data:", "#", "{")) or re.match(r"^[a-z]+://", src):
            continue
        data = _прочитать(milieu, src, "image")
        if формат == "pdf" and (src.lower().endswith(".svg") or
                                data.lstrip().startswith((b"<svg", b"<?xml"))):
            if _img is None:
                _отказ("SVG pictures in PDF need a PNG version here: convert it first")
            data = _svg_в_png(milieu, data)
        images[src] = data
    return images


def _svg_в_png(milieu, svg, масштаб=2.0):
    мост = _ИмгМост(milieu.organism)
    try:
        кадр = _img.render_svg(svg.decode("utf-8", "replace"), multiplier=масштаб,
                               homeostasis=мост)
        return bytes(_img.encode_png(кадр, homeostasis=мост))
    except Exception as беда:                                  # noqa: BLE001
        _отказ("the SVG picture could not be drawn: %s" % _текст_либы(беда))


if _img is not None:
    class _ИмгМост(_img.Homeostasis):
        """Существо microimg, тратящее из существа прогона (как в фасаде Pillow)."""

        def __init__(self, организм=None):
            self._общий = организм
            self._живое = 0
            super().__init__(_img.Limits())

        def stress(self, n=1):
            super().stress(n)
            self._общий.stress(n if n.__class__ is int else _целая_цена(n))

        @property
        def cortisol(self):
            return self._живое

        @cortisol.setter
        def cortisol(self, значение):
            старое = self._живое
            if значение > старое:
                прирост = значение - старое
                self._общий.charge(прирост)
            elif значение < старое:
                убыль = старое - значение
                self._общий.release(убыль)
            self._живое = значение


@typhon_type
class DocTools:
    """Точка входа `doctools`: то, чего у пакетов-образцов нет, а либа умеет."""

    TYPHON_MODULE = "doctools"
    TYPHON_DESCRIPTION = (
        "Document tools: make DOCX, PDF, PPTX, XLSX from Markdown "
        "or HTML, with Russian GOST styles (gost-7.32 research report, gost-2.105-eskd "
        "engineering documents, gost-r-7.0.97 office papers); convert DOCX, PPTX, XLSX to "
        "PDF; join, cut and split PDFs by page ranges; read any document as Markdown, HTML "
        "or text with control over hidden and secondary content; draw pages to PNG, BMP or "
        "SVG at any resolution.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        "GOST styles for create(): 'gost-7.32' (research reports: serif 14 pt, 1.5 lines, "
        "margins 30/15/20/20 mm, page numbers), 'gost-2.105-eskd' (engineering documents, "
        "ESKD frame and title block in PDF), 'gost-r-7.0.97' (office papers: sans). As a list of names.")
    @property
    def styles(self) -> list:
        self.milieu.organism.stress(1)
        return list(_ГОСТ)

    @typhon_visible(
        "Make a document: create(path, markdown=None, html=None, style=None). The format "
        "follows the extension (.docx, .pdf, .pptx, .xlsx). Markdown works for DOCX and "
        "PDF; PPTX takes HTML with <presentation><slide>…</slide></presentation>, XLSX "
        "takes <workbook><sheet name='…'>…</sheet></workbook>. style is one of the GOST "
        "styles (DOCX and PDF). XLSX formula cells become text by default. formulas=True writes checked formulas. The ESKD frame and title block require PDF. "
        "<img src='pic.png'> takes pictures from files. Use inline CSS in HTML to format "
        "text (color, background, font-size, font-weight…), "
        "paragraphs and their containers (border, background, margin-*, text-indent, "
        "line-height, text-align, page-break-before/after) and table cells (background, "
        "borders, padding-*, vertical-align). Support depends on the format and the element. "
        "Returns warnings reported by the writer, "
        "such as '[IGNORED] xlsx <td>: style line-height: not expressible in xlsx'. "
        "A missing image or required profile feature reported by the writer stops creation.")
    def create(self, path: str, markdown: str = None, html: str = None,
               style: str = None, formulas: bool = False) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(path, str):
            _не_тот_тип("path must be a file name")
        формат = _ФОРМАТЫ_РАСШ.get(path.rsplit(".", 1)[-1].lower() if "." in path else "")
        if формат is None:
            _отказ("the file name must end in .docx, .pdf, .pptx or .xlsx")
        if (markdown is None) == (html is None):
            _не_тот_тип("give exactly one of markdown= or html=")
        источник = markdown if markdown is not None else html
        if not isinstance(источник, str):
            _не_тот_тип("markdown and html are text")
        _оплатить_текст(self.milieu.organism, источник)
        if style is not None and style not in _ГОСТ:
            _отказ("style must be one of 'gost-7.32', 'gost-2.105-eskd', 'gost-r-7.0.97'")
        if style is not None and формат not in ("docx", "pdf"):
            _отказ("GOST styles apply to DOCX and PDF")
        if markdown is not None and формат in ("pptx", "xlsx"):
            _отказ("PPTX and XLSX are made from HTML: <presentation><slide>…</slide>"
                   "</presentation> or <workbook><sheet name='Sheet1'>…</sheet></workbook>")
        мост = _Мост(self.milieu.organism)
        try:
            разметка = html
            if markdown is not None:
                конв = _либа(_РЕЕСТР.need, "markup", "markdown")
                разметка = _либа(конв.to_html, markdown, style, мост)
            картинки = _картинки_разметки(self.milieu, разметка, формат, мост)
            писатель = _либа(_РЕЕСТР.need, "writers", формат)
            options = {"formula_mode": "checked" if formulas else "text"} if формат == "xlsx" else {}
            данные = _либа(писатель.write_complete, разметка, style, картинки or None, None, мост, **options)
            предупреждения = _тексты_предупреждений(мост)
        finally:
            мост.вернуть_всё()
        _записать(self.milieu, path, данные)
        return предупреждения

    @typhon_visible("office_xml::Append formatted HTML to an existing Office file and save a copy. "
                    "For Word pass a body fragment, for PowerPoint pass layout='Name' or '#2', "
                    "for Excel pass sheet='New sheet' and formulas=True to allow checked formula cells. Pictures use declared file paths. Returns writer warnings.")
    def append(self, path: str, out: str, html: str, layout: str = None, sheet: str = None, formulas: bool = False) -> list:
        _оплатить_текст(self.milieu.organism, html)
        document, bridge = _открыть_документ(self.milieu, _прочитать(self.milieu, path))
        try:
            fmt = document.format
            if (fmt not in ("docx", "xlsx", "pptx") or (layout is not None) != (fmt == "pptx")
                    or (sheet is not None) != (fmt == "xlsx")):
                _отказ("append takes a DOCX fragment, a PPTX layout or a new XLSX sheet name")
            images = _картинки_разметки(self.milieu, html, fmt, bridge)
            editor = _либа(lambda: document.edit)
            if fmt == "pptx":
                _либа(editor.append_slide, layout, html, images=images)
            elif fmt == "xlsx":
                _либа(editor.append_sheet, sheet, html, images=images, formulas=formulas)
            else:
                _либа(editor.insert_markup, html=html, images=images)
            data = _либа(document.save)
            warnings = _тексты_предупреждений(bridge)
            _записать(self.milieu, out, data)
            return warnings
        finally:
            bridge.вернуть_всё()

    @typhon_visible(
        "Read a document: read(path, as_='markdown', hidden='ignore', secondary='report', "
        "password=None, show_uncertain=True). as_ is 'markdown', 'html' or 'text'. hidden is what to do with "
        "text a reader cannot see (white on white, tiny font, hidden rows, off-page): "
        "'ignore', 'report' (say it is there) or 'extract' (include it, marked). "
        "secondary is the same for notes, comments, metadata, alt text. "
        "show_uncertain controls PDF text whose visibility cannot be established. For DOCX, HTML reads the logical body; read_document with pages returns laid-out pages including headers.")
    def read(self, path: str, as_: str = "markdown", hidden: str = "ignore",
             secondary: str = "report", password: str = None, show_uncertain: bool = True) -> str:
        self.milieu.organism.stress(1)
        if as_ not in ("markdown", "html", "text"):
            _отказ("as_ must be 'markdown', 'html' or 'text'")
        for з, что in ((hidden, "hidden"), (secondary, "secondary")):
            if з not in _РЕЖИМЫ:
                _отказ("%s must be 'ignore', 'report' or 'extract'" % что)
        док, мост = _открыть_документ(self.milieu, _прочитать(self.milieu, path), password,
                                      hidden, secondary, спорное=show_uncertain)
        try:
            if as_ == "html":
                return _либа(док.html)
            md = _либа(док.markdown)
            return _md_в_текст(md) if as_ == "text" else md
        finally:
            мост.вернуть_всё()

    @typhon_visible("Number of pages of a document (DOCX, PPTX, XLSX and PDF are laid out "
                    "as pages).")
    def page_count(self, path: str, password: str = None) -> int:
        self.milieu.organism.stress(1)
        док, мост = _открыть_документ(self.milieu, _прочитать(self.milieu, path), password)
        try:
            return len(_либа(lambda: док.pages))
        finally:
            мост.вернуть_всё()

    @typhon_visible("Size of a page in points as (width, height): page_size(path, page=0).")
    def page_size(self, path: str, page: int = 0, password: str = None) -> tuple:
        self.milieu.organism.stress(1)
        док, мост = _открыть_документ(self.milieu, _прочитать(self.milieu, path), password)
        try:
            return tuple(_либа(lambda: док.pages[page]).size)
        except IndexError:
            _отказ("page number out of range")
        finally:
            мост.вернуть_всё()

    @typhon_visible(
        "Draw a page to a picture file: render(path, out, page=0, dpi=144, glyphs='text'). "
        "out ending in .png or .bmp gives a raster at dpi (72 is 1 px per point); .svg "
        "gives a vector page with letters as text (glyphs='text', searchable) or as "
        "outlines (glyphs='curves', exact without fonts). background is the paper under "
        "a raster: 'white' (default), a hex color 'RRGGBB', or None to keep it "
        "transparent. Returns (width, height) in pixels, or in points for SVG.")
    def render(self, path: str, out: str, page: int = 0, dpi: float = 144,
               glyphs: str = "text", background: object = "white",
               password: str = None) -> tuple:
        self.milieu.organism.stress(1)
        if not isinstance(out, str) or "." not in out:
            _не_тот_тип("out must be a file name ending in .png, .bmp or .svg")
        вид = out.rsplit(".", 1)[-1].lower()
        if вид not in ("png", "bmp", "svg"):
            _отказ("out must end in .png, .bmp or .svg")
        if glyphs not in ("text", "curves"):
            _отказ("glyphs must be 'text' or 'curves'")
        _число(dpi, "dpi")
        if not 1 <= dpi <= 2400:
            _отказ("dpi must be from 1 to 2400")
        док, мост = _открыть_документ(self.milieu, _прочитать(self.milieu, path), password)
        try:
            страницы = _либа(lambda: док.pages)
            if isinstance(page, bool) or not isinstance(page, int) or \
                    not 0 <= page < len(страницы):
                _отказ("page number out of range")
            стр = страницы[page]
            if вид == "svg":
                svg = _либа(стр.svg, glyphs)
                данные = svg.encode("utf-8") if isinstance(svg, str) else bytes(svg)
                размер = tuple(стр.size)
            else:
                растр = _либа(стр.render, dpi)
                if background is not None:
                    _подложить(self.milieu, растр, background)
                данные = _либа(растр.png) if вид == "png" else _либа(растр.bmp)
                размер = (растр.width, растр.height)
        finally:
            мост.вернуть_всё()
        _записать(self.milieu, out, данные)
        return размер

    @typhon_visible(
        "Convert a document to PDF: to_pdf(path, out, glyphs='text'). DOCX, PPTX and XLSX are "
        "laid out as when drawn: fonts embedded, text searchable and copyable, shapes and "
        "pictures as vectors; glyphs='curves' writes letters as outlines. A PDF is copied as "
        "it is.")
    def to_pdf(self, path: str, out: str, glyphs: str = "text",
               password: str = None) -> None:
        self.milieu.organism.stress(1)
        _записать(self.milieu, out, _в_pdf(self.milieu, path, glyphs, password))

    @typhon_visible(
        "Join documents into one PDF: merge(['a.pdf', 'b.docx', ('c.pdf', '2-4,z')], "
        "'out.pdf'). Office files are converted first. A part may pick pages with a range "
        "string counted from 1, as qpdf: '2-4', 'z' (last), 'r2' (second from the end), "
        "'9-3' (backwards). Links, bookmarks and form fields come along.")
    def merge(self, parts: list, out: str, password: str = None) -> int:
        self.milieu.organism.stress(1)
        if not isinstance(parts, (list, tuple)) or not parts:
            _не_тот_тип("parts is a non-empty list of file names or (file, pages) pairs")
        куски = []
        for часть in parts:
            if isinstance(часть, (list, tuple)) and len(часть) == 2:
                путь, страницы = часть
            else:
                путь, страницы = часть, None
            if страницы is not None and not isinstance(страницы, str):
                _не_тот_тип("pages of a part are a range string such as '2-4,z'")
            данные = _в_pdf(self.milieu, путь, "text", password)
            длина = len(данные)
            _оплатить(self.milieu.organism, длина)
            куски.append((данные, страницы, password))
        итог = _либа(_pdf.merge_pdf, куски)
        _записать(self.milieu, out, итог)
        return self._число_страниц(итог)

    def _число_страниц(self, данные):
        мост = _Мост(self.milieu.organism)
        try:
            return len(_либа(_pdf.collect_page_nodes, _pdf.PdfPages(данные, мост).doc, мост))
        finally:
            мост.вернуть_всё()

    @typhon_visible(
        "Cut pages out of a PDF into a new one: pdf_pages(path, out, '1,3-5,z'). Pages "
        "count from 1, as qpdf. Returns the number of pages written.")
    def pdf_pages(self, path: str, out: str, pages: str, password: str = None) -> int:
        self.milieu.organism.stress(1)
        if not isinstance(pages, str):
            _не_тот_тип("pages is a range string such as '1,3-5,z'")
        данные = _в_pdf(self.milieu, path, "text", password)
        итог = _либа(_pdf.extract_pdf_pages, данные, pages, password=password)
        _записать(self.milieu, out, итог)
        return self._число_страниц(итог)

    @typhon_visible(
        "Split a PDF into files: split(path, 'part_{n}.pdf', ranges=None). Without ranges "
        "every page becomes a file; ranges=['1-2', '3-z'] gives one file per range. {n} is "
        "replaced by 1, 2, 3… Returns the list of file names.")
    def split(self, path: str, pattern: str, ranges: list = None,
              password: str = None) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(pattern, str) or "{n}" not in pattern:
            _не_тот_тип("pattern is a file name with {n}, such as 'page_{n}.pdf'")
        if ranges is not None and (not isinstance(ranges, (list, tuple)) or
                                   not all(isinstance(р, str) for р in ranges)):
            _не_тот_тип("ranges is a list of range strings such as ['1-2', '3-z']")
        данные = _в_pdf(self.milieu, path, "text", password)
        части = _либа(_pdf.split_pdf, данные, list(ranges) if ranges else None,
                      password=password)
        имена = []
        for n, часть in enumerate(части, 1):
            имя = pattern.replace("{n}", str(n))
            _записать(self.milieu, имя, часть)
            имена.append(имя)
        return имена


def _в_pdf(milieu, путь, glyphs="text", пароль=None):
    """Файл → байты PDF: PDF как есть, DOCX/PPTX/XLSX — третьим видом отрисовки microviz
    (сцена → PDF: текст текстом со встроенными шрифтами, вектор вектором)."""
    if glyphs not in ("text", "curves"):
        _отказ("glyphs must be 'text' or 'curves'")
    данные = _прочитать(milieu, путь)
    if данные[:5] == b"%PDF-":
        return данные
    док, мост = _открыть_документ(milieu, данные, пароль)
    try:
        вид = _либа(_РЕЕСТР.need, "view", док.format)
        if not hasattr(вид, "pdf"):
            _отказ("this document cannot be converted to PDF here")
        return _либа(вид.pdf, док, glyphs)
    finally:
        мост.вернуть_всё()


def _подложить(milieu, растр, фон):
    """Растр страницы (BGRA, у PDF фон прозрачный) — на бумагу цвета `фон`."""
    if фон == "white":
        цвет = "FFFFFF"
    elif фон == "black":
        цвет = "000000"
    else:
        цвет = _цвет_hex(фон, "background")
    if _img is None:
        _отказ("background needs a raster helper that is missing here; pass "
               "background=None")
    ш, в = растр.width, растр.height
    холст = bytearray(len(растр.bgra))
    мост = _ИмгМост(milieu.organism)
    к, з, с = int(цвет[0:2], 16), int(цвет[2:4], 16), int(цвет[4:6], 16)
    _img.fill(холст, ш, в, (с, з, к, 255), homeostasis=мост)
    _img.alpha_blit(холст, ш, в, bytes(растр.bgra), ш, в, 0, 0, 1.0, "bgra8",
                    homeostasis=мост)
    растр.bgra = bytes(холст)


# ═════════════════════════ группы промпта ═════════════════════════
#
# Основной блок промпта — то, что пишут почти в каждом скрипте; прочее — в группах (модель
# видит их имена и просит раздел по имени). Метка группы ставится в описание члена здесь,
# одним списком, а не в сотне декораторов: так виден весь раскрой разом.

_ГРУППЫ = {
    "office_xml": {"OfficeXmlElement": None},
    "office_lines": {"LineFormat": None},
    "submodules": {
        "DocxModule": ["shared", "enum", "text", "table", "section", "style",
                       "WD_PARAGRAPH_ALIGNMENT", "WD_COLOR", "WD_CELL_VERTICAL_ALIGNMENT",
                       "WD_ORIENTATION", "WD_SECTION_START"],
        "OpenpyxlModule": ["styles", "utils"],
        "PptxModule": ["util", "dml", "color", "enum", "text", "shapes", "chart", "data",
                       "PP_PARAGRAPH_ALIGNMENT", "MSO_VERTICAL_ANCHOR", "MSO_AUTO_SHAPE_TYPE"],
    },
    "docx_more": {
        "Section": ["left_margin", "right_margin", "top_margin", "bottom_margin",
                    "header_distance", "footer_distance", "gutter", "start_type",
                    "different_first_page_header_footer", "first_page_header",
                    "first_page_footer", "even_page_header", "even_page_footer"],
        "HeaderFooter": ["tables", "add_table", "is_linked_to_previous"],
        "ParagraphFormat": ["left_indent", "right_indent", "first_line_indent",
                            "keep_with_next", "keep_together", "page_break_before",
                            "widow_control"],
        "RunFont": ["double_strike", "all_caps", "small_caps", "hidden", "superscript",
                    "subscript", "highlight_color", "strike"],
        "Run": ["add_tab", "add_text", "style"],
        "Paragraph": ["clear", "insert_paragraph_before", "hyperlinks", "add_hyperlink"],
        "DocxHyperlink": None,
        "Style": ["style_id", "base_style", "type", "paragraph_format"],
        "ColorFormat": ["type"],
        "Table": ["columns", "add_column", "autofit", "alignment"],
        "Row": ["height"], "Column": ["cells", "width"],
        "TableCell": ["tables", "add_table", "width", "vertical_alignment", "paragraphs",
                      "add_paragraph"],
        "InlineShape": ["width", "height"],
        "Document": ["add_section", "inline_shapes", "close"],
        "CoreProperties": ["subject", "keywords", "comments", "category",
                           "last_modified_by", "content_status", "language",
                           "identifier", "version", "revision", "created", "modified",
                           "last_printed"],
    },
    "xlsx_more": {
        "Worksheet": ["iter_cols", "columns", "min_row", "min_column", "dimensions",
                      "parent", "unmerge_cells", "merged_cells", "sheet_properties",
                      "sheet_view", "insert_cols", "delete_cols", "auto_filter",
                      "row_dimensions"],
        "Workbook": ["index", "move_sheet", "remove_sheet", "properties", "close",
                     "copy_worksheet"],
        "Cell": ["data_type", "is_date", "parent", "offset", "has_style", "hyperlink",
                 "column_letter", "border", "alignment"],
        "Font": None, "PatternFill": None, "Side": None, "Border": None, "Alignment": None,
        "ExcelHyperlink": None, "Color": None, "MultiCellRange": None, "ColumnDimension": ["hidden"],
        "RowDimension": ["hidden"], "AutoFilter": None, "SheetProperties": None,
        "SheetView": None,
        "OpenpyxlModule": ["coordinate_to_tuple", "range_boundaries", "cell"],
    },
    "pptx_more": {
        "Shape": ["rotation", "placeholder_format", "line", "shapes", "shape_id", "name",
                  "is_placeholder", "has_chart", "chart", "has_table"],
        "TextFrame": ["auto_size", "margin_left", "margin_right", "margin_top",
                      "margin_bottom", "fit_text", "vertical_anchor", "clear"],
        "TextParagraph": ["space_before", "space_after", "line_spacing", "add_line_break",
                          "clear"],
        "TextRun": ["hyperlink"], "Hyperlink": None,
        "TextFont": ["underline", "name"], "ParagraphFont": ["underline", "name"],
        "FillFormat": ["type", "background"],
        "FillColor": ["theme_color"],
        "SlideTable": ["first_row", "first_col", "last_row", "horz_banding", "vert_banding",
                       "rows", "columns"],
        "SlideTableRow": None, "SlideTableColumn": None,
        "SlideTableCell": ["margin_left", "margin_right", "margin_top", "margin_bottom",
                           "merge", "is_merge_origin", "is_spanned", "vertical_anchor",
                           "fill", "text_frame"],
        "PptxChart": None, "ChartTitle": None, "ChartLegend": None,
        "Slide": ["background", "slide_id", "name", "has_notes_slide", "slide_layout"],
        "SlideBackground": None,
        "SlideLayout": ["placeholders", "slide_master"], "SlideMaster": None,
        "Slides": ["index", "get"], "SlideShapes": ["placeholders"],
        "Presentation": ["slide_masters", "core_properties", "close"],
        "PlaceholderFormat": None,
    },
    "pdf_more": {
        "PageImages": None, "ImageFile": None,
        "PageObject": ["cropbox", "images", "page_number"],
        "RectangleObject": ["left", "bottom", "right", "top", "lower_left", "upper_right"],
        "DocumentInformation": ["subject", "creator", "producer", "keywords",
                                "creation_date", "modification_date", "items", "keys"],
        "PdfReader": ["decrypt", "is_encrypted", "get_num_pages", "get_page", "close"],
        "PdfWriter": ["insert_page", "remove_page", "append_pages_from_reader", "encrypt",
                      "close", "add_blank_page"],
        "PdfMerger": ["merge", "add_metadata", "close"],
        "PypdfModule": ["PdfFileReader", "PdfFileWriter", "PdfFileMerger"],
        "PyPDF2Module": ["PdfFileReader", "PdfFileWriter", "PdfFileMerger"],
    },
}


def _в_группы():
    import inspect
    классы = {к.__name__: к for к in list(globals().values()) if isinstance(к, type)}
    for группа, по_классам in _ГРУППЫ.items():
        for имя_класса, члены in по_классам.items():
            класс = классы[имя_класса]
            if члены is None:
                члены = [и for и in dir(класс) if not и.startswith("_")]
            for имя in члены:
                член = inspect.getattr_static(класс, имя, None)
                ф = член.fget if isinstance(член, property) else член
                описание = getattr(ф, "_typhon_description", None)
                if описание is None:
                    continue
                if описание.startswith("+::"):          # своё расширение — и в группе
                    описание = группа + "," + описание
                elif "::" in описание:
                    continue
                else:
                    описание = группа + "::" + описание
                setattr(ф, "_typhon_description", описание)
    for перечень in _ПЕРЕЧНИ:
        for имя in dir(перечень):
            член = inspect.getattr_static(перечень, имя, None)
            if isinstance(член, property):
                описание = getattr(член.fget, "_typhon_description", "")
                if описание and "::" not in описание:
                    setattr(член.fget, "_typhon_description", "enums::" + описание)


_в_группы()


# ═════════════════════════ объявление ═════════════════════════

ФАСАД = Facade(
    name="Documents",
    description=(
        "Office documents and PDF: python-docx (`docx`), openpyxl (`openpyxl`), "
        "python-pptx (`pptx`), pypdf (`pypdf`, also `PyPDF2`), markitdown (`markitdown`). "
        "`doctools` makes DOCX/PDF/PPTX/XLSX from Markdown or HTML (with GOST styles), "
        "reads documents with control over hidden content, converts to PDF and draws pages "
        "to PNG/SVG. Files are given by name or as a file opened with 'rb'/'wb'."),
    objects=[RGBColor, Length, OfficeXmlElement, DocxModule, Document, Paragraph, DocxHyperlink, ParagraphFormat, Run, RunFont, ColorFormat,
             Style, Table, Row, Column, TableCell, Section, HeaderFooter, InlineShape,
             CoreProperties, Styles,
             OpenpyxlModule, Workbook, Worksheet, WorksheetIterator, Cell, Color, Font, PatternFill, Side,
             Border, Alignment, ExcelHyperlink, MultiCellRange, DimensionHolder, ColumnDimension, RowDimension, AutoFilter,
             SheetProperties, SheetView,
             PptxModule, Presentation, Slides, Slide, SlideShapes, Shape, Connector, AdjustmentCollection, DrawingShape, DrawingShapes, PlaceholderFormat,
             TextFrame, TextParagraph, TextRun, TextFont, ParagraphFont, FillColor,
             FillFormat, LineFormat, Hyperlink, SlideTable, SlideTableRow, SlideTableColumn,
             SlideTableCell, CategoryChartData, PptxChart, SlidePlaceholders, ChartTitle, ChartLegend,
             SlideLayouts, SlideLayout, SlideMaster, SlideBackground, NotesSlide,
             PypdfModule, PyPDF2Module, PdfReader, PdfWriter, PdfMerger, PageObject,
             RectangleObject, DocumentInformation, PageImages, ImageFile,
             MarkitdownModule, MarkItDown, DocumentConverterResult, DocTools] + _ПЕРЕЧНИ,
    entries={"docx": DocxModule, "openpyxl": OpenpyxlModule, "pptx": PptxModule,
             "pypdf": PypdfModule, "PyPDF2": PyPDF2Module, "markitdown": MarkitdownModule,
             "doctools": DocTools},
    python_modules=dict(
        [(м, "docx") for м in ("docx", "docx.oxml", "docx.oxml.ns", "docx.shared", "docx.enum", "docx.enum.text",
                               "docx.enum.table", "docx.enum.section", "docx.enum.style", "docx.enum.dml")]
        + [(м, "openpyxl") for м in ("openpyxl", "openpyxl.xml", "openpyxl.xml.functions", "openpyxl.styles", "openpyxl.utils",
                                     "openpyxl.utils.cell", "openpyxl.worksheet", "openpyxl.worksheet.hyperlink")]
        + [(м, "pptx") for м in ("pptx", "pptx.oxml", "pptx.oxml.ns", "pptx.oxml.xmlchemy", "pptx.util", "pptx.dml", "pptx.dml.color",
                                 "pptx.enum", "pptx.enum.dml", "pptx.enum.text", "pptx.enum.shapes",
                                 "pptx.enum.chart", "pptx.chart", "pptx.chart.data")]
        + [("pypdf", "pypdf"), ("PyPDF2", "PyPDF2"), ("markitdown", "markitdown"),
           ("doctools", "doctools")]),
    groups=[
        Group("docx_layout", "Revise an existing Word file: open doc = docx.Document(source), set "
              "doc.sections[0].left_margin = docx.shared.Pt(72), then use p = doc.paragraphs[0] and "
              "p.paragraph_format.keep_with_next = True. For a rule use "
              "p.element.get_or_add_pPr().get_or_add_pBdr().border_side('bottom').set('w:val', 'single'). "
              "Save to a new path and reopen. See documents-making/references/docx-layout.md "
              "for the tested first-page footer, table and verification script."),
        Group("office_lines", "Word, Excel and PowerPoint shapes and connectors. For edge.line use "
              "line = edge.line, then line.compound = 'dbl', line.dash_style = 'dash', "
              "line.cap = 'rnd', line.tail_end = 'triangle'. line.reset('dash') restores inheritance. "
              "PowerPoint also accepts from pptx.enum.dml import MSO_LINE and line.dash_style = MSO_LINE.DASH."),
        Group("office_xml", "Edit a live Office part. Word: from docx.oxml import OxmlElement; from docx.oxml.ns import qn. "
              "For a new run r, use r.element.get_or_add_rPr().append(OxmlElement('w:b')). "
              "PowerPoint: from pptx.oxml.xmlchemy import OxmlElement. Excel: from openpyxl.xml.functions import Element. "
              "Use find() to edit existing properties, save to a new path and reopen."),
        Group("submodules", "Submodules as attributes — docx.shared, docx.enum.text, "
                            "openpyxl.styles, pptx.util, pptx.enum.shapes… (each is the "
                            "module itself) — and older names of enumerations"),
        Group("docx_more", "python-docx details: section margins and first/even page "
                           "headers, paragraph indents and keep rules, rarer font effects, "
                           "table columns and cell layout, style internals, more document "
                           "properties"),
        Group("xlsx_more", "openpyxl details: style objects' fields (Font, PatternFill, "
                           "Border, Side, Alignment, Color), merged ranges, autofilter, tab "
                           "color, gridlines, column insert/delete, hyperlinks, sheet order"),
        Group("pptx_more", "python-pptx details: shape outline, rotation, groups, text "
                           "frame margins and auto-size, paragraph spacing, table banding "
                           "and merging, chart title and legend, slide background, masters"),
        Group("pdf_more", "pypdf details: page boxes, metadata fields, encrypted files, "
                          "inserting and removing pages, old PyPDF2 names"),
        Group("enums", "All members of the enumerations (WD_*, PP_*, MSO_*, XL_*)"),
    ],
)
