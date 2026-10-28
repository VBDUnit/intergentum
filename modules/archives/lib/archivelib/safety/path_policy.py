# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.safety.path_policy — санитизация имён членов для записи на диск.

Гормоны сюда не вмешиваются — это жёсткие стены. Активен только на пути
«архив → диск». При выдаче в память (read/open_member) спит:
`../../etc` в памяти — просто ключ словаря, никого не переехал.

Ядро проверок — ЧИСТЫЕ функции над строкой имени, без обращения к ФС: детерминизм,
тестируемость без диска. Финальный realpath-против-цели (нужен реальный диск и
целевой каталог) — отдельный чек `resolve_within`, зовётся при самой записи.

ПАРАНОИК ПО УМОЛЧАНИЮ и КРОССФОРМАТНО: правила Windows (CON, ADS, хвостовые точки)
применяем ВСЕГДА, даже на Linux — архив мог быть собран для переноса на Windows,
ОС получателя мы не знаем. Лучше отвергнуть переносимо-опасное имя, чем создать
дыру на чьей-то другой машине.
"""

import os
import posixpath
import unicodedata

from ..exceptions import UnsafeMember
from ..host import get_host


# спец-имена Windows-устройств (регистронезависимо, с расширением или без:
# "CON", "con.txt", "NUL.anything" — всё резервировано)
_WIN_RESERVED = frozenset([
    "CON", "PRN", "AUX", "NUL",
] + ["COM{0}".format(i) for i in range(1, 10)]
  + ["LPT{0}".format(i) for i in range(1, 10)])

# управляющие/направляющие символы, недопустимые в именах для записи.
# RTL/LTR-override и прочие bidi-обёртки маскируют расширение
# (invoice\u202Egnp.exe → выглядит как ...exe.png).
_BIDI_OVERRIDES = frozenset([
    "\u202A", "\u202B", "\u202C", "\u202D", "\u202E",   # LRE RLE PDF LRO RLO
    "\u2066", "\u2067", "\u2068", "\u2069",             # LRI RLI FSI PDI
    "\u200E", "\u200F",                                 # LRM RLM
])

# символы, запрещённые в именах файлов Windows (кроссформатно отвергаем)
_WIN_FORBIDDEN_CHARS = frozenset('<>:"|?*')


def _reject(member, reason, detail=""):
    raise UnsafeMember(member, reason, detail)


def normalize_unicode(name):
    """Привести имя к одному Unicode-профилю (NFC). Две «разные» строки NFC/NFD,
    указывающие на один файл, после этого совпадут — коллизию потом ловит
    вызывающий (сравнивая нормализованные имена набора)."""
    return unicodedata.normalize("NFC", name)


def scan_name(raw_name, policy):
    """Проверить СЫРОЕ имя члена и вернуть безопасное относительное имя для записи
    (POSIX-разделители, нормализованное). Любая опасность → UnsafeMember.

    Порядок проверок — от грубых к тонким; первое срабатывание отвергает.
    Ничего не пишет на ФС: чистая функция (кроме политики как конфигурации).
    """
    if raw_name is None or raw_name == "":
        _reject(raw_name, "empty", "empty member name")

    name = raw_name

    # 1) управляющие символы и bidi-override (RTL-маскировка расширения)
    for ch in name:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            _reject(raw_name, "control_char",
                    "control character U+{0:04X}".format(code))
        if ch in _BIDI_OVERRIDES:
            _reject(raw_name, "rtl_override",
                    "bidi override U+{0:04X} (disguises the extension)".format(code))

    # 2) NTFS ADS: двоеточие вне позиции драйва — поток данных file.txt:hidden:$DATA
    if ":" in name:
        _reject(raw_name, "ntfs_ads", "colon (NTFS alternate data stream)")

    # 3) запрещённые Windows-символы (кроссформатно)
    for ch in name:
        if ch in _WIN_FORBIDDEN_CHARS:
            _reject(raw_name, "forbidden_char",
                    "character {0!r} is not allowed in file names".format(ch))

    # 4) абсолютные / drive / UNC / drive-relative
    #    приводим бэкслеши к слешам для единообразной проверки
    unified = name.replace("\\", "/")
    if unified.startswith("/"):
        _reject(raw_name, "absolute", "absolute path")
    if unified.startswith("//"):
        _reject(raw_name, "unc", "UNC path")
    # C:\ , C:foo — второй символ двоеточие у буквы диска. (Двоеточие мы уже
    # отвергли в п.2, но оставляем явную ветку на случай смягчения политики ADS.)
    if len(unified) >= 2 and unified[1] == ":" and unified[0].isalpha():
        _reject(raw_name, "drive", "path with a drive letter")

    # 5) нормализация Unicode ДО разбора компонентов (чтобы .. в экзотической форме
    #    не проскочил)
    name = normalize_unicode(unified)

    # 6) покомпонентный разбор: traversal и спец-имена
    parts = []
    for part in name.split("/"):
        if part == "" or part == ".":
            continue                     # пустые сегменты и «текущая» — выкидываем
        if part == "..":
            _reject(raw_name, "traversal", "'..' component in path")

        # хвостовые точки/пробелы: Windows их молча срезает, поэтому "evil..." и
        # "evil", "a " и "a" схлопнутся на диске в одно имя — поверхность подмены.
        # Отвергаем ЛЮБОЙ компонент, чей хвост меняется от rstrip (не только
        # состоящий целиком из точек/пробелов).
        stripped = part.rstrip(" .")
        if stripped != part:
            _reject(raw_name, "dots_spaces",
                    "trailing dots or spaces in component {0!r} "
                    "(Windows strips them, names would collide)".format(part))
        if stripped == "":
            _reject(raw_name, "dots_spaces",
                    "component consists of dots or spaces only")

        # спец-имя устройства (по basename без расширения, регистронезависимо)
        base = stripped.split(".")[0].upper()
        if base in _WIN_RESERVED:
            _reject(raw_name, "reserved_name",
                    "reserved device name {0!r}".format(base))

        parts.append(part)

    if not parts:
        _reject(raw_name, "empty_after_norm",
                "nothing left of the path after normalization")

    safe = posixpath.join(*parts)

    # 7) финальная страховка: нормализованный относительный путь не должен выходить
    #    вверх (posixpath.normpath схлопывает и покажет ../, если проскочило)
    collapsed = posixpath.normpath(safe)
    if collapsed.startswith("..") or collapsed.startswith("/"):
        _reject(raw_name, "traversal", "path escapes the target after normalization")

    return collapsed


def resolve_within(target_dir, safe_relname, host=None):
    """Финальная проверка против реальной цели: вычислить полный путь
    записи и убедиться, что он строго внутри target_dir. Реальная проверка (не
    строковый префикс) — ловит симлинк-звенья каталога, резолвящиеся наружу.

    Реальный путь раскрывает дверь хоста. Зовётся в момент записи, не при разборе.
    Возвращает абсолютный безопасный путь назначения.
    """
    if host is None:
        host = get_host()
    target_real = host.real_path(target_dir)
    dest = os.path.join(target_real, safe_relname)
    dest_real = host.real_path(dest)

    # dest_real обязан быть либо самим target_real, либо лежать под ним со
    # разделителем (не префиксным совпадением: /target-evil против /target)
    if dest_real != target_real and not dest_real.startswith(
            target_real + os.sep):
        _reject(safe_relname, "escape_realpath",
                "resolved path {0!r} is outside the target directory".format(dest_real))
    return dest_real
