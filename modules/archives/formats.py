# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Форматы архивов и их распознавание по байтам (арх §6, §11): подсказка типа бывает пустой, лживой и добросовестно
неверной — решают байты. Само распознавание — чистая функция библиотеки `sniff(head)` (та же, по которой выбирает
`open()`): сигнатуры живут в либе, не здесь. Здесь — соответствие ответа либы подсказкам типа системы.

Сжатый поток (`gz`, `bz2`, `xz`) по шапке — только он сам: `tar.gz` по первым байтам — gzip, что внутри, видно
после распаковки. Это распознавание, а не разбор: содержимое читает либа в процессах-воркерах."""
from dataclasses import dataclass

from modules.archives.lib import archivelib

#: Сколько байт шапки смотрит распознавание: tar узнаётся по сигнатуре `ustar` на 257-м байте (записка либы 2.1.0).
HEAD = 512
#: Подсказка вынутого файла (решение владельца 28.10, В2): тип члена узнают по байтам те, кто его откроет.
MEMBER_HINT = 'application/octet-stream'


@dataclass(frozen=True)
class Format:
    name: str               # имя для людей и прозы утверждений
    hint: str               # подсказка типа
    sniffed: tuple          # ответы `archivelib.sniff`
    extensions: tuple


ZIP = Format('zip', 'application/zip', ('zip',), ('zip',))
TAR = Format('tar', 'application/x-tar', ('tar',), ('tar',))
SEVEN_ZIP = Format('7z', 'application/x-7z-compressed', ('7z',), ('7z',))
RAR = Format('rar', 'application/vnd.rar', ('rar3', 'rar5'), ('rar',))
GZIP = Format('gzip', 'application/gzip', ('gz',), ('gz', 'tgz'))
BZIP2 = Format('bzip2', 'application/x-bzip2', ('bz2',), ('bz2', 'tbz2', 'tbz'))
XZ = Format('xz', 'application/x-xz', ('xz',), ('xz', 'txz'))
CPIO = Format('cpio', 'application/x-cpio', ('cpio',), ('cpio',))
AR = Format('ar', 'application/x-archive', ('ar',), ('a', 'ar'))
ALL = (ZIP, TAR, SEVEN_ZIP, RAR, GZIP, BZIP2, XZ, CPIO, AR)
HINTS = tuple(fmt.hint for fmt in ALL)
BY_NAME = {fmt.name: fmt for fmt in ALL}
_BY_SNIFF = {sniffed: fmt for fmt in ALL for sniffed in fmt.sniffed}


def recognize(head):
    """Формат по шапке (`bytes`); не архив — `None`."""
    return _BY_SNIFF.get(archivelib.sniff(bytes(head)))


def head_of(chunk):
    """Шапка чанка синхронно (она всегда в памяти); нет — `None`."""
    head = chunk.try_read(0, min(chunk.size, HEAD))
    return None if head is None else bytes(head)


async def recognize_chunk(chunk):
    """Формат бинарного чанка (шапка, при нужде — асинхронным чтением); текстовый и не архив — `None`."""
    if not hasattr(chunk, 'try_read'):
        return None
    head = head_of(chunk)
    if head is None:
        head = bytes(await chunk.read_async(0, min(chunk.size, HEAD)))
    return recognize(head)
