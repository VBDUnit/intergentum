# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Форматы документов и их распознавание по байтам (арх §6, §11): подсказка типа бывает пустой, лживой и
добросовестно неверной — решают байты.

- pdf — сигнатура `%PDF-` в первом килобайте (ISO 32000-1 §7.5.2 допускает мусор перед ней);
- docx, pptx, xlsx — пакет OOXML (ECMA-376, часть 2, «Open Packaging Conventions»): zip, в котором есть часть
  `[Content_Types].xml`. Вид документа объявлен в ней — типом главной части (`…wordprocessingml.document.main+xml` —
  Word и т. д.). Ни порядок записей zip, ни имена папок (`word/`, `ppt/`, `xl/`) стандартом не заданы — это привычки
  программ, и по ним формат не решается.

Синхронно — по шапке (она всегда в памяти): pdf; пакет, у которого `[Content_Types].xml` целиком лежит в шапке.
Иначе шапка формат не решает (`UNDECIDED` — zip, ответ — в его оглавлении) — асинхронно: оглавление zip в хвосте
файла, по нему — сама часть `[Content_Types].xml`.

Это распознавание, а не разбор: содержимое читают библиотеки в процессах-воркерах."""
import struct
import zlib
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
#: Имя части объявлений типов пакета OOXML; имена частей OPC сравниваются без учёта регистра (ECMA-376 ч. 2 §9.1.1.1).
CONTENT_TYPES = '[content_types].xml'
#: Хвост, в котором ищется конец оглавления zip: 22 байта записи плюс комментарий до 65535.
ZIP_TAIL = 22 + 65535
#: Предел части `[Content_Types].xml` — сжатой и распакованной: настоящая весит единицы килобайт; больше — не пакет
#: Office, а попытка заставить распознавание распаковывать (бомба), и распаковка обрывается на пределе.
CONTENT_TYPES_MAX = 1 << 20
_LOCAL = struct.Struct('<4sHHHHHIIIHH')
_END = struct.Struct('<4sHHHHIIH')
_CENTRAL = struct.Struct('<4sHHHHHHIIIHHHHHII')
_STORED, _DEFLATED = 0, 8
_DATA_DESCRIPTOR = 0x08
_ZIP64 = 0xFFFFFFFF
ROOT_RELS = '_rels/.rels'

#: Шапка формат не решила: это zip, и ответ — в его оглавлении (асинхронно).
UNDECIDED = 'undecided'


def is_pdf(head):
    return b'%PDF-' in head[:PDF_WINDOW]


def _metadata_format(parts, members, *, partial=False):
    """Определить роль по корневой связи и типу её цели в двух ограниченных XML-частях."""
    from .lib import microooxml as opc
    budget = opc.Budget(opc.DEFAULT)
    try:
        defaults, overrides = opc.opc_types(parts[CONTENT_TYPES], budget)
        main = opc.opc_main_part(opc.opc_relations(parts[ROOT_RELS], budget))
    except (opc.MalformedError, opc.LimitExceededError):
        return None
    if main is None:
        return None
    if main not in members:
        return UNDECIDED if partial else None
    mime = overrides.get(main) or defaults.get(main.rpartition('.')[2].casefold())
    return BY_NAME.get(opc.opc_main_format(mime))


def _unpacked(method, packed):
    """Тело записи zip → байты части; способ сжатия не stored/deflate или больше предела — `None`."""
    if method == _STORED:
        return packed if len(packed) <= CONTENT_TYPES_MAX else None
    if method != _DEFLATED:
        return None
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    try:
        data = inflater.decompress(packed, CONTENT_TYPES_MAX + 1)
    except zlib.error:
        return None
    return data if inflater.eof and len(data) <= CONTENT_TYPES_MAX else None


def _local_entries(head):
    """Записи zip, чьи заголовки целиком в шапке: `(имя, флаги, способ, сжатый размер, начало данных)`. Запись с
    отложенными размерами — конец перебора: где следующая, шапка не скажет."""
    offset = 0
    while offset + _LOCAL.size <= len(head) and head[offset:offset + 4] == ZIP_LOCAL:
        _sig, _ver, flags, method, _t, _d, _crc, packed, _size, name_len, extra_len = _LOCAL.unpack_from(head, offset)
        start = offset + _LOCAL.size
        if start + name_len + extra_len > len(head):
            return
        data = start + name_len + extra_len
        yield head[start:start + name_len], flags, method, packed, data
        if flags & _DATA_DESCRIPTOR:
            return
        offset = data + packed


def recognize(head):
    """Формат по шапке: `Format`, `UNDECIDED` (zip, решает оглавление — асинхронно) или `None` (не документ)."""
    if is_pdf(head):
        return PDF
    if not head.startswith(ZIP_LOCAL):
        return None
    parts, members = {}, set()
    for name, flags, method, packed, data in _local_entries(head):
        name = name.decode('utf-8', 'replace')
        members.add(name)
        key = name.casefold()
        if key not in (CONTENT_TYPES, ROOT_RELS):
            continue
        if flags & _DATA_DESCRIPTOR or data + packed > len(head):
            return UNDECIDED
        part = _unpacked(method, head[data:data + packed])
        if part is None:
            return None
        parts[key] = part
    return _metadata_format(parts, members, partial=True) if len(parts) == 2 else UNDECIDED


def _central_entries(tail, tail_offset):
    """Записи оглавления zip в хвосте файла: `[(имя, способ, сжатый размер, смещение заголовка)]`; оглавление не
    целиком в хвосте — `(смещение, размер)` оглавления; конца оглавления нет — `None`."""
    end = tail.rfind(ZIP_END)
    if end < 0 or end + _END.size > len(tail):
        return None
    _sig, _disk, _start, _here, _total, size, offset, _comment = _END.unpack_from(tail, end)
    local = offset - tail_offset
    if local < 0 or local + size > len(tail):
        return (offset, size)
    entries, pos = [], local
    while pos + _CENTRAL.size <= local + size and tail[pos:pos + 4] == ZIP_CENTRAL:
        fields = _CENTRAL.unpack_from(tail, pos)
        method, packed, name_len, extra_len, comment_len, header = (fields[4], fields[8], fields[10], fields[11],
                                                                    fields[12], fields[16])
        start = pos + _CENTRAL.size
        entries.append((tail[start:start + name_len], method, packed, header))
        pos = start + name_len + extra_len + comment_len
    return entries


async def office_format(chunk):
    """Формат пакета OOXML по объявлению типов: оглавление zip в хвосте файла → запись `[Content_Types].xml` → тип
    главной части (асинхронно, окнами). Не пакет Office — `None`."""
    size = chunk.size
    start = max(0, size - ZIP_TAIL)
    tail = bytes(await chunk.read_async(start, size - start))
    found = _central_entries(tail, start)
    if isinstance(found, tuple):
        offset, length = found
        if offset + length > size:
            return None
        found = _central_entries(bytes(await chunk.read_async(offset, size - offset)), offset)
    if not found or isinstance(found, tuple):
        return None
    parts, members = {}, set()
    for name, method, packed, header in found:
        name = name.decode('utf-8', 'replace')
        members.add(name)
        key = name.casefold()
        if key not in (CONTENT_TYPES, ROOT_RELS):
            continue
        if packed > CONTENT_TYPES_MAX or header == _ZIP64 or header + _LOCAL.size > size:
            return None
        local = bytes(await chunk.read_async(header, _LOCAL.size))
        if not local.startswith(ZIP_LOCAL):
            return None
        name_len, extra_len = _LOCAL.unpack_from(local)[9:11]
        data = header + _LOCAL.size + name_len + extra_len
        if data + packed > size:
            return None
        part = _unpacked(method, bytes(await chunk.read_async(data, packed)))
        if part is None or key in parts:
            return None
        parts[key] = part
    return _metadata_format(parts, members) if len(parts) == 2 else None


def head_of(chunk):
    """Шапка чанка, если доступна в памяти для синхронного чтения; иначе `None`."""
    head = chunk.try_read(0, min(chunk.size, HEAD))
    return None if head is None else bytes(head)


async def recognize_chunk(chunk):
    """Формат чанка до конца: шапка, при нужде — оглавление zip. `None` — не документ."""
    head = head_of(chunk)
    if head is None:
        head = bytes(await chunk.read_async(0, min(chunk.size, HEAD)))
    fmt = recognize(head)
    if fmt == UNDECIDED:
        return await office_format(chunk)
    return fmt
