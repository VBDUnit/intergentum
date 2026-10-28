# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.detect — распознавание формата по сигнатуре; open() и create().

al.open(source) сам определяет формат по первым байтам (расширению имени не
верит), при необходимости оборачивает поток инфляцией gzip/bzip2/xz и отдаёт
читателя формата. Сжатый поток без контейнера внутри — одиночный файл.
"""
from ..io import SingleFileVolume, DecompressedStream
from ..codec import make_inflate
from ..veg import Creature, Limits
from ..exceptions import UnsupportedFeature, CorruptArchive
from .tar import TarArchive
from .singlefile import (SingleFileArchive, guess_member_name,
                         gzip_stored_name, gzip_stored_mtime)
from .cpio import CpioArchive
from .ar import ArArchive
from .zip import ZipArchive
from .zipwriter import ZipWriter
from .tarwriter import TarWriter, SingleFileWriter
from .sevenzip import SevenZipArchive
from .rar import Rar3Archive, Rar5Archive


# магические сигнатуры сжатия (первые байты)
_GZIP_MAGIC = b"\x1f\x8b"
_BZIP2_MAGIC = b"BZh"
_XZ_MAGIC = b"\xfd7zXZ\x00"

# сигнатуры контейнеров
_CPIO_MAGICS = (b"070701", b"070702", b"070707")
_AR_MAGIC = b"!<arch>\n"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")   # LFH / empty / spanned
_7Z_MAGIC = b"7z\xbc\xaf\x27\x1c"
_RAR_MAGIC_PREFIX = b"Rar!\x1a\x07"          # общий префикс RAR3/RAR5
_RAR3_SIG = b"Rar!\x1a\x07\x00"              # RAR 2.9/3.x
_RAR5_SIG = b"Rar!\x1a\x07\x01\x00"          # RAR5


# имя формата одиночного сжатого потока → имя кодека инфляции
_CODEC_OF = {"gz": "gzip", "bz2": "bzip2", "xz": "xz"}

# сколько первых байт нужно sniff, чтобы увидеть всё, что он умеет увидеть
SNIFF_HEAD = 263


def _looks_like_tar(head):
    """ustar-магия в заголовке (октет 257..262 = 'ustar'). Старый tar без
    сигнатуры по шапке не распознаётся."""
    return len(head) >= 263 and head[257:262] == b"ustar"


def _sniff_container(head):
    """Контейнеры, которые бывают и голыми, и внутри сжатого потока."""
    if head.startswith(_AR_MAGIC):
        return "ar"
    if head[:6] in _CPIO_MAGICS:
        return "cpio"
    if _looks_like_tar(head):
        return "tar"
    return None


def sniff(head):
    """Распознать формат по первым байтам, ничего не открывая и не разжимая.

    Чистая функция: та же логика, по которой выбирает формат open(). Вернуть
    имя формата — "zip", "7z", "rar3", "rar5", "gz", "bz2", "xz", "ar", "cpio",
    "tar" — или None. Сжатый поток распознаётся как "gz"/"bz2"/"xz" без
    заглядывания внутрь: tar.gz по шапке — это "gz". Для tar нужны первые
    SNIFF_HEAD (263) байт, остальным хватает восьми.
    """
    head = bytes(head[:SNIFF_HEAD])
    if head[:4] in _ZIP_MAGICS:
        return "zip"
    if head[:6] == _7Z_MAGIC:
        return "7z"
    if head[:7] == _RAR3_SIG:
        return "rar3"
    if head[:8] == _RAR5_SIG:
        return "rar5"
    if head.startswith(_GZIP_MAGIC):
        return "gz"
    if head.startswith(_BZIP2_MAGIC):
        return "bz2"
    if head.startswith(_XZ_MAGIC):
        return "xz"
    return _sniff_container(head)


def open(source, serotonin_mult=1.0, cortisol_mult=1.0, limits=None,
         password=None, volumes=None, creature=None, _peek=1024):
    """Открыть архив. source: путь, bytes, или бинарный файловый объект.

    volumes: список дополнительных томов (bytes/пути/файлы) для многотомных RAR —
    source это первый том, volumes — последующие по порядку. Для RAR тома со
    split-файлами склеиваются прозрачно.

    creature: ЧУЖОЙ организм. Если передан — берём его, а `limits` и множители
    игнорируются: о них позаботился тот, кто организм создал. Нужно, когда вызов
    идёт под общим кошельком хоста (агентная система считает расход всех операций
    в одном месте). Своим организмом внутри мы бы тратили мимо его манометра —
    защита есть, а снаружи её не видно, и потолок хоста на нас не действует.
    Организм сопровождает процесс; чей это процесс — решает вызывающий.

    Подставной организм обязан принимать МЕТКУ операции вторым аргументом:
    `stress(n, op)`, `stress_field(raw_len, op)`, `charge(n, op)`, `release(n)`,
    `descend(op)`, `ascend()`. Метка нужна, чтобы паника называла операцию,
    поэтому счётчик вида `stress(self, n=1)` здесь споткнётся.

    Без `creature` рождается свой организм процесса; множители поднимают и
    серотонин, и потолок кортизола. Возвращает ридер формата.
    """
    if creature is None:
        if limits is None:
            limits = Limits()
        creature = Creature(limits, serotonin_mult=serotonin_mult,
                            cortisol_mult=cortisol_mult)

    # боимся с первого прочитанного символа — сам факт запроса не бесплатен
    creature.stress(1, "open-archive")
    base = SingleFileVolume(source)
    head = base.read(_peek)
    base.seek(0)

    kind = sniff(head)
    # ZIP, 7z и RAR сжимают себя сами и во внешнее сжатие не заворачиваются
    if kind == "zip":
        return ZipArchive(base, creature, password=password)
    if kind == "7z":
        return SevenZipArchive(base, creature, password=password)
    if kind in ("rar3", "rar5"):
        vol_list = None
        if volumes:
            vol_list = [SingleFileVolume(v) for v in volumes]
        cls = Rar3Archive if kind == "rar3" else Rar5Archive
        return cls(base, creature, password=password, volumes=vol_list)
    if head[:6] == _RAR_MAGIC_PREFIX:
        raise CorruptArchive("RAR: unknown signature version")

    comp = _CODEC_OF.get(kind)
    if comp is not None:
        # обернуть инфляцией; заряд живёт в фильтре
        stream = DecompressedStream(base, lambda: make_inflate(comp, creature))
        # заглянуть в распакованную голову, чтобы понять внутренний формат
        inner_head = stream.read(_peek)
        stream.seek(0)
    else:
        stream = base
        inner_head = head

    # выбор контейнера по распакованной голове
    inner = _sniff_container(inner_head)
    if inner is not None:
        cls = {"ar": ArArchive, "cpio": CpioArchive, "tar": TarArchive}[inner]
        arch = cls(stream, creature)
        arch._wrapper = comp
        return arch
    if comp is not None:
        # Сжатие есть, а контейнера внутри нет — это ОДИНОЧНЫЙ сжатый файл
        # (logs.gz, dump.sql.gz, data.jsonl.xz). Отдаём как архив из одного члена:
        # имя берём из gzip-заголовка, иначе из имени исходного файла.
        if isinstance(source, (bytes, bytearray)):
            src_name = None
        elif isinstance(source, str) or hasattr(source, "__fspath__"):
            src_name = source if isinstance(source, str) else source.__fspath__()
        else:
            src_name = getattr(source, "name", None)
        member = guess_member_name(src_name, gzip_head=head)
        return SingleFileArchive(
            stream, creature, member_name=member,
            stored_name=gzip_stored_name(head),
            compression=comp,
            mtime=gzip_stored_mtime(head) if comp == "gzip" else 0,
            packed_size=base.size())

    raise UnsupportedFeature(
        "unrecognized archive format")


# псевдоним: внутри модуля имя open — эта функция, а не встроенная
_open_archive = open


def open_nested(outer, name, password=None):
    """Открыть член name архива outer как архив — матрёшку — под тем же
    организмом.

    Вложенный архив — часть того же процесса: его разбор и распаковка тратят
    тот же серотонин, его байты держатся под кортизолом, пока он открыт, а сам
    он стоит на уровень глубже. Глубина дорожает экспонентой, поэтому бездонная
    матрёшка (и архив, содержащий сам себя) выгорает сама, без счёта уровней и
    без ловли цикла; честные несколько уровней проходят даром. Закрытие
    вложенного архива отпускает его память и поднимает уровень обратно.
    """
    cr = outer.creature
    cr.stress(1, "open-nested")
    cr.descend("open-nested")
    try:
        data = outer.read(name)
        cr.charge(len(data), "nested-source")
        try:
            inner = _open_archive(data, password=password, creature=cr)
        except BaseException:
            cr.release(len(data))
            raise
    except BaseException:
        cr.ascend()
        raise
    inner._nest_hold = len(data)
    return inner


# форматы записи: имя → (класс, кодек внешнего сжатия)
_WRITE_FORMATS = {
    "zip": ("zip", None),
    "tar": ("tar", None), "tar.gz": ("tar", "gzip"), "tgz": ("tar", "gzip"),
    "tar.bz2": ("tar", "bzip2"), "tbz2": ("tar", "bzip2"),
    "tar.xz": ("tar", "xz"), "txz": ("tar", "xz"),
    "gz": ("single", "gzip"), "bz2": ("single", "bzip2"), "xz": ("single", "xz"),
}


def create(dest=None, format="zip", serotonin_mult=1.0, cortisol_mult=1.0,
           limits=None, policy=None, method="deflate", level=6, creature=None):
    """Начать запись архива. dest: путь, файловый объект или None
    (в память, .getvalue()).

    format: "zip", "tar", "tar.gz" ("tgz"), "tar.bz2" ("tbz2"), "tar.xz" ("txz"),
    одиночный сжатый файл "gz", "bz2", "xz". method — только для zip ("deflate"
    или "store"); level — уровень сжатия кодека (для xz — preset).

    creature: чужой организм — как в `open()`. Передан — `limits` и множители
    игнорируются, расход виден в общем кошельке вызывающего.

    Без него рождается свой организм; множители поднимают оба гормона.
    Safety на упаковке: имена членов идут через path_policy.
    """
    if creature is None:
        if limits is None:
            limits = Limits()
        creature = Creature(limits, serotonin_mult=serotonin_mult,
                            cortisol_mult=cortisol_mult)
    kind = _WRITE_FORMATS.get(format)
    if kind is None:
        raise UnsupportedFeature(
            "writing format {0!r} is not supported (zip, tar, tar.gz, tar.bz2, "
            "tar.xz, gz, bz2, xz)".format(format))
    creature.stress(1, "create-archive")
    cls, codec = kind
    if cls == "zip":
        return ZipWriter(dest, creature, policy=policy, method=method, level=level)
    if cls == "tar":
        return TarWriter(dest, creature, policy=policy, codec=codec, level=level)
    return SingleFileWriter(dest, creature, policy=policy, codec=codec, level=level)
