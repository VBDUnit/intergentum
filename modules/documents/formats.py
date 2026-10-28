# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Форматы документов и их распознавание по байтам (арх §6, §11): подсказка типа бывает пустой, лживой и
добросовестно неверной — решают байты.

- pdf — сигнатура `%PDF-` в первом килобайте (ISO 32000-1 §7.5.2 допускает мусор перед ней);
- docx, pptx, xlsx — zip-пакет OOXML, первая запись которого `[Content_Types].xml`; по первым байтам три формата
  не различаются — тип задают имена частей (`word/`, `ppt/`, `xl/`). Шапка часто их уже содержит (локальные заголовки
  идут подряд), тогда ответ синхронный; иначе — оглавление zip в хвосте файла, асинхронно.

Это распознавание, а не разбор: содержимое читают библиотеки в процессах-воркерах."""
import struct
from dataclasses import dataclass

#: Сколько байт шапки смотрит распознавание (шапка чанка всегда в памяти — первые килобайты).
HEAD = 4096
PDF_WINDOW = 1024


@dataclass(frozen=True)
class Format:
    name: str           # pdf, docx, pptx, xlsx
    hint: str           # подсказка типа
    title: str          # имя формата для людей и прозы утверждений
    extensions: tuple
    part: str = ''      # корневая папка частей пакета OOXML


PDF = Format('pdf', 'application/pdf', 'PDF', ('pdf',))
DOCX = Format('docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'Word', ('docx',),
              'word/')
PPTX = Format('pptx', 'application/vnd.openxmlformats-officedocument.presentationml.presentation', 'PowerPoint',
              ('pptx',), 'ppt/')
XLSX = Format('xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'Excel', ('xlsx',), 'xl/')
ALL = (PDF, DOCX, PPTX, XLSX)
OFFICE = (DOCX, PPTX, XLSX)
BY_NAME = {fmt.name: fmt for fmt in ALL}
BY_HINT = {fmt.hint: fmt for fmt in ALL}
ALL_HINTS = tuple(fmt.hint for fmt in ALL)
OFFICE_HINTS = tuple(fmt.hint for fmt in OFFICE)

ZIP_LOCAL = b'PK\x03\x04'
ZIP_CENTRAL = b'PK\x01\x02'
ZIP_END = b'PK\x05\x06'
CONTENT_TYPES = b'[Content_Types].xml'
#: Хвост, в котором ищется конец оглавления zip: 22 байта записи плюс комментарий до 65535.
ZIP_TAIL = 22 + 65535
_LOCAL = struct.Struct('<4sHHHHHIIIHH')
_END = struct.Struct('<4sHHHHIIH')
_CENTRAL = struct.Struct('<4sHHHHHHIIIHHHHHII')

#: Результат распознавания офисного пакета, когда шапка не назвала формат.
OFFICE_UNKNOWN = 'office'


def is_pdf(head):
    return b'%PDF-' in head[:PDF_WINDOW]


def is_office_package(head):
    """zip-пакет OOXML: первая локальная запись — `[Content_Types].xml`."""
    if len(head) < _LOCAL.size or not head.startswith(ZIP_LOCAL):
        return False
    name_len = _LOCAL.unpack_from(head)[9]
    return head[_LOCAL.size:_LOCAL.size + name_len] == CONTENT_TYPES


def _by_part(names):
    for name in names:
        for fmt in OFFICE:
            if name.startswith(fmt.part.encode()):
                return fmt
    return None


def head_names(head):
    """Имена локальных записей zip, целиком лежащих в шапке (запись с отложенными размерами — конец перебора)."""
    names, offset = [], 0
    while offset + _LOCAL.size <= len(head) and head[offset:offset + 4] == ZIP_LOCAL:
        _sig, _ver, flags, _method, _t, _d, _crc, packed, _size, name_len, extra_len = _LOCAL.unpack_from(head, offset)
        start = offset + _LOCAL.size
        if start + name_len > len(head):
            break
        names.append(head[start:start + name_len])
        if flags & 0x08:
            break       # размер данных — после данных: где следующая запись, шапка не скажет
        offset = start + name_len + extra_len + packed
    return names


def recognize(head):
    """Формат по шапке: `Format`, `OFFICE_UNKNOWN` (пакет OOXML, формат — в оглавлении) или `None` (не документ)."""
    if is_pdf(head):
        return PDF
    if not is_office_package(head):
        return None
    return _by_part(head_names(head)) or OFFICE_UNKNOWN


def central_names(tail, tail_offset):
    """Имена записей из оглавления zip в хвосте файла; оглавление не целиком в хвосте — `None` (смещение и размер
    вернёт `central_window`)."""
    end = tail.rfind(ZIP_END)
    if end < 0 or end + _END.size > len(tail):
        return None
    _sig, _disk, _start, _here, _total, size, offset, _comment = _END.unpack_from(tail, end)
    local = offset - tail_offset
    if local < 0 or local + size > len(tail):
        return (offset, size)
    names, pos = [], local
    while pos + _CENTRAL.size <= local + size and tail[pos:pos + 4] == ZIP_CENTRAL:
        fields = _CENTRAL.unpack_from(tail, pos)
        name_len, extra_len, comment_len = fields[10], fields[11], fields[12]
        start = pos + _CENTRAL.size
        names.append(tail[start:start + name_len])
        pos = start + name_len + extra_len + comment_len
    return names


async def office_format(chunk):
    """Точный формат пакета OOXML по оглавлению zip (хвост файла, асинхронно); не нашли — `None`."""
    size = chunk.size
    start = max(0, size - ZIP_TAIL)
    tail = bytes(await chunk.read_async(start, size - start))
    found = central_names(tail, start)
    if isinstance(found, tuple):
        offset, length = found
        found = central_names(bytes(await chunk.read_async(offset, size - offset)), offset)
    if not found or isinstance(found, tuple):
        return None
    return _by_part(found)


def head_of(chunk):
    """Шапка чанка синхронно (она всегда в памяти); нет — `None`."""
    head = chunk.try_read(0, min(chunk.size, HEAD))
    return None if head is None else bytes(head)


async def recognize_chunk(chunk):
    """Формат чанка до конца: шапка, при нужде — оглавление zip. `None` — не документ."""
    head = head_of(chunk)
    if head is None:
        head = bytes(await chunk.read_async(0, min(chunk.size, HEAD)))
    fmt = recognize(head)
    if fmt == OFFICE_UNKNOWN:
        return await office_format(chunk)
    return fmt
