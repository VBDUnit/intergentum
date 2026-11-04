# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Форматы модуля изображений (арх §6): подсказки типа, расширения, распознавание по первым байтам.

Сторона без ядра: файл импортируют и процесс системы, и воркер пула. Распознавание растра — сигнатурами реестра
декодеров либы (`microimg.sniff`); apng отличается от png чанком `acTL` до первого `IDAT`. Вектор либа по сигнатуре не
различает — его признаки статичны и короткие: svg — текст с корневым `<svg` в шапке, emf — запись заголовка с меткой
` EMF` на смещении 40, wmf — размещаемый заголовок `D7 CD C6 9A` или заголовок метафайла (тип 1/2, размер 9 слов)."""
import dataclasses

from modules.images.lib import microimg


@dataclasses.dataclass(frozen=True)
class Format:
    name: str               # имя в именах эффекторов и утверждений: png, jpeg, …
    hint: str               # подсказка типа чанка
    extensions: tuple       # расширения без точки; первое — для записи
    title: str              # заглавное имя для проз и описаний
    vector: bool = False
    writable: bool = False


RASTER = (
    Format('png', 'image/png', ('png',), 'PNG', writable=True),
    Format('apng', 'image/apng', ('apng', 'png'), 'APNG', writable=True),
    Format('jpeg', 'image/jpeg', ('jpg', 'jpeg', 'jpe', 'jfif'), 'JPEG', writable=True),
    Format('gif', 'image/gif', ('gif',), 'GIF', writable=True),
    Format('bmp', 'image/bmp', ('bmp',), 'BMP'),
    Format('dib', 'image/dib', ('dib',), 'DIB'),
    Format('tga', 'image/tga', ('tga', 'icb', 'vda', 'vst'), 'TGA'),
    Format('qoi', 'image/qoi', ('qoi',), 'QOI'),
    Format('pnm', 'image/pnm', ('pnm', 'pbm', 'pgm', 'ppm'), 'PNM'),
    Format('pcx', 'image/pcx', ('pcx',), 'PCX'),
    Format('ico', 'image/x-icon', ('ico', 'cur'), 'ICO'),
    Format('tiff', 'image/tiff', ('tif', 'tiff'), 'TIFF'),
    Format('xbm', 'image/x-xbitmap', ('xbm',), 'XBM'),
    Format('xpm', 'image/x-xpixmap', ('xpm',), 'XPM'),
)
VECTOR = (
    Format('svg', 'image/svg+xml', ('svg',), 'SVG', vector=True),
    Format('emf', 'image/emf', ('emf',), 'EMF', vector=True),
    Format('wmf', 'image/wmf', ('wmf',), 'WMF', vector=True),
)
ENCODED = RASTER + VECTOR
#: Сырьё конвейера (сигнатуры нет: подсказка и мета размеров, которые ставит сам модуль, арх §11).
RAW_FORMATS = ('bgra8', 'bgra16', 'gray8', 'gray16')
RAW_HINTS = tuple(f'image/{name}' for name in RAW_FORMATS)
#: Float-сырьё (канон v26.170, решение владельца 03.11): 32 бита на канал, линейные значения любого диапазона (глубина,
#: нормали, позиции, линейный свет). Кодировщики его не едят: к ним — через `converter_image_depth` (8 бит
#: `normalize`); обработчики `apply` / `fit`, конвертеры, анализаторы и просмотрщик — да.
FLOAT_FORMATS = ('gray32f', 'bgra32f')
FLOAT_HINTS = tuple(f'image/{name}' for name in FLOAT_FORMATS)
#: Всё сырьё конвейера — целое и float.
PIPELINE_FORMATS = RAW_FORMATS + FLOAT_FORMATS
PIPELINE_HINTS = RAW_HINTS + FLOAT_HINTS
#: Форматы с пометкой EXIF о повороте снимка, которую читает либа (`format_details['exif_orientation']`): их декодеры
#: принимают `auto_orient` (арх §9).
EXIF_FORMATS = frozenset(('jpeg',))
ALL_HINTS = tuple(fmt.hint for fmt in ENCODED) + PIPELINE_HINTS
BY_NAME = {fmt.name: fmt for fmt in ENCODED}
BY_HINT = {fmt.hint: fmt for fmt in ENCODED}
WRITABLE = tuple(fmt for fmt in ENCODED if fmt.writable)
ALL_EXTENSIONS = tuple(dict.fromkeys(ext for fmt in ENCODED for ext in fmt.extensions))

#: Сколько байт шапки смотрят распознавание и анализаторы синхронно (шапка чанка в памяти — первые 4 КиБ).
HEAD = 4096
_UTF8_BOM = b'\xef\xbb\xbf'
_WMF_PLACEABLE = b'\xd7\xcd\xc6\x9a'


def raw_hint(pixel_format):
    return f'image/{pixel_format}'


def is_svg(head):
    """Корневой элемент `<svg` (или `<…:svg` с префиксом пространства имён) в шапке: пролог `<?xml`, комментарии и
    `<!DOCTYPE` перед ним допустимы, текст до корня — только пробельный."""
    text = bytes(head[:HEAD])
    if text.startswith(_UTF8_BOM):
        text = text[len(_UTF8_BOM):]
    position = 0
    while True:
        start = _skip_space(text, position)
        if start >= len(text) or text[start:start + 1] != b'<':
            return False
        for opening, closing in ((b'<?', b'?>'), (b'<!--', b'-->'), (b'<!', b'>')):
            if text.startswith(opening, start):
                end = text.find(closing, start + len(opening))
                if end < 0:
                    return False
                position = end + len(closing)
                break
        else:
            name = _name_at(text, start + 1).lower()
            return name == b'svg' or name.endswith(b':svg')


def _skip_space(text, position):
    while position < len(text) and text[position:position + 1] in (b' ', b'\t', b'\r', b'\n'):
        position += 1
    return position


def _name_at(text, position):
    end = position
    while end < len(text) and text[end:end + 1] not in (b' ', b'\t', b'\r', b'\n', b'>', b'/'):
        end += 1
    return text[position:end]


def is_emf(head):
    return len(head) >= 44 and bytes(head[0:4]) == b'\x01\x00\x00\x00' and bytes(head[40:44]) == b' EMF'


def is_wmf(head):
    head = bytes(head[:18])
    if head.startswith(_WMF_PLACEABLE):
        return True
    return len(head) >= 18 and head[0:2] in (b'\x01\x00', b'\x02\x00') and head[2:4] == b'\x09\x00' \
        and head[4:6] in (b'\x00\x01', b'\x00\x03')


def _is_apng(head):
    animation = head.find(b'acTL')
    data = head.find(b'IDAT')
    return animation >= 0 and (data < 0 or animation < data)


def recognize(head):
    """Формат по первым байтам или `None`. `head` — байты начала чанка (шапка)."""
    head = bytes(head)
    if is_emf(head):
        return BY_NAME['emf']
    if is_wmf(head):
        return BY_NAME['wmf']
    if is_svg(head):
        return BY_NAME['svg']
    try:
        name = microimg.sniff(head)
    except microimg.ImageError:
        return None
    if name is None:
        return None
    if name == 'png' and _is_apng(head):
        return BY_NAME['apng']
    return BY_NAME.get(name)
