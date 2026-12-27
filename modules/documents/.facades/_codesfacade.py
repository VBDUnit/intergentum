# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад кодов: QR и штрихкоды. microbarcode 1.0.0 (генерация), microqrdetect 1.1.0 (чтение),
microimg (растр). TyphonHeavy 0.7.1 / 0.8.0.

**Что видит модель.** Три пакета, готовые без импорта:

    qrcode    python-qrcode 8: qrcode.make(), QRCode(...).add_data().make().make_image(),
              SVG-фабрики, StyledPilImage с формами модулей и градиентами
    barcode   python-barcode: barcode.get('ean13', ..., writer=ImageWriter()).save(...)
    pyzbar    pyzbar.pyzbar.decode(картинка) — чтение QR: данные, рамка, многоугольник

**Совпадение с пакетом-образцом.** Матрица QR — та же, что у python-qrcode, бит в бит: маска
выбирается его же правилами штрафа (с теми же особенностями обхода, см. `_штраф_qrcode`), а при
заданной маске microbarcode даёт ту же матрицу (проверено на 192 сочетаниях). Растр — точные
пиксели: модуль — `box_size` пикселей, рамка — `border` модулей.

**Картинки других фасадов.** Для Pillow передать результат convert("RGB") через
кортеж (rgb.tobytes(), ширина, высота). Можно также передать путь или байты файла.

**Существо.** Обе либы принимают внешний организм из четырёх методов; им отдаётся существо
прогона через переходник, округляющий дробные цены вверх (существо берёт только целые).
"""

import math
import re
from contextlib import contextmanager

from _documents_runtime import (
    microimg as _img,
    ImageBudget as _ИмгМост,
    temporary as _temporary,
    read_stream as _прочитать_открытый,
    units as _целая,
)

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_release", "typhon_type",
               "typhon_visible", "typhon_constructor", "typhon_getitem", "typhon_iter",
               "typhon_len", "typhon_repr", "typhon_str", "typhon_exclude", "is_script_file",
               "script_file_write", "script_file_name")
try:
    from typhon_heavy import facade_kit as _кит
except ImportError:                                            # голый Python
    import facade_kit as _кит
(Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible, typhon_constructor,
 typhon_getitem, typhon_iter, typhon_len, typhon_repr, typhon_str, typhon_exclude,
 is_script_file, script_file_write, script_file_name) = (
    getattr(_кит, _и) for _и in _ИМЕНА_КИТА)

import microbarcode as _mb
import microqrdetect as _mq

БИТ_ДЛИНЫ = 32


def _оплатить(организм, длина):
    организм.stress_magnitude(длина, БИТ_ДЛИНЫ)
    организм.stress(длина)


class _Переходник:
    """Организм для microbarcode / microqrdetect: четыре метода, цены — целыми."""

    def __init__(self, организм):
        self._о = организм

    def stress(self, n=1):
        self._о.stress(_целая(n))

    def stress_magnitude(self, n, floor_bits):
        self._о.stress_magnitude(_целая(n), _целая(floor_bits))

    def charge(self, n):
        self._о.charge(_целая(n))

    def release(self, n):
        self._о.release(_целая(n))


# ═════════════════════════ отказы и файлы ═════════════════════════

def _отказ(текст):
    raise FacadeRefusal("value", текст)


def _не_тот_тип(текст):
    raise FacadeRefusal("type", текст)


_ОШИБКИ_ЛИБ = (_mb.MicrobarcodeError, _mq.MicroqrdetectError)
_ВЫГОРАНИЕ = (_mb.VegetativeError, _mq.VegetativeError)


def _текст_либы(беда):
    текст = str(беда).strip() or "the request was refused"
    текст = re.split(r",? got |: %r", текст, maxsplit=1)[0]
    return текст.rstrip(" :;,")


def _либа(функция, *арг, **кв):
    try:
        return функция(*арг, **кв)
    except _ВЫГОРАНИЕ:
        raise
    except _ОШИБКИ_ЛИБ as беда:
        _отказ(_текст_либы(беда))


def _прочитать(milieu, путь):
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
        _отказ("the file could not be read")
    длина = len(данные)
    milieu.organism.release(длина)          # заряд чтения: байты дальше держит декодер
    _оплатить(milieu.organism, длина)
    return данные


def _записать(milieu, путь, данные):
    if is_script_file(путь):
        _оплатить(milieu.organism, len(данные))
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


def _нужен_растр():
    if _img is None:
        _отказ("raster output is restricted here: save as .svg instead")


# ═════════════════════════ цвета ═════════════════════════

# Имена цветов, как у PIL.ImageColor (самые ходовые; прочие — шестнадцатеричной записью).
_ИМЕНА_ЦВЕТОВ = {
    "black": "000000", "white": "ffffff", "red": "ff0000", "green": "008000",
    "lime": "00ff00", "blue": "0000ff", "yellow": "ffff00", "cyan": "00ffff",
    "aqua": "00ffff", "magenta": "ff00ff", "fuchsia": "ff00ff", "gray": "808080",
    "grey": "808080", "silver": "c0c0c0", "maroon": "800000", "olive": "808000",
    "purple": "800080", "teal": "008080", "navy": "000080", "orange": "ffa500",
    "pink": "ffc0cb", "brown": "a52a2a", "gold": "ffd700", "indigo": "4b0082",
    "violet": "ee82ee", "darkblue": "00008b", "darkgreen": "006400", "darkred": "8b0000",
    "darkgray": "a9a9a9", "darkgrey": "a9a9a9", "lightgray": "d3d3d3", "lightgrey": "d3d3d3",
    "lightblue": "add8e6", "lightgreen": "90ee90", "beige": "f5f5dc", "ivory": "fffff0",
    "crimson": "dc143c", "coral": "ff7f50", "salmon": "fa8072", "tomato": "ff6347",
    "orangered": "ff4500", "chocolate": "d2691e", "tan": "d2b48c", "khaki": "f0e68c",
    "turquoise": "40e0d0", "skyblue": "87ceeb", "steelblue": "4682b4",
    "royalblue": "4169e1", "midnightblue": "191970", "darkslategray": "2f4f4f",
    "dimgray": "696969", "slategray": "708090", "forestgreen": "228b22",
    "seagreen": "2e8b57", "darkviolet": "9400d3", "darkorange": "ff8c00",
    "whitesmoke": "f5f5f5", "lavender": "e6e6fa", "mintcream": "f5fffa",
}


def _цвет(значение, что):
    """Цвет как у PIL: имя, '#rgb', '#rrggbb', (r, g, b) или (r, g, b, a) → (hex, alpha)."""
    if isinstance(значение, (tuple, list)) and len(значение) in (3, 4) and \
            all(isinstance(к, int) and not isinstance(к, bool) and 0 <= к <= 255
                for к in значение):
        return "#%02x%02x%02x" % tuple(значение[:3]), (значение[3] if len(значение) == 4
                                                          else 255)
    if isinstance(значение, str):
        с = значение.strip().lower()
        if с == "transparent":
            return "#ffffff", 0
        if с in _ИМЕНА_ЦВЕТОВ:
            return "#" + _ИМЕНА_ЦВЕТОВ[с], 255
        if re.fullmatch(r"#[0-9a-f]{3}", с):
            return "#" + "".join(ч * 2 for ч in с[1:]), 255
        if re.fullmatch(r"#[0-9a-f]{6}", с):
            return с, 255
        if re.fullmatch(r"#[0-9a-f]{8}", с):
            return с[:7], int(с[7:], 16)
    _отказ("unknown color specifier for %s: use a name such as 'black', '#rrggbb' or an "
           "(r, g, b) tuple" % что)


def _rgb(hex_):
    return int(hex_[1:3], 16), int(hex_[3:5], 16), int(hex_[5:7], 16)


def _смесь(а, б, t):
    """Цвет между а и б (hex) в доле t, как interp_color у python-qrcode."""
    t = min(1.0, max(0.0, t))
    ра, рб = _rgb(а), _rgb(б)
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(ра, рб))


def _окно_логотипа_qrcode(n, рамка, бокс):
    """Сторона логотипа в модулях и его отступ в пикселях — как в StyledPilImage."""
    ширина = (n + 2 * рамка) * бокс
    отступ = int((int(ширина / 2) - int(int(ширина / 4) / 2)) / бокс) * бокс
    return ширина - 2 * отступ, отступ


# ═════════════════════════ выбор маски, как у python-qrcode ═════════════════════════
#
# python-qrcode выбирает маску своей оценкой штрафа (правила ISO 18004 §7.8.3 с особенностями
# обхода: в правиле 2 после несовпадения правого столбца пропускается следующий квадрат, в
# правиле 3 — окно сдвигается на 2, если его последний модуль тёмный, и последнее окно строки
# не проверяется). Чтобы матрица совпадала с пакетом бит в бит, оценка здесь та же по
# смыслу; служебные области (формат, версия) при оценке светлые, как у него в пробном проходе.

def _штраф_qrcode(m):
    n = len(m)
    штраф = 0
    # правило 1: серии одного цвета ≥ 5 — по (длина - 2)
    for линии in (m, list(zip(*m))):
        for ряд in линии:
            пред = ряд[0]
            длина = 0
            for к in ряд:
                if к == пред:
                    длина += 1
                else:
                    if длина >= 5:
                        штраф += длина - 2
                    длина = 1
                    пред = к
            if длина >= 5:
                штраф += длина - 2
    # правило 2: квадраты 2×2 одного цвета — по 3 (с пропуском, как у пакета)
    for r in range(n - 1):
        верх, низ = m[r], m[r + 1]
        c = 0
        while c < n - 1:
            прав = верх[c + 1]
            if прав != низ[c + 1]:
                c += 2
                continue
            if прав == верх[c] and прав == низ[c]:
                штраф += 3
            c += 1
    # правило 3: узор 1011101 со светлой четвёркой с одной стороны — по 40
    for линии in (m, list(zip(*m))):
        for ряд in линии:
            c = 0
            while c < n - 10:
                w = ряд[c:c + 11]
                if (not w[1] and w[4] and not w[5] and w[6] and not w[9] and
                        ((w[0] and w[2] and w[3] and not w[7] and not w[8] and not w[10]) or
                         (not w[0] and not w[2] and not w[3] and w[7] and w[8] and w[10]))):
                    штраф += 40
                c += 2 if w[10] else 1
    # правило 4: доля тёмных
    тёмных = sum(sum(1 for к in ряд if к) for ряд in m)
    доля = тёмных / float(n * n)
    штраф += int(abs(доля * 100 - 50) / 5) * 10
    return штраф


def _матрица_как_у_qrcode(организм, данные, ecc, версия, маска):
    """Матрица QR без рамки; маска — заданная или выбранная как у python-qrcode."""
    if маска is not None:
        код = _либа(_mb.QRCode, данные, ecc=ecc, version=версия, mask=маска,
                    homeostasis=_Переходник(организм))
        return код.matrix(), код
    лучшая = None
    for м in range(8):
        код = _либа(_mb.QRCode, данные, ecc=ecc, version=версия, mask=м,
                    homeostasis=_Переходник(организм))
        матрица = код.matrix()
        роли = код.roles()
        пробная = [[бит and роль not in (_mb.ROLE_FORMAT, _mb.ROLE_VERSION)
                    for бит, роль in zip(ряд, ряд_ролей)]
                   for ряд, ряд_ролей in zip(матрица, роли)]
        n = len(пробная)
        организм.stress_magnitude(n, БИТ_ДЛИНЫ)
        организм.stress(n)
        ш = _штраф_qrcode(пробная)
        if лучшая is None or ш < лучшая[0]:
            лучшая = (ш, матрица, код)
    return лучшая[1], лучшая[2]


# ═════════════════════════ растр ═════════════════════════

def _растр_матрицы(организм, матрица, бокс, рамка, тёмный, светлый):
    """Матрица модулей → (ширина, высота, bgra-байты): модуль — бокс×бокс пикселей."""
    n = len(матрица)
    сторона = (n + 2 * рамка) * бокс
    _оплатить(организм, сторона * сторона * 4)
    # Буфер сборки и результат join одновременно живы до передачи картинки.
    резерв = сторона * сторона * 8
    организм.charge(резерв)
    try:
        т = bytes((тёмный[0][2], тёмный[0][1], тёмный[0][0], тёмный[1]))
        с = bytes((светлый[0][2], светлый[0][1], светлый[0][0], светлый[1]))
        поле = с * (рамка * бокс)
        пустая = с * сторона
        строки = [пустая] * (рамка * бокс)
        for ряд in матрица:
            линия = поле + b"".join((т if к else с) * бокс for к in ряд) + поле
            строки.extend([линия] * бокс)
        строки.extend([пустая] * (рамка * бокс))
        return сторона, сторона, b"".join(строки)
    finally:
        организм.release(резерв)


def _закодировать(milieu, ш, в, bgra, формат):
    _нужен_растр()
    with _ИмгМост(milieu.organism) as мост:
        кадр = _img.Frame(_img.FrameMeta(ш, в, "bgra8"), bgra)
        if формат in ("jpeg", "jpg"):
            кадр = _img.convert(кадр, "bgr8", homeostasis=мост)
            with _temporary(milieu.organism, len(кадр.data)):
                return bytes(_img.encode_jpeg(кадр, homeostasis=мост))
        if формат == "gif" and hasattr(_img, "encode_gif"):
            return bytes(_img.encode_gif(кадр, homeostasis=мост))
        return bytes(_img.encode_png(кадр, homeostasis=мост))


def _svg_в_растр(milieu, svg, ш, в):
    _нужен_растр()
    # размер — заявленный в самом SVG (у microbarcode он и есть пиксели модулей); если
    # просили другой — корень переписывается под него с viewBox прежнего размера
    м = re.search(r'<svg\b[^>]*?\bwidth="([\d.]+)"[^>]*?\bheight="([\d.]+)"', svg)
    if м and ш and в and (int(float(м.group(1))) != ш or int(float(м.group(2))) != в):
        голова = svg[:м.end()]
        if "viewBox" not in svg[:svg.index(">", м.start()) + 1]:
            голова = голова.replace("<svg", '<svg viewBox="0 0 %s %s"' % (м.group(1),
                                                                         м.group(2)), 1)
        голова = re.sub(r'\bwidth="[\d.]+"', 'width="%d"' % ш, голова, count=1)
        голова = re.sub(r'\bheight="[\d.]+"', 'height="%d"' % в, голова, count=1)
        svg = голова + svg[м.end():]
    with _ИмгМост(milieu.organism) as мост:
        холст = _img.render_svg(svg, homeostasis=мост, fit_max=None)
        with _temporary(milieu.organism, 2 * len(холст.data)):
            return холст.width, холст.height, bytes(холст.data)


def _encode_temporary(milieu, frame, fmt):
    with _temporary(milieu.organism, len(frame[2])):
        return _закодировать(milieu, *frame, fmt)


def _формат_по_имени(имя, формат):
    if формат:
        ф = str(формат).lower()
    else:
        ф = имя.rsplit(".", 1)[-1].lower() if "." in имя else "png"
    if ф == "jpg":
        ф = "jpeg"
    if ф not in ("png", "jpeg", "gif", "svg"):
        _отказ("unknown file extension: save as .png, .jpg, .gif or .svg")
    return ф


# ═════════════════════════ qrcode: константы и фабрики ═════════════════════════

_УРОВНИ = {1: "L", 0: "M", 3: "Q", 2: "H"}


@typhon_type
class ImageFactory:
    """Метка фабрики изображения qrcode (класс у пакета; здесь — значение с именем)."""

    TYPHON_DESCRIPTION = ("An image factory, passed as image_factory=: PilImage (raster), "
                          "PyPNGImage, SvgImage, SvgPathImage, SvgFragmentImage, SvgFillImage, "
                          "StyledPilImage.")

    def __init__(self, milieu, имя=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._имя = имя

    @typhon_visible("Name of the factory, such as 'SvgPathImage'.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._имя


_ФАБРИКИ_SVG = ("SvgImage", "SvgPathImage", "SvgFragmentImage", "SvgFillImage")


@typhon_type
class ModuleDrawer:
    TYPHON_DESCRIPTION = "A module shape for StyledPilImage: module_drawer= or eye_drawer=."

    def __init__(self, milieu, вид=None, параметры=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._вид = вид
        self._п = параметры or {}


@typhon_type
class ColorMask:
    TYPHON_DESCRIPTION = "A color mask for StyledPilImage: color_mask=."

    def __init__(self, milieu, вид=None, параметры=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._вид = вид
        self._п = параметры or {}


_ФОРМЫ = {"SquareModuleDrawer": "square", "RoundedModuleDrawer": "rounded",
          "CircleModuleDrawer": "dot", "GappedSquareModuleDrawer": "gapped",
          "VerticalBarsDrawer": "vbars", "HorizontalBarsDrawer": "hbars"}
_ГЛАЗА = {"square": "square", "connected": "rounded", "dot": "circle", "rounded": "rounded",
          "gapped": "square", "vbars": "square", "hbars": "square"}
_СВОИ_ФОРМЫ = ("gapped", "vbars", "hbars")     # у microbarcode таких нет — рисует фасад


# ═════════════════════════ qrcode: QRCode и картинка ═════════════════════════

@typhon_type
class QRCode:
    """QRCode пакета: данные копятся add_data, make() строит матрицу."""

    TYPHON_QUALNAME = "qrcode.main.QRCode"
    TYPHON_DESCRIPTION = (
        "A QR code builder: qrcode.QRCode(version=None, error_correction="
        "qrcode.constants.ERROR_CORRECT_M, box_size=10, border=4, image_factory=None, "
        "mask_pattern=None): add_data(), make(fit=True), make_image(fill_color='black', "
        "back_color='white'), get_matrix(), version, print_ascii().")

    def __init__(self, milieu, version=None, error_correction=0, box_size=10, border=4,
                 image_factory=None, mask_pattern=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._версия = version
        self._уровень = error_correction
        self._бокс = box_size
        self._рамка = border
        self._фабрика = image_factory
        self._маска = mask_pattern
        self._данные = []
        self._матрица = None

    @typhon_constructor
    def _создать(self, version: object = None, error_correction: int = 0, box_size: int = 10,
                 border: int = 4, image_factory: object = None,
                 mask_pattern: object = None) -> None:
        self.milieu.organism.stress(1)
        self._версия = version
        self._уровень = error_correction
        self._бокс = box_size
        self._рамка = border
        self._фабрика = image_factory
        self._маска = mask_pattern
        self._проверить()

    def _проверить(self):
        if self._версия is not None and (isinstance(self._версия, bool) or
                                         not isinstance(self._версия, int) or
                                         not 1 <= self._версия <= 40):
            _отказ("Invalid version (was %r, expected 1 to 40)" % (self._версия,))
        if self._уровень not in _УРОВНИ:
            _отказ("error_correction must be one of qrcode.constants.ERROR_CORRECT_*")
        for з, что in ((self._бокс, "box_size"), (self._рамка, "border")):
            if isinstance(з, bool) or not isinstance(з, int) or з < 0:
                _не_тот_тип("%s must be a non-negative int" % что)
        if self._бокс < 1:
            _отказ("box_size must be at least 1")
        if self._маска is not None and self._маска not in range(8):
            _отказ("Mask pattern should be in range(8) (got %r)" % (self._маска,))

    def _данные_целиком(self):
        return _либа(_mb.QRSegments, self._данные, homeostasis=_Переходник(self.milieu.organism))

    @typhon_visible("Add data: add_data(data, optimize=20). Text, bytes or a number; several "
                    "calls join their data.")
    def add_data(self, data: object, optimize: int = 20) -> None:
        self.milieu.organism.stress(1)
        if isinstance(data, bool):
            _не_тот_тип("data must be text, bytes or a number")
        if isinstance(data, (int, float)):
            data = str(data)
        if not isinstance(data, (str, bytes, bytearray)):
            _не_тот_тип("data must be text, bytes or a number")
        длина = len(data)
        _оплатить(self.milieu.organism, длина)
        if type(optimize) is not int or optimize < 0:
            _отказ("optimize must be a non-negative whole number (0 keeps one segment per call)")
        self._данные.append((bytes(data) if isinstance(data, bytearray) else data, optimize))
        self._матрица = None

    @typhon_visible("Build the code: make(fit=True). With fit (or no version) the smallest "
                    "version that holds the data is chosen.")
    def make(self, fit: bool = True) -> None:
        self.milieu.organism.stress(1)
        self._проверить()
        данные = self._данные_целиком()
        версия = None if (fit or self._версия is None) else self._версия
        if not fit and self._версия is not None:
            версия = self._версия
        матрица, код = _матрица_как_у_qrcode(self.milieu.organism, данные,
                                             _УРОВНИ[self._уровень], версия, self._маска)
        if self._версия is not None and версия is None and len(матрица) < 17 + 4 * self._версия:
            # fit=True, но версия задана — у пакета она — нижняя граница
            матрица, код = _матрица_как_у_qrcode(self.milieu.organism, данные,
                                                 _УРОВНИ[self._уровень], self._версия,
                                                 self._маска)
        self._матрица = матрица
        self._версия = (len(матрица) - 17) // 4

    def _готово(self):
        if self._матрица is None:
            self.make()
        return self._матрица

    @typhon_visible("QR version 1-40 (the size); after make(), or chosen on first use.")
    @property
    def version(self) -> int:
        self.milieu.organism.stress(1)
        if self._версия is None:
            self._готово()
        return self._версия

    @version.setter
    def version(self, значение):
        self.milieu.organism.stress(1)
        self._версия = значение
        self._матрица = None

    @typhon_visible("Number of modules on a side (without the border).")
    @property
    def modules_count(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._готово())

    @typhon_visible("Modules with the border, as a list of rows of bool (True is dark).")
    def get_matrix(self) -> list:
        self.milieu.organism.stress(1)
        матрица = self._готово()
        n = len(матрица)
        р = self._рамка
        пусто = [False] * (n + 2 * р)
        return ([list(пусто) for _ in range(р)] +
                [[False] * р + [bool(к) for к in ряд] + [False] * р for ряд in матрица] +
                [list(пусто) for _ in range(р)])

    @typhon_visible("Forget the data and the built matrix.")
    def clear(self) -> None:
        self.milieu.organism.stress(1)
        self._данные = []
        self._матрица = None

    @typhon_visible(
        ("The code as text blocks (two rows per line), returned as text — write "
        "print(qr.print_ascii()) to see it, or use out=f with a file opened in 'wb'."))
    def print_ascii(self, out: object = None, tty: bool = False, invert: bool = False) -> str | None:
        self.milieu.organism.stress(1)
        if tty:
            _отказ("tty=True needs a terminal; use tty=False for plain text")
        if out is not None and not is_script_file(out):
            _не_тот_тип("out must be a writable file opened with 'wb'")
        м = self.get_matrix()
        if invert:
            м = [[not к for к in ряд] for ряд in м]
        знаки = {(False, False): "█", (False, True): "▀", (True, False): "▄",
                 (True, True): " "}
        строки = []
        for r in range(0, len(м), 2):
            верх = м[r]
            низ = м[r + 1] if r + 1 < len(м) else [False] * len(верх)
            строки.append("".join(знаки[(a, b)] for a, b in zip(верх, низ)))
        text = "\n".join(строки) + "\n"
        if out is not None:
            script_file_write(out, text.encode("utf-8"))
            return None
        return text

    @typhon_visible(
        "Draw the code: make_image(fill_color='black', back_color='white', "
        "image_factory=None). Returns an image with save('qr.png'). With "
        "image_factory=qrcode.image.styledpil.StyledPilImage it also takes module_drawer=, "
        "eye_drawer=, color_mask=, embeded_image_path='logo.png'.")
    def make_image(self, image_factory: object = None, **kwargs) -> "PilImage":
        self.milieu.organism.stress(1)
        self._готово()
        фабрика = image_factory or self._фабрика
        имя = фабрика._имя if isinstance(фабрика, ImageFactory) else "PilImage"
        if фабрика is not None and not isinstance(фабрика, ImageFactory):
            _не_тот_тип("image_factory must be one of qrcode.image.* factories")
        allowed = {"fill_color", "fill", "back_color", "back"}
        if имя == "StyledPilImage":
            allowed.update(("module_drawer","eye_drawer","color_mask","embeded_image_path","embedded_image_path"))
        if имя == "SvgFragmentImage":
            allowed.difference_update(("back_color", "back"))
        _options(kwargs, allowed)
        for left, right in (("fill","fill_color"), ("back","back_color"), ("embeded_image_path","embedded_image_path")):
            if left in kwargs and right in kwargs:
                _отказ("use either %s or %s" % (left, right))
        return PilImage(self.milieu, self, имя, dict(kwargs))


def _options(options, allowed):
    for key in options:
        if key not in allowed:
            _отказ("unsupported option %s; available: %s" % (key, ", ".join(sorted(allowed))))


def _raster_format(name, fmt):
    fmt = _формат_по_имени(name, fmt)
    if fmt == "svg":
        _отказ("use SVGWriter or an SVG QR factory for vector output")
    return fmt


def _снимок_растра(image, serotonin):
    serotonin.stress(1)
    return image.to_png(), "image/png", "png"


def _снимок_qr(image, serotonin):
    serotonin.stress(1)
    if image._ф in _ФАБРИКИ_SVG:
        return image._байты("svg"), "image/svg+xml", "svg"
    return image._байты("png"), "image/png", "png"


def _снимок_штрихкода(code, serotonin):
    serotonin.stress(1)
    data, fmt = code._байты(code._параметры(None), None)
    if fmt == "svg":
        return data, "image/svg+xml", "svg"
    return data, "image/" + fmt, "jpg" if fmt == "jpeg" else fmt


@typhon_type
class RasterImage:
    TYPHON_DESCRIPTION = ("Local Codes image. Dimensions in pixels. tobytes() returns raw channels; "
                          "to_png() returns a file. decode(image) accepts a QR raster."
        ' Use print(obj) for a preview or publish_result(obj) to send PNG. The object stays usable.')
    TYPHON_RETURNABLE = staticmethod(_снимок_растра)

    def __init__(self, milieu, frame=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._w, self._h, pixels = frame
        self._pixels = None
        _оплатить(milieu.organism, len(pixels))
        with _temporary(milieu.organism, len(pixels) // 4):
            self._channels = 3 if pixels[3::4].count(255) == self._w*self._h else 4
        milieu.organism.charge(len(pixels))
        self._pixels = pixels

    @typhon_visible("Release the pixel buffer after saving or decoding.")
    @typhon_release
    def close(self) -> None:
        if self._pixels is not None:
            self.milieu.organism.release(len(self._pixels))
            self._pixels = None
        self.milieu.organism.stress(1)

    def _live(self):
        self.milieu.organism.stress(1)
        if self._pixels is None:
            _отказ("the image was closed")
        return self._pixels

    @typhon_visible("Pixel width.")
    @property
    def width(self) -> int:
        self._live()
        return self._w

    @typhon_visible("Pixel height.")
    @property
    def height(self) -> int:
        self._live()
        return self._h

    @typhon_visible("Pixel dimensions (width, height).")
    @property
    def size(self) -> tuple:
        return self.width, self.height

    @typhon_visible("RGB or RGBA.")
    @property
    def mode(self) -> str:
        self._live()
        return "RGBA"[:self._channels]

    @typhon_visible("Pixel at (x, y), as a tuple in mode order.")
    def getpixel(self, xy: tuple) -> tuple:
        data = self._live()
        if len(xy) != 2 or any(type(n) is not int for n in xy):
            _не_тот_тип("getpixel expects two integer coordinates")
        x, y = xy
        if not -self._w <= x < self._w or not -self._h <= y < self._h:
            _отказ("pixel is outside the image")
        start = ((y % self._h)*self._w + x % self._w)*4
        return tuple(data[start+k] for k in (2,1,0,3)[:self._channels])

    @typhon_visible("Raw RGB or RGBA bytes, in row order.")
    def tobytes(self) -> bytes:
        data = self._live()
        _оплатить(self.milieu.organism, len(data))
        channels = self._channels
        size = self._w * self._h * channels
        self.milieu.organism.charge(2 * size)
        try:
            out = bytearray(size)
            for i, k in enumerate((2, 1, 0, 3)[:channels]):
                out[i::channels] = data[k::4]
            return bytes(out)
        finally:
            self.milieu.organism.release(2 * size)

    @typhon_visible("Encoded PNG file bytes.")
    def to_png(self) -> bytes:
        return _закодировать(self.milieu, self._w, self._h, self._live(), "png")

    @typhon_visible("Save a raster to a file name or an open binary stream as PNG, JPEG or GIF.")
    def save(self, stream: object, format: str = None) -> None:
        name = script_file_name(stream) if is_script_file(stream) else stream
        fmt = _raster_format(name or "", format)
        _записать(self.milieu, stream, _закодировать(self.milieu, self._w, self._h, self._live(), fmt))


@typhon_type
class PilImage:
    """Картинка QR: рисуется при save() (растр или SVG по фабрике)."""

    TYPHON_QUALNAME = "qrcode.image.pil.PilImage"
    TYPHON_DESCRIPTION = (
        "A drawn QR code: save('qr.png') or save(f) into a file opened with 'wb' (PNG, JPEG, "
        "GIF; an SVG factory saves SVG), size, pixel_size, box_size, border, width. To "
        "work on it with Pillow, save it and open the file with Image.open()."
        ' Use print(obj) for a preview or publish_result(obj) to send SVG for an SVG factory and PNG'
        ' otherwise. The object stays usable.')
    TYPHON_RETURNABLE = staticmethod(_снимок_qr)

    def __init__(self, milieu, код=None, фабрика=None, параметры=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._код = код
        self._ф = фабрика
        self._п = параметры or {}
        self._матрица = [list(р) for р in код._матрица] if код is not None else []
        self._бокс = код._бокс if код is not None else 10
        self._рамка = код._рамка if код is not None else 4
        self._данные = код._данные_целиком() if код is not None else ""
        self._уровень = _УРОВНИ[код._уровень] if код is not None else "M"
        if код is not None:
            self._цвета()            # неизвестный цвет — отказ сразу, как у пакета

    def _пиксели(self):
        return (len(self._матрица) + 2 * self._рамка) * self._бокс

    def _цвета(self):
        тёмный = _цвет(self._п.get("fill_color", self._п.get("fill", "black")), "fill_color")
        светлый = _цвет(self._п.get("back_color", self._п.get("back", "white")),
                        "back_color")
        return тёмный, светлый

    def _стильный_svg(self, для_svg):
        """SVG microbarcode со стилями StyledPilImage (формы, градиент, окно под логотип)."""
        п = self._п
        тёмный, светлый = self._цвета()
        ш = {"module_px": self._бокс, "quiet_zone": self._рамка, "dark": тёмный[0],
             "light": светлый[0]}
        ящик = п.get("module_drawer")
        if ящик is not None:
            if not isinstance(ящик, ModuleDrawer):
                _не_тот_тип("module_drawer must come from qrcode.image.styles.moduledrawers")
            if ящик._вид in _СВОИ_ФОРМЫ:
                return self._свой_svg(ящик)
            ш["shape"] = ящик._вид
            ш["eye_shape"] = "square"       # у пакета глаза — квадратом, пока нет eye_drawer
        глаз = п.get("eye_drawer")
        if глаз is not None:
            if not isinstance(глаз, ModuleDrawer):
                _не_тот_тип("eye_drawer must come from qrcode.image.styles.moduledrawers")
            ш["eye_shape"] = _ГЛАЗА.get(глаз._вид, "square")
        маска = п.get("color_mask")
        if маска is not None:
            if not isinstance(маска, ColorMask):
                _не_тот_тип("color_mask must come from qrcode.image.styles.colormasks")
            ш["light"], а, б = self._маска_цвета(маска)
            if б is None:
                ш["dark"] = а
            else:
                # Градиент microbarcode натянут на сам символ, а у пакета — на всю картинку с
                # рамкой: крайние цвета пересчитаны так, чтобы переход лёг как у пакета.
                n = len(self._матрица)
                if маска._вид == "radial":
                    край = n / (2 ** 0.5 * (n + 2 * self._рамка))
                    ш["gradient"] = ("radial", 0, [(0.0, а), (1.0, _смесь(а, б, край))])
                else:
                    t0 = self._рамка / float(n + 2 * self._рамка)
                    угол = 0 if маска._вид == "horizontal" else 90
                    ш["gradient"] = ("linear", угол, [(0.0, _смесь(а, б, t0)),
                                                      (1.0, _смесь(а, б, 1 - t0))])
                ш["dark"] = а
        href = self._логотип()
        уровень = self._уровень
        if href is not None:
            ш["logo_href"] = href
            if уровень in ("L", "M"):
                уровень = "H"         # как и пакет советует: логотип — с уровнем H
            n = len(self._матрица)
            сторона, _ = _окно_логотипа_qrcode(n, self._рамка, self._бокс)
            версия = (n - 17) // 4 if уровень == self._уровень else None
            # Как у пакета: та же версия и окно его размера. Если код с таким окном не
            # прочтётся, либа откажет — тогда окно меньше, а в конце версию выбирает либа.
            for доля, в in ((сторона / float(self._бокс * n), версия), (0.25, версия),
                            (сторона / float(self._бокс * n), None)):
                ш["logo"] = min(доля, 0.9)
                try:
                    return _mb.QRCode(self._данные, ecc=уровень, version=в,
                                      homeostasis=_Переходник(self.milieu.organism),
                                      **ш).to_svg()
                except _ВЫГОРАНИЕ:
                    raise
                except _ОШИБКИ_ЛИБ:                             # noqa: PERF203
                    pass
        код = _либа(_mb.QRCode, self._данные, ecc=уровень, homeostasis=_Переходник(
            self.milieu.organism), **ш)
        return код.to_svg()

    def _логотип(self):
        """data: URI логотипа из embeded_image_path или None."""
        п = self._п
        логотип = п.get("embeded_image_path", п.get("embedded_image_path"))
        if логотип is None:
            return None
        данные = _прочитать(self.milieu, логотип)
        вид = "png" if данные[:8] == b"\x89PNG\r\n\x1a\n" else (
            "jpeg" if данные[:2] == b"\xff\xd8" else None)
        if вид is None:
            _отказ("embeded_image_path must be a PNG or JPEG picture")
        import base64
        return "data:image/%s;base64,%s" % (вид, base64.b64encode(данные).decode("ascii"))

    def _маска_цвета(self, маска):
        """(фон, цвет а, цвет б или None для сплошной) — hex."""
        мп = маска._п
        фон = _цвет(мп.get("back", (255, 255, 255)), "back_color")[0]
        а = _цвет(мп.get("a", (0, 0, 0)), "color")[0]
        if маска._вид == "solid":
            return фон, а, None
        return фон, а, _цвет(мп.get("b", (0, 0, 255)), "color")[0]

    def _свой_svg(self, ящик):
        """Формы, которых нет у microbarcode (квадраты с зазором, полосы): рисует фасад по
        матрице так же, как StyledPilImage — глаза квадратами, маска на всю картинку, логотип
        поверх модулей."""
        п = self._п
        тёмный, светлый = self._цвета()
        фон, заливка, градиент = светлый[0], тёмный[0], ""
        маска = п.get("color_mask")
        if маска is not None:
            if not isinstance(маска, ColorMask):
                _не_тот_тип("color_mask must come from qrcode.image.styles.colormasks")
            фон, а, б = self._маска_цвета(маска)
            заливка = а
            if б is not None:
                заливка = "url(#qrmask)"
                if маска._вид == "radial":
                    градиент = ('<radialGradient id="qrmask" gradientUnits="userSpaceOnUse" '
                                'cx="{c}" cy="{c}" r="{r}">')
                elif маска._вид == "horizontal":
                    градиент = ('<linearGradient id="qrmask" gradientUnits="userSpaceOnUse" '
                                'x1="0" y1="0" x2="{w}" y2="0">')
                else:
                    градиент = ('<linearGradient id="qrmask" gradientUnits="userSpaceOnUse" '
                                'x1="0" y1="0" x2="0" y2="{w}">')
                закрыть = "</radialGradient>" if маска._вид == "radial" else "</linearGradient>"
                градиент += ('<stop offset="0" stop-color="%s"/><stop offset="1" '
                             'stop-color="%s"/>' % (а, б)) + закрыть
        href = self._логотип()
        матрица = self._матрица
        if href is not None and self._уровень in ("L", "M"):
            матрица, _ = _матрица_как_у_qrcode(self.milieu.organism, self._данные, "H", None,
                                               None)
        n = len(матрица)
        р, б = self._рамка, self._бокс
        ш = (n + 2 * р) * б
        модулей = sum(len(ряд) for ряд in матрица)
        _оплатить(self.milieu.organism, модулей)

        def глаз(x, y):
            return (x < 7 and y < 7) or (x >= n - 7 and y < 7) or (x < 7 and y >= n - 7)

        def тёмн(x, y):
            return 0 <= x < n and 0 <= y < n and матрица[y][x] and not глаз(x, y)

        def число(v):
            return ("%.2f" % v).rstrip("0").rstrip(".")

        вид = ящик._вид
        кп = ящик._п
        доля = кп.get("size_ratio" if вид == "gapped" else
                      "horizontal_shrink" if вид == "vbars" else "vertical_shrink", 0.8)
        if isinstance(доля, bool) or not isinstance(доля, (int, float)) or not 0 < доля <= 1:
            _не_тот_тип("the drawer's shrink ratio must be a number in (0, 1]")
        глаза, фигуры = [], []
        for y in range(n):
            for x in range(n):
                if матрица[y][x] and глаз(x, y):
                    глаза.append("M%d,%dh%dv%dh-%dz" % ((x + р) * б, (y + р) * б, б, б, б))
        толщина = б * доля
        сдвиг = (б - толщина) / 2.0
        if вид == "gapped":
            for y in range(n):
                for x in range(n):
                    if тёмн(x, y):
                        фигуры.append('<rect x="%s" y="%s" width="%s" height="%s"/>' % (
                            число((x + р) * б + сдвиг), число((y + р) * б + сдвиг),
                            число(толщина), число(толщина)))
        else:
            вертикально = вид == "vbars"
            for a in range(n):                      # столбец (vbars) или строка (hbars)
                b0 = 0
                while b0 < n:
                    if not (тёмн(a, b0) if вертикально else тёмн(b0, a)):
                        b0 += 1
                        continue
                    b1 = b0
                    while b1 < n and (тёмн(a, b1) if вертикально else тёмн(b1, a)):
                        b1 += 1
                    поперёк = (a + р) * б + сдвиг
                    вдоль = (b0 + р) * б
                    длина = (b1 - b0) * б
                    x, y, w, h = ((поперёк, вдоль, толщина, длина) if вертикально else
                                  (вдоль, поперёк, длина, толщина))
                    фигуры.append('<rect x="%s" y="%s" width="%s" height="%s" rx="%s"/>' % (
                        число(x), число(y), число(w), число(h), число(толщина / 2.0)))
                    b0 = b1
        лого = ""
        if href is not None:
            сторона, отступ = _окно_логотипа_qrcode(n, р, б)
            лого = ('<image x="%d" y="%d" width="%d" height="%d" preserveAspectRatio="none" '
                    'href="%s"/>' % (отступ, отступ, сторона, сторона, href))
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" '
                'width="%d" height="%d" viewBox="0 0 %d %d">%s<rect width="%d" height="%d" '
                'fill="%s"/><g fill="%s"><path d="%s"/>%s</g>%s</svg>\n' % (
                    ш, ш, ш, ш,
                    "<defs>%s</defs>" % градиент.format(c=ш / 2.0, r=ш / 2.0 * 2 ** 0.5, w=ш)
                    if градиент else "", ш, ш, фон, заливка, "".join(глаза), "".join(фигуры),
                    лого))

    def _простой_svg(self):
        тёмный, светлый = self._цвета()
        n = len(self._матрица)
        р, б = self._рамка, self._бокс
        сторона = (n + 2 * р) * б
        куски = []
        for y, ряд in enumerate(self._матрица):
            for x, к in enumerate(ряд):
                if к:
                    куски.append("M%d,%dh%dv%dh-%dz" % ((x + р) * б, (y + р) * б, б, б, б))
        фон = ("" if self._ф == "SvgPathImage" and светлый[1] == 0 else
               '<rect width="100%%" height="100%%" fill="%s"/>' % светлый[0])
        if self._ф == "SvgFragmentImage":
            фон = ""
        return ('<?xml version=\'1.0\' encoding=\'UTF-8\'?>\n<svg xmlns="http://www.w3.org/2000/'
                'svg" width="%dmm" height="%dmm" viewBox="0 0 %d %d" version="1.1">%s<path '
                'd="%s" fill="%s"/></svg>\n' % (сторона * 0.1, сторона * 0.1, сторона,
                                               сторона, фон, "".join(куски), тёмный[0]))

    def _байты(self, формат):
        if self._ф in _ФАБРИКИ_SVG or формат == "svg":
            if self._ф == "StyledPilImage":
                return self._стильный_svg(True).encode("utf-8")
            return self._простой_svg().encode("utf-8")
        return _encode_temporary(self.milieu, self._frame(), формат)

    def _frame(self):
        if self._ф in _ФАБРИКИ_SVG:
            _отказ("SVG has no pixels. Create a raster with qrcode.make(data) instead.")
        side = self._пиксели()
        if self._ф == "StyledPilImage":
            return _svg_в_растр(self.milieu, self._стильный_svg(False), side, side)
        dark, light = self._цвета()
        return _растр_матрицы(self.milieu.organism, self._матрица, self._бокс, self._рамка,
                              (_rgb(dark[0]), dark[1]), (_rgb(light[0]), light[1]))

    @typhon_visible("Save to a file: save('qr.png') or save(f) with a file opened with 'wb'; "
                    "the format follows the extension or format='PNG'. An SVG factory writes "
                    "SVG.")
    def save(self, stream: object, format: str = None, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _options(kwargs, ("kind",))
        if format is not None and "kind" in kwargs:
            _отказ("specify either kind or format")
        if self._ф in _ФАБРИКИ_SVG:
            if str(format or kwargs.get("kind", "svg")).lower() != "svg":
                _отказ("an SVG factory writes SVG only")
            ф = "svg"
        else:
            имя = script_file_name(stream) if is_script_file(stream) else stream
            ф = _формат_по_имени(имя if isinstance(имя, str) else "", format or
                                 kwargs.get("kind"))
        _записать(self.milieu, stream, self._байты(ф))

    @typhon_visible("SVG text of the image (for SVG factories), as to_string() returns "
                    "bytes in the package.")
    def to_string(self, **kwargs) -> bytes:
        self.milieu.organism.stress(1)
        if kwargs:
            _отказ("to_string does not support: " + ", ".join(sorted(kwargs)))
        return self._байты("svg")

    @typhon_visible("Size in pixels as (width, height).")
    @property
    def size(self) -> tuple:
        self.milieu.organism.stress(1)
        с = self._пиксели()
        return (с, с)

    @typhon_visible("Side in pixels.")
    @property
    def pixel_size(self) -> int:
        self.milieu.organism.stress(1)
        return self._пиксели()

    @typhon_visible("Pixels per module.")
    @property
    def box_size(self) -> int:
        self.milieu.organism.stress(1)
        return self._бокс

    @typhon_visible("Border in modules.")
    @property
    def border(self) -> int:
        self.milieu.organism.stress(1)
        return self._рамка

    @typhon_visible("Modules on a side (without the border).")
    @property
    def width(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._матрица)

    @typhon_visible("Raster image in pixels. QR width is in modules; get_image().width is in pixels.")
    def get_image(self) -> "RasterImage":
        self.milieu.organism.stress(1)
        return RasterImage(self.milieu, self._frame())

    @typhon_visible("Encoded PNG bytes from a raster factory. For SVG use to_string().")
    def to_png(self) -> bytes:
        self.milieu.organism.stress(1)
        return _encode_temporary(self.milieu, self._frame(), "png")

    @typhon_visible("Restricted here: there is no screen; save the image instead.")
    def show(self) -> None:
        self.milieu.organism.stress(1)
        _отказ("show() is not available: there is no screen here; save the image instead")


def _себя(имя, описание):
    """Подмодуль, который ведёт на сам модуль: `qrcode.image.svg` — это `qrcode`."""
    def получить(self):
        self.milieu.organism.stress(1)
        return self
    получить.__name__ = имя
    получить.__annotations__ = {"return": "QrcodeModule"}
    return typhon_visible("submodules::" + описание)(property(получить))


def _фабрика(имя, описание):
    def получить(self):
        self.milieu.organism.stress(1)
        return ImageFactory(self.milieu, имя)
    получить.__name__ = имя
    получить.__annotations__ = {"return": "ImageFactory"}
    return typhon_visible(описание)(property(получить))


def _уровень(имя, значение, описание):
    def получить(self):
        self.milieu.organism.stress(1)
        return значение
    получить.__name__ = имя
    получить.__annotations__ = {"return": "int"}
    return typhon_visible(описание)(property(получить))


def _ящик(имя):
    def сделать(self, **kwargs):
        self.milieu.organism.stress(1)
        return ModuleDrawer(self.milieu, _ФОРМЫ[имя], kwargs)
    сделать.__name__ = имя
    сделать.__annotations__ = {"kwargs": "object", "return": "ModuleDrawer"}
    return typhon_visible("styles::Module shape %s(); pass as module_drawer= or eye_drawer=."
                          % имя)(сделать)


@typhon_type
class QrcodeModule:
    """Точка входа `qrcode`. Подмодули (`qrcode.constants`, `qrcode.image.svg`,
    `qrcode.image.styledpil`, `qrcode.image.styles.moduledrawers`…) ведут на него же."""

    TYPHON_MODULE = "qrcode"
    TYPHON_EXPORTS = {"QRCode": QRCode}
    TYPHON_DESCRIPTION = (
        "QR codes: qrcode.make(data) returns an image to save; qrcode.QRCode(...) for "
        "settings. Constants as in qrcode.constants (ERROR_CORRECT_L…), image factories as "
        "in qrcode.image.svg, qrcode.image.pil, qrcode.image.styledpil, module shapes as in "
        "qrcode.image.styles.moduledrawers and color masks as in "
        "qrcode.image.styles.colormasks — `from qrcode.image.styledpil import "
        "StyledPilImage` works.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Make a QR image at once: make(data, **QRCode settings) — "
                    "img.save('qr.png').")
    def make(self, data: object = None, **kwargs) -> "PilImage":
        self.milieu.organism.stress(1)
        настройки = {к: kwargs.pop(к) for к in list(kwargs)
                     if к in ("version", "error_correction", "box_size", "border",
                              "image_factory", "mask_pattern")}
        код = QRCode(self.milieu)
        код._создать(**настройки)
        if data is not None:
            код.add_data(data)
        return код.make_image(**kwargs)

    constants = _себя("constants", "qrcode.constants: ERROR_CORRECT_L, M, Q, H.")
    image = _себя("image", "qrcode.image: its submodules svg, pil, pure, styledpil, styles.")
    svg = _себя("svg", "qrcode.image.svg: SvgImage, SvgPathImage, SvgFragmentImage, "
                       "SvgFillImage.")
    pil = _себя("pil", "qrcode.image.pil: PilImage; also qrcode.image.styles.moduledrawers.pil.")
    pure = _себя("pure", "qrcode.image.pure: PyPNGImage.")
    styledpil = _себя("styledpil", "qrcode.image.styledpil: StyledPilImage.")
    styles = _себя("styles", "qrcode.image.styles: its submodules moduledrawers, colormasks.")
    moduledrawers = _себя("moduledrawers", "qrcode.image.styles.moduledrawers: "
                                           "RoundedModuleDrawer and the other shapes.")
    colormasks = _себя("colormasks", "qrcode.image.styles.colormasks: SolidFillColorMask and "
                                     "the gradients.")

    ERROR_CORRECT_L = _уровень("ERROR_CORRECT_L", 1,
                               "Error correction L: about 7% of the code can be restored.")
    ERROR_CORRECT_M = _уровень("ERROR_CORRECT_M", 0,
                               "Error correction M: about 15% can be restored; the default.")
    ERROR_CORRECT_Q = _уровень("ERROR_CORRECT_Q", 3,
                               "Error correction Q: about 25% can be restored.")
    ERROR_CORRECT_H = _уровень("ERROR_CORRECT_H", 2,
                               "Error correction H: about 30% can be restored; use with a "
                               "logo.")

    PilImage = _фабрика("PilImage", "The raster factory (the default): image_factory=PilImage.")
    PyPNGImage = _фабрика("PyPNGImage", "The PNG factory.")
    StyledPilImage = _фабрика(
        "StyledPilImage", "The styled raster factory: make_image(image_factory=StyledPilImage, "
        "module_drawer=..., eye_drawer=..., color_mask=..., embeded_image_path='logo.png').")
    SvgImage = _фабрика("SvgImage", "SVG factory: make_image(image_factory=SvgImage) gives an "
                                    "SVG image; save it as .svg.")
    SvgPathImage = _фабрика("SvgPathImage", "SVG factory drawing the code as one path.")
    SvgFragmentImage = _фабрика("SvgFragmentImage", "SVG factory for a fragment to embed.")
    SvgFillImage = _фабрика("SvgFillImage", "SVG factory with a background fill.")

    SquareModuleDrawer = _ящик("SquareModuleDrawer")
    RoundedModuleDrawer = _ящик("RoundedModuleDrawer")
    CircleModuleDrawer = _ящик("CircleModuleDrawer")
    GappedSquareModuleDrawer = _ящик("GappedSquareModuleDrawer")
    VerticalBarsDrawer = _ящик("VerticalBarsDrawer")
    HorizontalBarsDrawer = _ящик("HorizontalBarsDrawer")

    def _маска(self, вид, **п):
        self.milieu.organism.stress(1)
        return ColorMask(self.milieu, вид, п)

    @typhon_visible("styles::One front color on one back color: SolidFillColorMask("
                    "back_color, front_color); colors are (r, g, b).")
    def SolidFillColorMask(self, back_color: tuple = (255, 255, 255),
                           front_color: tuple = (0, 0, 0)) -> "ColorMask":
        return self._маска("solid", back=back_color, a=front_color)

    @typhon_visible("styles::Front color from center_color in the middle to edge_color at "
                    "the edges.")
    def RadialGradiantColorMask(self, back_color: tuple = (255, 255, 255),
                                center_color: tuple = (0, 0, 0),
                                edge_color: tuple = (0, 0, 255)) -> "ColorMask":
        return self._маска("radial", back=back_color, a=center_color, b=edge_color)

    @typhon_visible("styles::Like the radial mask, square in shape.")
    def SquareGradiantColorMask(self, back_color: tuple = (255, 255, 255),
                                center_color: tuple = (0, 0, 0),
                                edge_color: tuple = (0, 0, 255)) -> "ColorMask":
        return self._маска("radial", back=back_color, a=center_color, b=edge_color)

    @typhon_visible("styles::Front color from left_color to right_color.")
    def HorizontalGradiantColorMask(self, back_color: tuple = (255, 255, 255),
                                    left_color: tuple = (0, 0, 0),
                                    right_color: tuple = (0, 0, 255)) -> "ColorMask":
        return self._маска("horizontal", back=back_color, a=left_color, b=right_color)

    @typhon_visible("styles::Front color from top_color to bottom_color.")
    def VerticalGradiantColorMask(self, back_color: tuple = (255, 255, 255),
                                  top_color: tuple = (0, 0, 0),
                                  bottom_color: tuple = (0, 0, 255)) -> "ColorMask":
        return self._маска("vertical", back=back_color, a=top_color, b=bottom_color)


# ═════════════════════════ python-barcode ═════════════════════════

# Имя у python-barcode → (символика microbarcode, длина тела без контрольной цифры).
_ШТРИХКОДЫ = {"ean13": ("ean13", 12), "ean": ("ean13", 12), "ean8": ("ean8", 7),
              "upca": ("upca", 11), "upc": ("upca", 11), "code128": ("code128", None),
              "isbn13": ("ean13", 12), "isbn": ("ean13", 12), "jan": ("ean13", 12),
              "gtin": ("ean13", 12)}
_НЕТ_ШТРИХКОДА = ("code39", "ean14", "isbn10", "issn", "pzn", "itf", "gs1_128", "codabar",
                  "nw-7", "ean13-guard", "ean8-guard")
_КЛАССЫ = {"ean13": "EAN13", "ean8": "EAN8", "upca": "UPCA", "code128": "Code128",
           "isbn13": "ISBN13", "jan": "JAN", "gtin": "EAN13", "ean": "EAN13", "upc": "UPCA",
           "isbn": "ISBN13"}
# Умолчания писателей python-barcode (мм, точки).
_ПИСАТЕЛЬ = {"module_width": 0.2, "module_height": 15.0, "quiet_zone": 6.5,
             "font_size": 10, "text_distance": 5.0, "background": "white",
             "foreground": "black", "write_text": True, "dpi": 300, "center_text": True}


def _writer_number(key, value):
    positive = key in ("module_width", "module_height", "dpi")
    if type(value) not in (int, float):
        _не_тот_тип(key + " must be a number")
    if ((type(value) is int and value.bit_length() > 1023) or not math.isfinite(value)
            or value < 0 or (positive and value == 0)):
        _отказ(key + (" must be positive and finite" if positive else " must be non-negative and finite"))
    return value


@typhon_type
class BarcodeWriter:
    TYPHON_DESCRIPTION = ("A barcode writer: barcode.writer.SVGWriter() (the default) or "
                          "ImageWriter() (PNG; format='JPEG' for JPEG).")

    def __init__(self, milieu, вид="svg", формат="PNG"):
        self.milieu = milieu
        self._typhon_handle = None
        self._вид = вид
        self._формат = формат

    @typhon_visible("Output format of an ImageWriter: 'PNG' or 'JPEG' or 'GIF'.")
    @property
    def format(self) -> str:
        self.milieu.organism.stress(1)
        return self._формат


@typhon_type
class Barcode:
    """Штрихкод python-barcode: номер с контрольной цифрой и писатель."""

    TYPHON_QUALNAME = "barcode.base.Barcode"
    TYPHON_DESCRIPTION = (
        "A barcode: save('name', options=None) writes 'name.svg' (or .png with ImageWriter) "
        "and returns the file name; write(f) writes into a file opened with 'wb'; "
        "get_fullcode() gives the number with its check digit; render() returns SVG "
        "bytes or an ImageWriter raster."
        ' Use print(obj) for a preview or publish_result(obj) to send SVG or the selected ImageWriter'
        ' format with default options. The object stays usable.')
    TYPHON_RETURNABLE = staticmethod(_снимок_штрихкода)

    def __init__(self, milieu, имя=None, символика=None, код=None, писатель=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._имя = имя
        self._символика = символика
        self._код = код
        self._писатель = писатель

    @typhon_visible("The number with its check digit (or the text for Code 128).")
    def get_fullcode(self) -> str:
        self.milieu.organism.stress(1)
        return self._код

    @typhon_visible("Name of the symbology such as 'EAN-13'.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return {"ean13": "EAN-13", "ean8": "EAN-8", "upca": "UPC-A",
                "code128": "Code 128"}[self._символика]

    def _svg(self, о, text):
        мм_в_пк = о["dpi"] / 25.4 if self._писатель._вид == "image" else 96 / 25.4
        if text is not None and not isinstance(text, str):
            _не_тот_тип("text must be a string")

        def pixels(key, scale=1):
            value = о[key] * мм_в_пк * scale
            if not math.isfinite(value):
                _отказ(key + " is too large at this resolution")
            return round(value)

        модуль = max(1, pixels("module_width"))
        высота = max(1, pixels("module_height"))
        поле = pixels("quiet_zone", 1 / модуль)
        шрифт = max(1, pixels("font_size", 25.4 / 72))
        код = _либа(_mb.get, self._символика, self._код, module_px=модуль,
                    quiet_zone=поле, height=высота, dark=о["foreground"], light=о["background"],
                    show_text=bool(о["write_text"] and о["font_size"]), font_px=шрифт,
                    homeostasis=_Переходник(self.milieu.organism))
        return _либа(код.to_svg, text=text, text_gap=pixels("text_distance"))

    def _параметры(self, options):
        о = dict(_ПИСАТЕЛЬ)
        if options is not None:
            if not isinstance(options, dict):
                _не_тот_тип("options must be a dict such as {'module_height': 10}")
            for к, з in options.items():
                if к not in _ПИСАТЕЛЬ and к not in ("format", "text"):
                    _отказ("unsupported writer option: %s" % к)
                if к == "dpi" and self._писатель._вид == "svg":
                    _отказ("dpi applies only to ImageWriter")
                if к in ("write_text", "center_text"):
                    if type(з) is not bool:
                        _не_тот_тип(к + " must be a boolean")
                    if к == "center_text" and not з:
                        _отказ("barcode labels use centered text; center_text=False is unsupported")
                elif к == "format":
                    if not isinstance(з, str) or not з:
                        _не_тот_тип("format must be a non-empty string")
                    if self._писатель._вид == "svg" and з.lower() != "svg":
                        _отказ("SVGWriter writes SVG; use ImageWriter for a raster format")
                elif к == "text":
                    if not isinstance(з, str):
                        _не_тот_тип("text must be a string")
                elif к not in ("foreground", "background"):
                    _writer_number(к, з)
                о[к] = з
        for key in ("foreground", "background"):
            if isinstance(о[key], str):
                _оплатить(self.milieu.organism, len(о[key]))
            о[key], alpha = _цвет(о[key], key)
            if alpha != 255:
                _отказ(key + " must be an opaque RGB color")
        return о

    @typhon_visible("SVGWriter returns SVG bytes. ImageWriter returns a raster with size, save() and to_png().")
    def render(self, writer_options: dict = None, text: str = None) -> bytes | RasterImage:
        self.milieu.organism.stress(1)
        data, fmt = self._render(self._параметры(writer_options), text)
        return data if fmt == "svg" else RasterImage(self.milieu, data)

    def _render(self, options, text):
        vector = self._писатель._вид == "svg"
        fmt = "svg" if vector else _raster_format("", options.get("format", self._писатель._формат))
        svg = self._svg(options, options.get("text") if text is None else text)
        if vector:
            return svg.encode("utf-8"), fmt
        return _svg_в_растр(self.milieu, svg, None, None), fmt

    def _байты(self, options, text):
        data, fmt = self._render(options, text)
        return (data if fmt == "svg" else _encode_temporary(self.milieu, data, fmt)), fmt

    @typhon_visible("Write the barcode: save('ean', options=None) writes 'ean.svg' (or "
                    "'ean.png' with ImageWriter) and returns the full file name. options: "
                    "module_width, module_height, quiet_zone (mm), font_size, text_distance, "
                    "background, foreground, write_text, dpi.")
    def save(self, filename: str, options: dict = None, text: str = None) -> str:
        self.milieu.organism.stress(1)
        if not isinstance(filename, str):
            _не_тот_тип("filename must be a file name without extension")
        данные, вид = self._байты(self._параметры(options), text)
        имя = "%s.%s" % (filename, {"jpeg": "jpg"}.get(вид, вид))
        _записать(self.milieu, имя, данные)
        return имя

    @typhon_visible("Write into a file opened with 'wb': with open('ean.png', 'wb') as f: "
                    "code.write(f).")
    def write(self, fp: object, options: dict = None, text: str = None) -> None:
        self.milieu.organism.stress(1)
        if not is_script_file(fp):
            _не_тот_тип("write() takes a file opened with 'wb'; save('name') takes a name")
        данные, _вид = self._байты(self._параметры(options), text)
        _записать(self.milieu, fp, данные)


def _штрихкод(milieu, имя, код, writer):
    if not isinstance(имя, str):
        _не_тот_тип("barcode name must be a string such as 'ean13'")
    _оплатить(milieu.organism, len(имя))
    ключ = имя.lower().replace("_", "").replace("-", "") if имя.lower() not in \
        ("ean13-guard", "ean8-guard") else имя.lower()
    if ключ in ("ean13guard", "ean8guard"):
        ключ = ключ[:-5]
    if ключ not in _ШТРИХКОДЫ:
        _отказ("No barcode named %s: available are ean13, ean8, upca, code128, isbn13, jan"
               % имя if имя.lower() not in _НЕТ_ШТРИХКОДА else
               "%s is restricted here: available are ean13, ean8, upca, code128, isbn13, jan"
               % имя)
    символика, длина = _ШТРИХКОДЫ[ключ]
    if writer is not None and not isinstance(writer, BarcodeWriter):
        _не_тот_тип("writer must be barcode.writer.SVGWriter() or ImageWriter()")
    if not isinstance(код, str):
        if isinstance(код, int) and not isinstance(код, bool):
            код = str(код)
        else:
            _не_тот_тип("code must be a string of digits")
    _оплатить(milieu.organism, len(код))
    if длина is not None:
        if not код.isascii() or not код.isdigit():
            _отказ("%s code can only contain numbers" % имя.upper())
        if ключ in ("isbn13", "isbn") and not код.startswith(("978", "979")):
            _отказ("ISBN must start with 978 or 979")
        if len(код) not in (длина, длина + 1):
            _отказ("%s must have %d digits, received %d" % (_КЛАССЫ[ключ], длина, len(код)))
        # python-barcode recomputes even an explicitly supplied check digit.
        # UPCA exposes twelve digits, microbarcode stores the leading EAN zero internally.
        код = _либа(_mb.get, символика, код[:длина],
                    homeostasis=_Переходник(milieu.organism)).data[-(длина + 1):]
    return Barcode(milieu, _КЛАССЫ[ключ], символика, код, writer or BarcodeWriter(milieu))


@typhon_type
class BarcodeModule:
    """Точка входа `barcode`; `barcode.writer` ведёт на него же."""

    TYPHON_MODULE = "barcode"
    TYPHON_DESCRIPTION = (
        "Barcodes: barcode.get('ean13', '590123412345', writer=ImageWriter()).save('ean') -> "
        "'ean.png'; EAN13, EAN8, UPCA, Code128, ISBN13, JAN; PROVIDED_BARCODES lists the "
        "names. Writers as in barcode.writer: `from barcode.writer import ImageWriter` "
        "works.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("A barcode by name: get(name, code, writer=None, options=None).")
    def get(self, name: str, code: str = None, writer: object = None,
            options: dict = None) -> "Barcode":
        self.milieu.organism.stress(1)
        if options is not None and not isinstance(options, dict):
            _не_тот_тип("options must be a dict")
        if options and (set(options) - {"no_checksum"} or options.get("no_checksum")):
            _отказ("unsupported barcode constructor options; pass writer settings to render, write or save")
        if code is None:
            _не_тот_тип("get() needs the code; get_barcode_class(name) gives the class")
        return _штрихкод(self.milieu, name, code, writer)

    @typhon_visible("Names of supported barcodes, as a list.")
    @property
    def PROVIDED_BARCODES(self) -> list:
        self.milieu.organism.stress(1)
        return ["code128", "ean", "ean13", "ean8", "gtin", "isbn", "isbn13", "jan", "upc",
                "upca"]

    @typhon_visible("submodules::barcode.writer: ImageWriter, SVGWriter.")
    @property
    def writer(self) -> "BarcodeModule":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible("Write SVG files (the default writer): SVGWriter().")
    def SVGWriter(self) -> "BarcodeWriter":
        self.milieu.organism.stress(1)
        return BarcodeWriter(self.milieu, "svg")

    @typhon_visible("Write pictures: ImageWriter(format='PNG') — also 'JPEG' and 'GIF'.")
    def ImageWriter(self, format: str = "PNG", mode: str = "RGB") -> "BarcodeWriter":
        self.milieu.organism.stress(1)
        if mode != "RGB":
            _отказ("ImageWriter supports RGB mode")
        ф = str(format).upper()
        if ф not in ("PNG", "JPEG", "JPG", "GIF"):
            _отказ("ImageWriter format must be 'PNG' or 'JPEG' or 'GIF'")
        return BarcodeWriter(self.milieu, "image", "JPEG" if ф == "JPG" else ф)

    def _класс(имя_пакета, ключ):                               # noqa: N805
        def сделать(self, code: str, writer: object = None,
                    no_checksum: bool = False) -> "Barcode":
            self.milieu.organism.stress(1)
            if no_checksum:
                _отказ("no_checksum=True is unsupported; this writer computes the checksum")
            return _штрихкод(self.milieu, ключ, code, writer)
        сделать.__name__ = имя_пакета
        return typhon_visible("%s(code, writer=None): the %s barcode."
                              % (имя_пакета, имя_пакета))(сделать)

    EAN13 = _класс("EAN13", "ean13")
    EAN8 = _класс("EAN8", "ean8")
    UPCA = _класс("UPCA", "upca")
    Code128 = _класс("Code128", "code128")
    ISBN13 = _класс("ISBN13", "isbn13")
    JAN = _класс("JAN", "jan")
    del _класс


# ═════════════════════════ pyzbar ═════════════════════════

@contextmanager
def _bgr(host, data, width, height, stride, offsets):
    """Keep the converted bytes charged until the decoder has consumed them."""
    _оплатить(host, len(data))
    count = width * height
    with _temporary(host, 3 * count):
        with _temporary(host, 4 * count):  # channel scratch + mutable output
            buffer = bytearray(3 * count)
            for channel, offset in enumerate(offsets):
                buffer[channel::3] = data[offset::stride]
            pixels = bytes(buffer)
            del buffer
        yield pixels, width, height


@contextmanager
def _пиксели(milieu, image):
    """A local raster owns its buffer, a freshly rendered PIL frame does not."""
    host = milieu.organism
    if isinstance(image, PilImage):
        w, h, data = image._frame()
        with _temporary(host, len(data)):
            with _bgr(host, data, w, h, 4, (0, 1, 2)) as result:
                yield result
        return
    if isinstance(image, RasterImage):
        with _bgr(host, image._live(), image.width, image.height, 4, (0, 1, 2)) as result:
            yield result
        return
    if isinstance(image, str):
        image = _прочитать(milieu, image)
    if isinstance(image, (bytes, bytearray)):
        _нужен_растр()
        with _ИмгМост(host) as bridge:
            try:
                with _temporary(host, len(image)):
                    frame = _img.decode(bytes(image), homeostasis=bridge).frames[0]
                with _temporary(host, len(frame.data)):
                    frame = _img.convert(frame, "bgr8", homeostasis=bridge)
            except _img.LimitExceededError:
                raise
            except _img.ImageError as error:
                _отказ("cannot decode image file; for raw pixels pass (data, width, height): " + str(error))
        with _temporary(host, len(frame.data)):
            yield bytes(frame.data), frame.width, frame.height
        return
    if isinstance(image, (tuple, list)) and len(image) == 3:
        data, w, h = image
        if (not isinstance(data, (bytes, bytearray)) or type(w) is not int or type(h) is not int
                or not 0 < w <= len(data) or not 0 < h <= len(data)):
            _не_тот_тип("a (pixels, width, height) tuple needs raw pixel bytes and the size")
        stride, remainder = divmod(len(data), w * h)
        if remainder or stride not in (1, 3, 4):
            _не_тот_тип("pixel bytes must be width*height bytes long for L, *3 for RGB or *4 for RGBA")
        offsets = (0, 0, 0) if stride == 1 else (2, 1, 0)
        with _bgr(host, data, w, h, stride, offsets) as result:
            yield result
        return
    _не_тот_тип("decode expects a Codes raster, local file, file bytes or (raw pixels, width, height)")


class _Кортеж:
    """Именованный кортеж pyzbar (Rect, Point): поля по имени, x, y = p, p[0]."""

    ПОЛЯ = ()

    def __init__(self, milieu, значения=()):
        self.milieu = milieu
        self._typhon_handle = None
        self._з = tuple(значения)

    @typhon_getitem
    def __getitem__(self, i):
        self.milieu.organism.stress(1)
        if isinstance(i, slice):
            return self._з[i]
        if isinstance(i, bool) or not isinstance(i, int):
            _не_тот_тип("tuple indices must be integers or slices")
        if not -len(self._з) <= i < len(self._з):
            _отказ("tuple index out of range")
        return self._з[i]

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return len(self._з)

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._з)

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_repr
    def __repr__(self):
        self.milieu.organism.stress(1)
        return "%s(%s)" % (type(self).__name__,
                           ", ".join("%s=%r" % п for п in zip(self.ПОЛЯ, self._з)))

    @typhon_str
    def __str__(self):
        return self.__repr__()


def _поле_кортежа(i, описание):
    def получить(self):
        self.milieu.organism.stress(1)
        return self._з[i]
    получить.__annotations__ = {"return": "int"}
    return typhon_visible(описание)(property(получить))


@typhon_type
class Rect(_Кортеж):
    TYPHON_QUALNAME = "pyzbar.locations.Rect"
    TYPHON_DESCRIPTION = ("A box: left, top, width, height — by name or as a tuple: "
                          "x, y, w, h = d.rect.")
    ПОЛЯ = ("left", "top", "width", "height")
    left = _поле_кортежа(0, "Left edge in pixels.")
    top = _поле_кортежа(1, "Top edge in pixels.")
    width = _поле_кортежа(2, "Width in pixels.")
    height = _поле_кортежа(3, "Height in pixels.")


@typhon_type
class Point(_Кортеж):
    TYPHON_QUALNAME = "pyzbar.locations.Point"
    TYPHON_DESCRIPTION = "A corner: x, y — by name or as a tuple: x, y = p."
    ПОЛЯ = ("x", "y")
    x = _поле_кортежа(0, "x in pixels.")
    y = _поле_кортежа(1, "y in pixels.")


@typhon_type
class Decoded:
    """Найденный код, как Decoded у pyzbar."""

    TYPHON_QUALNAME = "pyzbar.pyzbar.Decoded"
    TYPHON_DESCRIPTION = (
        "A found code: data (bytes; .decode('utf-8') for text), type ('QRCODE'), rect "
        "(left, top, width, height), polygon (a list of points with x, y), quality, "
        "orientation.")

    def __init__(self, milieu, найдено=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._н = найдено

    @typhon_visible("Contents as bytes: obj.data.decode('utf-8') for text.")
    @property
    def data(self) -> bytes:
        self.milieu.organism.stress(1)
        _оплатить(self.milieu.organism, len(self._н.data))
        return self._н.data

    @typhon_visible("Kind of code: 'QRCODE'.")
    @property
    def type(self) -> str:
        self.milieu.organism.stress(1)
        return "QRCODE"

    @typhon_visible("Bounding box: rect.left, rect.top, rect.width, rect.height, or x, y, w, "
                    "h = obj.rect.")
    @property
    def rect(self) -> "Rect":
        self.milieu.organism.stress(1)
        б = self._н.box
        return Rect(self.milieu, tuple(int(в) for в in б) if б else (0, 0, 0, 0))

    @typhon_visible("Corners of the code as a list of points: p.x, p.y, or x, y = p.")
    @property
    def polygon(self) -> list:
        self.milieu.organism.stress(1)
        углы = self._н.corners or []
        if len(углы) == 4:              # zbar обходит против часовой: TL, BL, BR, TR
            углы = [углы[0], углы[3], углы[2], углы[1]]
        return [Point(self.milieu, (int(round(x)), int(round(y)))) for x, y in углы]

    @typhon_visible("Decoding quality; 1 for a QR code.")
    @property
    def quality(self) -> int:
        self.milieu.organism.stress(1)
        return 1

    @typhon_visible("Orientation of the code: 'UP', 'RIGHT', 'DOWN' or 'LEFT'.")
    @property
    def orientation(self) -> str:
        self.milieu.organism.stress(1)
        углы = self._н.corners
        if not углы:
            return "UP"
        (x0, y0), (x1, y1) = углы[0], углы[1]
        dx, dy = x1 - x0, y1 - y0
        if abs(dx) >= abs(dy):
            return "UP" if dx > 0 else "DOWN"
        return "RIGHT" if dy > 0 else "LEFT"


@typhon_type
class ZBarSymbol:
    TYPHON_DESCRIPTION = "Code kinds: ZBarSymbol.QRCODE (and others)."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _вид(значение, описание):                               # noqa: N805
        def получить(self):
            self.milieu.organism.stress(1)
            return значение
        получить.__annotations__ = {"return": "int"}
        return typhon_visible(описание)(property(получить))

    QRCODE = _вид(64, "Symbol kind: QR code.")
    EAN13 = _вид(13, "Symbol kind: EAN-13 barcode.")
    EAN8 = _вид(8, "Symbol kind: EAN-8 barcode.")
    UPCA = _вид(12, "Symbol kind: UPC-A barcode.")
    CODE128 = _вид(128, "Symbol kind: Code 128 barcode.")
    del _вид


@typhon_type
class PyzbarModule:
    """Точка входа `pyzbar`; `pyzbar.pyzbar` ведёт на него же."""

    TYPHON_MODULE = "pyzbar"
    TYPHON_DESCRIPTION = (
        "Reading codes from pictures: `from pyzbar.pyzbar import decode`, then for d in "
        "decode('photo.jpg'): d.data.decode('utf-8'), d.rect, d.polygon. A picture is a "
        "file name, a file opened with 'rb', the file's bytes, or raw pixels as "
        "(img.tobytes(), img.width, img.height).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("submodules::pyzbar.pyzbar: decode, ZBarSymbol.")
    @property
    def pyzbar(self) -> "PyzbarModule":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible(
        "Find and read codes in a picture: decode(image, symbols=None). image is a file "
        "name, a file opened with 'rb', encoded bytes, a Codes raster, or raw pixels as "
        "(img.tobytes(), width, height) in L, RGB or RGBA — for Pillow set img = image.convert('RGB') first. Use "
        "decode((img.tobytes(), img.width, img.height)). Returns a list of Decoded, empty "
        "when nothing is found.")
    def decode(self, image: object, symbols: object = None, scan_locations: bool = False,
               **kwargs) -> list:
        self.milieu.organism.stress(1)
        if scan_locations or kwargs:
            _отказ("decode supports image and symbols; scan_locations and extra options are unsupported")
        if symbols is not None and 64 not in list(symbols):
            return []
        if is_script_file(image):
            image = _прочитать(self.milieu, image)
        with _пиксели(self.milieu, image) as (bgr, ш, в):
            _оплатить(self.milieu.organism, len(bgr))
            найдено = _либа(_mq.read_all, bgr, ш, в, "bgr8",
                            homeostasis=_Переходник(self.milieu.organism))
        return [Decoded(self.milieu, н) for н in найдено]

    @typhon_visible("Code kinds: ZBarSymbol.QRCODE…")
    @property
    def ZBarSymbol(self) -> "ZBarSymbol":
        self.milieu.organism.stress(1)
        return ZBarSymbol(self.milieu)


# ═════════════════════════ объявление ═════════════════════════

ФАСАД = Facade(
    name="Codes",
    description=(
        "QR codes and barcodes: python-qrcode (`qrcode`: make and style QR codes, save "
        "PNG/JPEG/SVG), python-barcode (`barcode`: EAN-13, EAN-8, UPC-A, Code 128), pyzbar "
        "(`pyzbar`: read QR codes from pictures)."
        ' Use publish_result(qrcode.make(data)) or publish_result(barcode_obj). print(obj) previews the chosen format locally.'),
    objects=[QrcodeModule, QRCode, PilImage, RasterImage, ImageFactory, ModuleDrawer, ColorMask,
             BarcodeModule, Barcode, BarcodeWriter,
             PyzbarModule, Decoded, Rect, Point, ZBarSymbol],
    entries={"qrcode": QrcodeModule, "barcode": BarcodeModule, "pyzbar": PyzbarModule},
    python_modules=dict(
        [(м, "qrcode") for м in ("qrcode", "qrcode.constants", "qrcode.image",
                                 "qrcode.image.svg", "qrcode.image.pil", "qrcode.image.pure",
                                 "qrcode.image.styledpil", "qrcode.image.styles",
                                 "qrcode.image.styles.moduledrawers",
                                 "qrcode.image.styles.moduledrawers.pil",
                                 "qrcode.image.styles.colormasks")]
        + [("barcode", "barcode"), ("barcode.writer", "barcode"), ("pyzbar", "pyzbar"),
           ("pyzbar.pyzbar", "pyzbar")]),
    groups=[
        Group("styles", "Styled QR codes: module shapes (RoundedModuleDrawer, "
                        "CircleModuleDrawer…) and color masks (SolidFillColorMask, "
                        "RadialGradiantColorMask…) for StyledPilImage"
                        ' Use publish_result(qr.make_image()) to send the generated image.'),
        Group("submodules", "Submodules as attributes — qrcode.image.svg, "
                            "qrcode.image.styles.moduledrawers, barcode.writer, pyzbar.pyzbar "
                            "(each is the module itself)"),
    ],
)
