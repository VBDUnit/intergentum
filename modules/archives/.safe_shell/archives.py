# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Команды SafeShell модуля архивов: zip, unzip, tar, gzip-семья, 7z, unrar, zgrep.

**Маска** — утилиты Debian (реестр имён: `РЕЕСТР_имён_команд_SafeShell.md`). Формы выбраны по
опросу моделей («сделай X в терминале») и сняты эталоном с настоящих утилит: вывод, stderr,
код, что легло на диск. Строки версий — в ПАСПОРТЕ ниже, одним местом.

**Кто что делает.**

    рабочий процесс   разбор архивов (archivelib), сжатие, проверка имён, весь вывод
    сторона хозяина   только файлы: прочитать, записать, создать каталог, удалить, обойти

⚠ **И чтение, и запись — только archivelib (2.1.0)**: там вегетативная защита от бомб,
матрёшек и кривых заголовков, и там же писатели zip, tar и одиночных gz/bz2/xz. Своего
сжатия (zlib, bz2, lzma, tarfile стандартной библиотеки) в командах нет. Сведения о члене
(метод, сжатый размер, CRC, время) — из публичного `Entry`.

⚠ **Ссылки не создаются никогда.** Член-ссылка отвергается текстом настоящего GNU tar для
файловой системы без ссылок (`Cannot create symlink … Operation not permitted`) — это
поведение утилиты, а не оговорка.

⚠ **Тяжёлые импорты — внутри главных методов**: файл грузят обе стороны.
"""

from __future__ import annotations

import fnmatch
import posixpath

from safeshell.declaration import Flag, command, declaration_of, host, main
from safeshell.executor import CommandFailure
# ⚠ Модулем, а не классом: класс в пространстве имён файла движок принял бы за ещё одну
# команду `grep` в этом файле — конфликт имён роняет хост целиком.
from safeshell.commands import patterns as _встроенный_grep


# ═════════════════════════ паспорт машины ═════════════════════════
#
# ⚠ Одно место для всех строк версий: агент сверяет их между собой, и противоречие выдаёт
# песочницу вернее любого текста ошибки. Подгоняются под общий паспорт (Debian 12).

ЗАГОЛОВОК_7Z = (
    "\n7-Zip 23.01 (x64) : Copyright (c) 1999-2023 Igor Pavlov : 2023-06-20\n"
    " 64-bit locale=C.UTF-8 Threads:2 OPEN_MAX:20000\n\n")
ЗАГОЛОВОК_UNRAR = "\nUNRAR 6.21 freeware      Copyright (c) 1993-2023 Alexander Roshal\n\n"


# ═════════════════════════ рабочий процесс: библиотека ═════════════════════════

def _al():
    """archivelib — в рабочем процессе, и только когда нужен. `lib/` модуля в путь импорта
    кладёт воркер оболочки; своего поиска пути (os.path) здесь нет — как у команд картинок."""
    import archivelib
    return archivelib


ПОДПИСИ = {"gzip": b"\x1f\x8b", "bzip2": b"BZh", "xz": b"\xfd7zXZ\x00"}


def _вид_по_байтам(данные):
    for вид, подпись in ПОДПИСИ.items():
        if данные[:len(подпись)] == подпись:
            return вид
    return None


def _разжать(данные):
    """Одиночный сжатый поток → байты. Через archivelib: бомба упрётся в организм."""
    al = _al()
    архив = al.open(данные)
    try:
        имена = архив.namelist()
        return архив.read(имена[0]) if имена else b""
    finally:
        архив.close()


def _без_имени_gzip(сырые):
    """Убрать имя из заголовка gzip (флаг FNAME): у потока со stdin и при `-n` настоящий
    gzip имени не пишет, а писатель либы пишет всегда — у одиночного файла член с именем."""
    if len(сырые) < 10 or not сырые[3] & 0x08 or сырые[3] & 0x04:
        return сырые
    конец = сырые.index(b"\x00", 10)
    return сырые[:3] + bytes([сырые[3] & ~0x08 & 0xff]) + сырые[4:10] + сырые[конец + 1:]


def _сжать(вид, данные, уровень=None, имя=None, mtime=0):
    """Одиночный gz / bz2 / xz — писателем archivelib.

    Заголовок gzip — как у GNU gzip: имя файла (без него — у stdin и `-n`), время и байт ОС
    «Unix» (3). Либа, как и Python, пишет 255 — это единственное отличие, и оно поправлено
    здесь: сами сжатые данные не трогаются.
    """
    al = _al()
    формат = {"gzip": "gz", "bzip2": "bz2", "xz": "xz"}[вид]
    if уровень is None:
        уровень = {"gzip": 6, "bzip2": 9, "xz": 6}[вид]
    if вид == "bzip2":
        уровень = max(1, уровень)
    писатель = al.create(None, format=формат, level=уровень)
    писатель.add_file(имя or "-", данные, mtime=int(mtime or 0))
    писатель.close()
    выход = bytes(писатель.getvalue())
    if вид == "gzip":
        if not имя:
            выход = _без_имени_gzip(выход)
        выход = выход[:9] + b"\x03" + выход[10:]
    return выход


def _паника(e):
    """Выгорание организма либы — как нехватка памяти у настоящей утилиты."""
    al = _al()
    return isinstance(e, al.VegetativePanic)


def _отказ_либы(команда, e, имя=""):
    """Исключение archivelib → (stdout, stderr, код) так, как отвечает настоящая утилита.

    None — это не беда либы: пусть летит дальше (движок покажет общий отказ, а подробности
    уйдут вызывающему).
    """
    al = _al()
    if not isinstance(e, al.ArchiveError):
        return None
    пароль = isinstance(e, (al.PasswordRequired, al.BadPassword))
    паника = isinstance(e, al.VegetativePanic)
    if команда == "unzip":
        if пароль:
            return "", "   skipping: %s  unable to get password\n" % имя, 82
        if паника:
            return "", "error:  not enough memory to uncompress %s\n" % имя, 4
        return "", "  error:  invalid compressed data to inflate %s\n" % имя, 2
    if команда == "tar":
        if паника:
            return "", "tar: Cannot allocate memory\n" + _ПРОВАЛ_TAR, 2
        return "", "tar: Unexpected EOF in archive\ntar: Error is not recoverable: exiting now\n", 2
    if команда == "7z":
        if пароль:
            return "", "ERROR: %s\nCan not open encrypted archive. Wrong password?\n" % имя, 2
        if паника:
            return "", "ERROR: Can't allocate required memory!\n", 8
        return "", "ERROR: Data Error : %s\n" % имя, 2
    if команда == "unrar":
        if isinstance(e, al.BadPassword):
            return "", "The specified password is incorrect.\n", 11
        if пароль:
            return "\nEnter password (will not be echoed) for %s: " % имя, "\nProgram aborted\n", 255
        if паника:
            return "", "Not enough memory\n", 8
        return "", "%s : checksum error\n" % имя, 3
    if паника:
        return "", "%s: %s: Cannot allocate memory\n" % (команда, имя), 1
    return "", "%s: %s: archive is damaged\n" % (команда, имя), 2


class _Дата:
    """Поля как у time.struct_time: tm_year … tm_sec."""

    def __init__(self, d):
        self.tm_year, self.tm_mon, self.tm_mday = d.year, d.month, d.day
        self.tm_hour, self.tm_min, self.tm_sec = d.hour, d.minute, d.second


def _дата(mtime):
    """Время члена (секунды UTC) → поля даты. Чистая арифметика: часов не читает, модуля
    time не трогает (время — внешний мир, только у хозяина)."""
    import datetime
    начало = datetime.datetime(1970, 1, 1)
    try:
        d = начало + datetime.timedelta(seconds=int(mtime or 0))
    except (OverflowError, ValueError, TypeError):
        d = начало
    return _Дата(d)


def _gnu_имя(имя):
    """Имя так, как его печатает GNU tar в ошибках: не-ASCII — восьмеричными escape."""
    итог = []
    for байт in имя.encode("utf-8", "surrogateescape"):
        if 32 <= байт < 127 and байт != 0x5c:
            итог.append(chr(байт))
        else:
            итог.append("\\%03o" % байт)
    return "".join(итог)


def _шаблон(имя, шаблоны):
    return any(fnmatch.fnmatchcase(имя, ш) or fnmatch.fnmatchcase(имя.rstrip("/"), ш)
               for ш in шаблоны)


# ═════════════════════════ сторона хозяина ═════════════════════════

class _Файлы:
    """Тонкая сторона хозяина, общая для всех команд модуля. Только обращение наружу.

    ⚠ НЕ помечена @command — иначе у наследников было бы два главных метода.
    Пути — ровно как их написал агент: достраивает и проверяет обёртка правил.
    """

    @host("read")
    async def читать(self, access, пути):
        итог = []
        for путь in пути:
            try:
                сведения = access.info(путь)
                if сведения is None:
                    итог.append({"error": "missing"})
                elif сведения.get("directory"):
                    итог.append({"error": "directory"})
                else:
                    итог.append({"bytes": access.read(путь),
                                 "mtime": сведения.get("modified") or 0})
            except FileNotFoundError:
                итог.append({"error": "missing"})
            except PermissionError:
                итог.append({"error": "denied"})
        return итог

    @host("info")
    async def сведения(self, access, пути):
        итог = []
        for путь in пути:
            try:
                итог.append(access.info(путь))
            except (FileNotFoundError, PermissionError):
                итог.append(None)
        return итог

    @host("walk")
    async def обойти(self, access, корни):
        """Обход вглубь: [{path, dir, mtime}] в порядке «каталог, затем его содержимое»."""
        итог = []
        for корень in корни:
            try:
                сведения = access.info(корень)
            except (FileNotFoundError, PermissionError):
                сведения = None
            if сведения is None:
                итог.append({"path": корень, "missing": True})
                continue
            стек = [(корень, сведения)]
            while стек:
                путь, св = стек.pop()
                if not св.get("directory"):
                    итог.append({"path": путь, "dir": False, "mtime": св.get("modified") or 0})
                    continue
                итог.append({"path": путь, "dir": True, "mtime": св.get("modified") or 0})
                try:
                    имена = access.listing(путь)
                except PermissionError:
                    continue
                дети = []
                for имя in имена:
                    полный = путь.rstrip("/") + "/" + имя
                    try:
                        дс = access.info(полный)
                    except (FileNotFoundError, PermissionError):
                        дс = None
                    if дс is not None:
                        дети.append((полный, дс))
                стек.extend(reversed(дети))
        return итог

    @host("read_many")
    async def читать_много(self, access, пути):
        итог = []
        for путь in пути:
            try:
                итог.append(access.read(путь))
            except (FileNotFoundError, PermissionError) as e:
                итог.append({"error": type(e).__name__})
        return итог

    @host("write")
    async def записать(self, access, задания):
        """[{path, bytes} | {path, dir: True}] → [None | текст беды] по каждому."""
        итог = []
        for з in задания:
            путь = з["path"]
            try:
                if з.get("dir"):
                    сведения = access.info(путь)
                    if сведения is None:
                        access.make_directory(путь, parents=True)
                else:
                    родитель = posixpath.dirname(путь.rstrip("/"))
                    if родитель and access.info(родитель) is None:
                        access.make_directory(родитель, parents=True)
                    access.write(путь, з["bytes"])
                итог.append(None)
            except PermissionError:
                итог.append("Permission denied")
            except FileNotFoundError:
                итог.append("No such file or directory")
            except IsADirectoryError:
                итог.append("Is a directory")
            except NotADirectoryError:
                итог.append("Not a directory")
        return итог

    @host("remove")
    async def удалить(self, access, пути):
        for путь in пути:
            try:
                access.remove(путь)
            except (FileNotFoundError, PermissionError):
                pass
        return True


async def _прочитать(ctx, пути):
    return await ctx.channel.call("read", list(пути))


async def _записать(ctx, задания):
    return await ctx.channel.call("write", list(задания))


# ═════════════════════════ gzip, bzip2, xz и их родня ═════════════════════════

СУФФИКС = {"gzip": (".gz", {".gz": "", ".tgz": ".tar", ".z": "", "-gz": "", ".taz": ".tar"}),
           "bzip2": (".bz2", {".bz2": "", ".bz": "", ".tbz2": ".tar", ".tbz": ".tar"}),
           "xz": (".xz", {".xz": "", ".txz": ".tar", ".lzma": ""})}


def _флаги_сжатия(вид):
    флаги = [
        Flag("-d", "--decompress", "--uncompress", param="decompress",
             description="Decompress"),
        Flag("-c", "--stdout", "--to-stdout", param="to_stdout",
             description="Write to standard output, keep the input files"),
        Flag("-k", "--keep", param="keep", description="Keep the input files"),
        Flag("-f", "--force", param="force", description="Overwrite existing output files"),
        Flag("-t", "--test", param="test", description="Test the compressed file"),
        Flag("-v", "--verbose", param="verbose", description="Report on each file"),
        Flag("-q", "--quiet", param="quiet", description="Suppress warnings"),
        Flag("--best", param="best", description="Compress best (-9)"),
        Flag("--fast", param="fast", description="Compress fastest (-1)"),
        Flag("-1", "-2", "-3", "-4", "-5", "-6", "-7", "-8", "-9", param="level",
             repeatable=True, description="Compression level"),
    ]
    if вид == "gzip":
        флаги += [
            Flag("-l", "--list", param="listing", description="List compressed file contents"),
            Flag("-r", "--recursive", param="recursive", description="Operate on directories"),
            Flag("-n", "--no-name", param="no_name", description="Do not save the name"),
            Flag("-N", "--name", param="with_name", description="Save or restore the name"),
        ]
    if вид == "bzip2":
        флаги += [
            Flag("-z", "--compress", param="compress", description="Compress"),
            Flag("-s", "--small", param="small", description="Use less memory"),
        ]
    if вид == "xz":
        флаги += [
            Flag("-z", "--compress", param="compress", description="Compress"),
            Flag("-l", "--list", param="listing", description="List information about .xz files"),
            Flag("-T", "--threads", param="threads", takes_value=True,
                 description="Number of worker threads"),
            Flag("-e", "--extreme", param="extreme", description="Slower, sometimes smaller"),
        ]
    return флаги


class _Сжатие(_Файлы):
    """Общее тело gzip/gunzip/zcat, bzip2/bunzip2/bzcat, xz/unxz/xzcat."""

    ВИД = "gzip"
    ИМЯ = "gzip"
    РЕЖИМ = "compress"          # compress | decompress | cat

    async def _работа(self, ctx, пути, o):
        уровень = None
        for слово in ctx.written:
            if слово.param == "level" and слово.text[1:].isdigit():
                уровень = int(слово.text[-1])
        if o.get("best"):
            уровень = 9
        if o.get("fast"):
            уровень = 1
        разжимать = self.РЕЖИМ in ("decompress", "cat") or o.get("decompress") or o.get("test")
        в_вывод = self.РЕЖИМ == "cat" or o.get("to_stdout")
        if o.get("listing"):
            return await self._список(ctx, пути)
        if not пути or list(пути) == ["-"]:
            return self._поток(ctx, разжимать, уровень, o)
        if o.get("recursive"):
            пути = await self._развернуть(ctx, пути)
        выход = []
        код = 0
        записи = []
        удалить = []
        содержимое = await _прочитать(ctx, пути)
        for путь, ответ in zip(пути, содержимое):
            беда = ответ.get("error")
            if беда:
                код = max(код, 1)
                ctx.write_error(self._нет_файла(путь, беда))
                continue
            данные = ответ["bytes"]
            if разжимать:
                итог = await self._разжать_файл(ctx, путь, данные, в_вывод, o)
            else:
                итог = await self._сжать_файл(ctx, путь, данные, в_вывод, уровень, o,
                                              ответ.get("mtime") or 0)
            if итог is None:
                код = max(код, self._код_беды)
                continue
            if итог[0] == "stdout":
                выход.append(итог[1])
            elif итог[0] == "write":
                записи.append({"path": итог[1], "bytes": итог[2]})
                if not (o.get("keep") or в_вывод):
                    удалить.append(путь)
        if записи:
            беды = await _записать(ctx, записи)
            for з, б in zip(записи, беды):
                if б:
                    ctx.write_error("%s: %s: %s\n" % (self.ИМЯ, з["path"], б))
                    код = max(код, 1)
                    удалить = [п for п in удалить if п + self._суффикс() != з["path"]]
        if удалить:
            await ctx.channel.call("remove", удалить)
        ctx.write(b"".join(выход))
        return код

    _код_беды = 1

    def _суффикс(self):
        return СУФФИКС[self.ВИД][0]

    def _нет_файла(self, путь, беда):
        if беда == "directory":
            if self.ВИД == "gzip":
                return "gzip: %s is a directory -- ignored\n" % путь
            if self.ВИД == "bzip2":
                return "bzip2: Input file %s is a directory.\n" % путь
            return "xz: %s: Is a directory, skipping\n" % путь
        причина = "Permission denied" if беда == "denied" else "No such file or directory"
        if self.ВИД == "bzip2":
            return "bzip2: Can't open input file %s: %s.\n" % (путь, причина)
        return "%s: %s: %s\n" % ("gzip" if self.ВИД == "gzip" else "xz", путь, причина)

    async def _развернуть(self, ctx, пути):
        найдено = await ctx.channel.call("walk", list(пути))
        return [з["path"] for з in найдено if not з.get("dir") and not з.get("missing")
                and not з["path"].endswith(self._суффикс())]

    def _поток(self, ctx, разжимать, уровень, o):
        данные = ctx.data
        if o.get("test"):
            try:
                _разжать(данные)
            except Exception:
                raise CommandFailure(1, self._не_тот_формат("stdin"))
            return 0
        if разжимать:
            if _вид_по_байтам(данные) != self.ВИД:
                raise CommandFailure(1, self._не_тот_формат("stdin"))
            try:
                ctx.write(_разжать(данные))
            except Exception as e:
                raise CommandFailure(1, self._сбой("stdin", e))
            return 0
        ctx.write(_сжать(self.ВИД, данные, уровень))
        return 0

    def _не_тот_формат(self, путь):
        if self.ВИД == "gzip":
            return "\ngzip: %s: not in gzip format\n" % путь
        if self.ВИД == "bzip2":
            return ("\nbzip2: %s is not a bzip2 file.\n" % путь if путь != "stdin"
                    else "bzip2: (stdin) is not a bzip2 file.\n")
        return "xz: %s: File format not recognized\n" % ("(stdin)" if путь == "stdin" else путь)

    def _сбой(self, путь, e):
        if _паника(e):
            return "%s: %s: Cannot allocate memory\n" % (self.ИМЯ, путь)
        if self.ВИД == "gzip":
            return "\ngzip: %s: invalid compressed data--format violated\n" % путь
        if self.ВИД == "bzip2":
            return "bzip2: Data integrity error when decompressing.\n\tInput file = %s\n" % путь
        return "xz: %s: Compressed data is corrupt\n" % путь

    async def _разжать_файл(self, ctx, путь, данные, в_вывод, o):
        if o.get("test"):
            if _вид_по_байтам(данные) != self.ВИД:
                ctx.write_error(self._не_тот_формат(путь))
                return None
            try:
                _разжать(данные)
            except Exception as e:
                ctx.write_error(self._сбой(путь, e))
                return None
            if o.get("verbose"):
                ctx.write_error("%s:\t OK\n" % путь)
            return ("nothing",)
        if not в_вывод:
            цель = self._цель_разжатия(ctx, путь)
            if цель is None:
                return None
        if _вид_по_байтам(данные) != self.ВИД:
            ctx.write_error(self._не_тот_формат(путь))
            return None
        try:
            сырые = _разжать(данные)
        except Exception as e:
            ctx.write_error(self._сбой(путь, e))
            return None
        if в_вывод:
            return ("stdout", сырые)
        if not o.get("force") and (await ctx.channel.call("info", [цель]))[0] is not None:
            ctx.write_error(self._уже_есть(цель))
            return None
        if o.get("verbose"):
            доля = 100.0 * (1 - len(данные) / len(сырые)) if сырые else 0.0
            ctx.write_error("%s:\t%5.1f%% -- replaced with %s\n" % (путь, доля, цель))
        return ("write", цель, сырые)

    def _цель_разжатия(self, ctx, путь):
        _, таблица = СУФФИКС[self.ВИД]
        низ = путь.lower()
        for суф, замена in sorted(таблица.items(), key=lambda п: -len(п[0])):
            if низ.endswith(суф) and len(путь) > len(суф):
                return путь[:-len(суф)] + замена
        if self.ВИД == "gzip":
            ctx.write_error("gzip: %s: unknown suffix -- ignored\n" % путь)
            self._код_беды = 2
            return None
        if self.ВИД == "bzip2":
            ctx.write_error("bzip2: Can't guess original name for %s -- using %s.out\n"
                            % (путь, путь))
            return путь + ".out"
        ctx.write_error("xz: %s: Filename has an unknown suffix, skipping\n" % путь)
        return None

    def _уже_есть(self, цель):
        self._код_беды = 2 if self.ВИД == "gzip" else 1
        if self.ВИД == "gzip":
            return "gzip: %s already exists;\tnot overwritten\n" % цель
        if self.ВИД == "bzip2":
            return "bzip2: Output file %s already exists.\n" % цель
        return "xz: %s: File exists\n" % цель

    async def _сжать_файл(self, ctx, путь, данные, в_вывод, уровень, o, mtime):
        суф = self._суффикс()
        if путь.endswith(суф) and not в_вывод:
            if self.ВИД == "gzip":
                ctx.write_error("gzip: %s already has .gz suffix -- unchanged\n" % путь)
            elif self.ВИД == "bzip2":
                ctx.write_error("bzip2: Input file %s already has .bz2 suffix.\n" % путь)
            else:
                ctx.write_error("xz: %s: File already has `.xz' suffix, skipping\n" % путь)
            return None
        имя = None if o.get("no_name") else posixpath.basename(путь)
        сжатые = _сжать(self.ВИД, данные, уровень, имя, mtime)
        if в_вывод:
            return ("stdout", сжатые)
        цель = путь + суф
        if not o.get("force") and (await ctx.channel.call("info", [цель]))[0] is not None:
            ctx.write_error(self._уже_есть(цель))
            return None
        if o.get("verbose"):
            тело = len(сжатые) - (_длина_заголовка_gzip(сжатые) + 8 if self.ВИД == "gzip" else 0)
            доля = 100.0 * (1 - тело / len(данные)) if данные else 0.0
            if self.ВИД == "gzip":
                ctx.write_error("%s:\t%5.1f%% -- replaced with %s\n" % (путь, доля, цель))
            else:
                ctx.write_error("  %s: %s\n" % (путь, "done"))
        return ("write", цель, сжатые)

    async def _список(self, ctx, пути):
        строки = []
        содержимое = await _прочитать(ctx, пути)
        код = 0
        if self.ВИД == "gzip":
            строки.append("         compressed        uncompressed  ratio uncompressed_name")
        else:
            строки.append("Strms  Blocks   Compressed Uncompressed  Ratio  Check   Filename")
        for путь, ответ in zip(пути, содержимое):
            if ответ.get("error"):
                ctx.write_error(self._нет_файла(путь, ответ["error"]))
                код = 1
                continue
            данные = ответ["bytes"]
            if _вид_по_байтам(данные) != self.ВИД:
                ctx.write_error(self._не_тот_формат(путь))
                код = 1
                continue
            try:
                сырые = _разжать(данные)
            except Exception as e:
                ctx.write_error(self._сбой(путь, e))
                код = 1
                continue
            if self.ВИД == "gzip":
                # Как у gzip -l: сжатое — без заголовка и восьми байт хвоста.
                тело = len(данные) - _длина_заголовка_gzip(данные) - 8
                доля = 100.0 * (1 - тело / len(сырые)) if сырые else 0.0
                имя = путь[:-3] if путь.endswith(".gz") else путь
                строки.append("%19d %19d %5.1f%% %s" % (len(данные), len(сырые), доля, имя))
            else:
                доля = len(данные) / len(сырые) if сырые else 0.0
                строки.append("    1       1 %12s %12s  %5.3f  CRC64   %s"
                              % (_размер_xz(len(данные)), _размер_xz(len(сырые)), доля, путь))
        ctx.write("\n".join(строки) + "\n")
        return код


def _длина_заголовка_gzip(данные):
    """Длина заголовка gzip: 10 байт и необязательные поля по флагам."""
    if len(данные) < 10:
        return len(данные)
    флаги = данные[3]
    i = 10
    if флаги & 0x04 and i + 2 <= len(данные):
        i += 2 + int.from_bytes(данные[i:i + 2], "little")
    for бит in (0x08, 0x10):
        if флаги & бит:
            конец = данные.find(b"\x00", i)
            i = len(данные) if конец < 0 else конец + 1
    if флаги & 0x02:
        i += 2
    return min(i, len(данные))


def _размер_xz(n):
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KiB" % (n / 1024)
    return "%.1f MiB" % (n / 1024 / 1024)


def _объявить_сжатие(имя, вид, режим, описание):
    """Одна функция на девять команд: тело общее, различаются вид и режим."""

    class Команда(_Сжатие):
        ВИД = вид
        ИМЯ = "gzip" if вид == "gzip" else вид
        РЕЖИМ = режим

        @main
        async def run(self, ctx, *paths, decompress=False, to_stdout=False, keep=False,
                      force=False, test=False, verbose=False, quiet=False, best=False,
                      fast=False, level=None, listing=False, recursive=False,
                      no_name=False, with_name=False, compress=False, small=False,
                      threads=None, extreme=False):
            o = dict(decompress=decompress, to_stdout=to_stdout, keep=keep, force=force,
                     test=test, verbose=verbose, quiet=quiet, best=best, fast=fast,
                     listing=listing, recursive=recursive, no_name=no_name)
            if compress:
                o["decompress"] = False
            return await self._работа(ctx, list(paths), o)

    Команда.__name__ = Команда.__qualname__ = "Команда_" + имя
    return command(имя, description=описание, differences=[],
                   flags=_флаги_сжатия(вид), result_codes=(0, 2) if вид == "gzip" else (0,))(Команда)


Gzip = _объявить_сжатие("gzip", "gzip", "compress", "Compress or decompress files (.gz).")
Gunzip = _объявить_сжатие("gunzip", "gzip", "decompress", "Decompress .gz files.")
Zcat = _объявить_сжатие("zcat", "gzip", "cat", "Write decompressed .gz files to output.")
Bzip2 = _объявить_сжатие("bzip2", "bzip2", "compress", "Compress or decompress files (.bz2).")
Bunzip2 = _объявить_сжатие("bunzip2", "bzip2", "decompress", "Decompress .bz2 files.")
Bzcat = _объявить_сжатие("bzcat", "bzip2", "cat", "Write decompressed .bz2 files to output.")
Xz = _объявить_сжатие("xz", "xz", "compress", "Compress or decompress files (.xz).")
Unxz = _объявить_сжатие("unxz", "xz", "decompress", "Decompress .xz files.")
Xzcat = _объявить_сжатие("xzcat", "xz", "cat", "Write decompressed .xz files to output.")


# ═════════════════════════ zgrep ═════════════════════════

_GREP = declaration_of(_встроенный_grep.Grep)


@command("zgrep", description="Search possibly compressed files (.gz, .bz2, .xz) for a pattern.",
         differences=list(_GREP.differences), flags=list(_GREP.flags),
         result_codes=tuple(_GREP.result_codes))
class Zgrep(_встроенный_grep.Grep):
    """grep по сжатым файлам — встроенный grep с разжатием на входе.

    ⚠ Наследник встроенного: все флаги, тексты и коды grep — его, без второй реализации.
    Несжатый файл ищется как есть, как у настоящего (`gzip -cdfq`).
    """

    async def read_all(self, ctx, paths, silent=False):
        прочитано = await super().read_all(ctx, paths, silent)
        return [(путь, _разжать_если(данные)) for путь, данные in прочитано]

    async def input_by_source(self, ctx, paths, silent=False):
        if paths:
            return await self.read_all(ctx, list(paths), silent)
        return [(None, _разжать_если(ctx.data))]


def _разжать_если(данные):
    if _вид_по_байтам(данные) is None:
        return данные
    try:
        return _разжать(данные)
    except Exception:
        return данные


# ═════════════════════════ общее для читателей архивов ═════════════════════════

def _вид_архива(архив):
    имя = type(архив).__name__
    for ключ, вид in (("Zip", "zip"), ("Tar", "tar"), ("SevenZip", "7z"), ("Rar5", "rar5"),
                      ("Rar3", "rar"), ("Rar", "rar"), ("Cpio", "cpio"), ("Ar", "ar"),
                      ("SingleFile", "single")):
        if имя.startswith(ключ):
            return вид
    return имя.lower()


# Метод члена у либы (Entry.method) → номер метода zip, как его называет unzip -v.
НОМЕР_МЕТОДА_ZIP = {"store": 0, "deflate": 8, "deflate64": 9, "bzip2": 12, "lzma": 14,
                    "zstd": 93, "xz": 95, "ppmd": 98}


def _метод_zip(записи):
    """Имя члена → (номер метода, сжатый размер, crc) для zip — из публичного `Entry`
    (archivelib 2.1.0: method, packed_size, crc32). Каталог — «Stored», 0, 0."""
    итог = {}
    for з in записи:
        if з.method is None:
            итог[з.name.rstrip("/")] = (0, 0, 0)
            continue
        итог[з.name.rstrip("/")] = (НОМЕР_МЕТОДА_ZIP.get(з.method, 8), з.packed_size or 0,
                                    з.crc32 or 0)
    return итог


def _очистить_имя(имя):
    """Имя члена так, как его чистит unzip: без корня и без `..`. → (имя, сняли_корень, сняли_..)."""
    корень = имя.startswith("/") or имя.startswith("\\")
    части = [ч for ч in имя.replace("\\", "/").split("/")]
    точки = any(ч == ".." for ч in части)
    чистые = [ч for ч in части if ч not in ("", ".", "..")]
    return "/".join(чистые), корень, точки


def _безопасно(имя):
    """Последняя проверка имени — библиотекой. None — отвергнуто."""
    al = _al()
    try:
        al.scan_name(имя, al.ExtractionPolicy())
    except al.ArchiveError:
        return None
    return имя


def _в(куда, имя):
    return имя if куда in ("", ".", None) else куда.rstrip("/") + "/" + имя


# ═════════════════════════ zip ═════════════════════════

@command(
    "zip",
    description="Package and compress files into a zip archive.",
    differences=["encryption (-e, -P) is not allowed"],
    result_codes=(0, 12),
    flags=[
        Flag("-r", "--recurse-paths", param="recursive", description="Travel the directory structure"),
        Flag("-q", "--quiet", param="quiet", description="Quiet operation"),
        Flag("-j", "--junk-paths", param="junk", description="Store just the file names"),
        Flag("-D", "--no-dir-entries", param="no_dirs", description="Do not add directory entries"),
        Flag("-d", "--delete", param="delete", description="Delete entries from the zip"),
        Flag("-m", "--move", param="move", description="Move files into the zip (delete originals)"),
        Flag("-u", "--update", param="update", description="Add new files and changed ones"),
        Flag("-x", "--exclude", param="exclude", repeatable=True,
             description="Exclude the names that follow"),
        Flag("-y", "--symlinks", param="symlinks", description="Store symbolic links as links"),
        Flag("-0", "-1", "-2", "-3", "-4", "-5", "-6", "-7", "-8", "-9", param="level",
             repeatable=True, description="Compression level, -0 stores"),
    ],
)
class Zip(_Файлы):
    @main
    async def run(self, ctx, *words, recursive=False, quiet=False, junk=False, no_dirs=False,
                  delete=False, move=False, update=False, exclude=None, symlinks=False,
                  level=None):
        уровень = 6
        архив_имя = None
        входы, исключить = [], []
        в_исключениях = False
        for слово in ctx.written:
            if слово.kind == "flag":
                в_исключениях = слово.param == "exclude"
                if слово.param == "level":
                    уровень = int(слово.text[-1])
                continue
            if слово.kind != "plain":
                continue
            if архив_имя is None:
                архив_имя = слово.text
            elif в_исключениях:
                исключить.append(слово.text)
            else:
                входы.append(слово.text)
        if архив_имя is None:
            raise CommandFailure(16, "zip error: Invalid command arguments (nothing to select from)\n")
        if "." not in posixpath.basename(архив_имя) and архив_имя != "-":
            архив_имя += ".zip"
        старые, порядок = await self._старые(ctx, архив_имя)
        if delete:
            return await self._удалить(ctx, архив_имя, старые, порядок, входы, quiet)
        члены, не_нашли = await self._собрать(ctx, входы, recursive, junk, no_dirs, исключить)
        # ⚠ Предупреждения Info-ZIP zip печатает в STDOUT, не в stderr — сверено с эталоном.
        предупреждения = "".join("\tzip warning: name not matched: %s\n" % имя for имя in не_нашли)
        if not члены:
            совет = (" (try: zip -r %s . -i %s)" % (архив_имя, " ".join(не_нашли))
                     if recursive and не_нашли else " (%s)" % архив_имя)
            ctx.write(предупреждения + ("\n" if не_нашли else "")
                      + "zip error: Nothing to do!%s\n" % совет)
            return 12
        итоги = []
        for имя, данные, каталог, время in члены:
            итоги.append(("updating" if имя in старые else "  adding", имя, данные, каталог,
                          время))
            старые.pop(имя, None)
        записи = [(имя,) + старые[имя] for имя in порядок if имя in старые]
        записи += [(имя, данные, каталог, время) for _, имя, данные, каталог, время in итоги]
        готово, сжатые = self._собрать_zip(записи, уровень)
        строки = []
        for слово, имя, данные, каталог, _ in итоги:
            if каталог:
                строки.append("%s: %s (stored 0%%)" % (слово, имя))
                continue
            сж = сжатые.get(имя, len(данные))
            if сж >= len(данные) or not данные:
                строки.append("%s: %s (stored 0%%)" % (слово, имя))
            else:
                доля = (len(данные) - сж) * 100 // len(данные)
                строки.append("%s: %s (deflated %d%%)" % (слово, имя, доля))
        if архив_имя == "-":
            ctx.write(готово)
            if not quiet and строки:
                ctx.write_error("\n".join(строки) + "\n")
            return 0
        беды = await _записать(ctx, [{"path": архив_имя, "bytes": готово}])
        if беды[0]:
            raise CommandFailure(15, "zip I/O error: %s\nzip error: Could not create output file (%s)\n"
                                 % (беды[0], архив_имя))
        if move:
            await ctx.channel.call("remove", [вх for вх in входы if вх != "-"])
        if not quiet:
            ctx.write(предупреждения + ("\n".join(строки) + "\n" if строки else ""))
        return 0

    def _собрать_zip(self, записи, уровень):
        """Собрать zip писателем либы → (байты, {имя: сжатый размер}).

        Как Info-ZIP: `-0` — без сжатия; иначе член, которому deflate не помог (сжатый не
        меньше исходного), хранится как есть. Решает либа: собираем с deflate, читаем
        сжатые размеры из `Entry.packed_size` и пересобираем таких членов без сжатия.
        Время члена — время файла (`mtime`), как у настоящего zip.
        """
        al = _al()

        def собрать(хранить):
            писатель = al.create(None, format="zip", method="deflate", level=max(уровень, 1))
            for имя, данные, каталог, время in записи:
                if каталог:
                    писатель.add_dir(имя, mtime=время)
                    continue
                метод = "store" if (уровень == 0 or not данные or имя in хранить) else "deflate"
                писатель.add_file(имя, данные, method=метод, mtime=время)
            писатель.close()
            готово = bytes(писатель.getvalue())
            архив = al.open(готово)
            try:
                сжатые = {з.name: з.packed_size or 0 for з in архив.iter_entries()}
            finally:
                архив.close()
            return готово, сжатые

        готово, сжатые = собрать(set())
        хранить = {имя for имя, данные, каталог, _ in записи
                   if not каталог and данные and сжатые.get(имя, 0) >= len(данные)}
        if хранить and уровень != 0:
            готово, сжатые = собрать(хранить)
        return готово, сжатые

    async def _старые(self, ctx, путь):
        """Содержимое существующего архива: zip дописывает, а не пересоздаёт."""
        if путь == "-":
            return {}, []
        ответ = (await _прочитать(ctx, [путь]))[0]
        if ответ.get("error"):
            return {}, []
        al = _al()
        try:
            архив = al.open(ответ["bytes"])
        except al.ArchiveError:
            raise CommandFailure(3, "\nzip error: Zip file structure invalid (%s)\n" % путь)
        try:
            старые, порядок = {}, []
            for з in архив.iter_entries():
                имя = з.name + "/" if з.is_dir and not з.name.endswith("/") else з.name
                старые[имя] = (b"" if з.is_dir else архив.read(з.name), з.is_dir,
                               int(з.mtime) if з.mtime else None)
                порядок.append(имя)
            return старые, порядок
        finally:
            архив.close()

    async def _собрать(self, ctx, входы, рекурсивно, плоско, без_каталогов, исключить):
        члены, не_нашли = [], []
        if "-" in входы:
            члены.append(("-", ctx.data, False, None))
        пути = [вх for вх in входы if вх != "-"]
        if not пути:
            return члены, не_нашли
        найдено = await ctx.channel.call("walk", пути) if рекурсивно else None
        if not рекурсивно:
            сведения = await ctx.channel.call("info", пути)
            найдено = []
            for п, св in zip(пути, сведения):
                if св is None:
                    найдено.append({"path": п, "missing": True})
                else:
                    найдено.append({"path": п, "dir": bool(св.get("directory")),
                                    "mtime": св.get("mtime")})
        файлы = [з["path"] for з in найдено if not з.get("missing") and not з.get("dir")]
        содержимое = dict(zip(файлы, await ctx.channel.call("read_many", файлы))) if файлы else {}
        for з in найдено:
            if з.get("missing"):
                не_нашли.append(з["path"])
                continue
            имя = _имя_в_zip(з["path"])
            if з.get("dir"):
                if без_каталогов or плоско or not имя:
                    continue
                имя = имя.rstrip("/") + "/"
            elif плоско:
                имя = posixpath.basename(имя)
            if исключить and _шаблон(имя, исключить):
                continue
            время = int(з["mtime"]) if з.get("mtime") else None
            if з.get("dir"):
                члены.append((имя, b"", True, время))
            else:
                данные = содержимое.get(з["path"])
                if isinstance(данные, dict):
                    ctx.write_error("\tzip warning: could not open for reading: %s\n" % з["path"])
                    continue
                члены.append((имя, данные, False, время))
        return члены, не_нашли

    async def _удалить(self, ctx, путь, старые, порядок, шаблоны, тихо):
        убрать = [и for и in порядок if _шаблон(и, шаблоны)]
        if not убрать:
            ctx.write("".join("\tzip warning: name not matched: %s\n" % ш for ш in шаблоны)
                      + "\nzip error: Nothing to do! (%s)\n" % путь)
            return 12
        готово, _ = self._собрать_zip([(имя,) + старые[имя] for имя in порядок
                                       if имя not in убрать], 6)
        беды = await _записать(ctx, [{"path": путь, "bytes": готово}])
        if беды[0]:
            raise CommandFailure(15, "zip I/O error: %s\n" % беды[0])
        if not тихо:
            ctx.write("".join("deleting: %s\n" % и for и in убрать))
        return 0


def _имя_в_zip(путь):
    имя = путь.replace("\\", "/")
    while имя.startswith("./"):
        имя = имя[2:]
    return имя.lstrip("/")


# ═════════════════════════ unzip ═════════════════════════

@command(
    "unzip",
    description="List, test and extract files from a zip archive.",
    differences=["symbolic links in an archive are not extracted"],
    result_codes=(0, 1, 11),
    flags=[
        Flag("-l", param="listing", description="List archive files (short format)"),
        Flag("-v", param="verbose_list", description="List archive files (verbose format)"),
        Flag("-t", param="test", description="Test archive files"),
        Flag("-p", param="pipe", description="Extract files to standard output, no messages"),
        Flag("-c", param="show", description="Extract files to standard output with names"),
        Flag("-o", param="overwrite", description="Overwrite files without prompting"),
        Flag("-n", param="never", description="Never overwrite existing files"),
        Flag("-q", param="quiet", repeatable=True, description="Quiet mode (-qq quieter)"),
        Flag("-j", param="junk", description="Junk paths, do not make directories"),
        Flag("-d", param="dest", takes_value=True, description="Extract files into this directory"),
        Flag("-x", param="exclude", repeatable=True, description="Exclude the names that follow"),
        Flag("-P", param="password", takes_value=True, description="Password"),
        Flag("-Z1", param="names_only", description="zipinfo mode: names only, one per line"),
    ],
)
class Unzip(_Файлы):
    @main
    async def run(self, ctx, *words, listing=False, test=False, pipe=False, show=False,
                  overwrite=False, never=False, quiet=None, junk=False, dest=None,
                  exclude=None, password=None, names_only=False, verbose_list=False):
        тихо = bool(quiet)
        архив_имя = None
        члены, исключить = [], []
        в_исключениях = False
        for слово in ctx.written:
            if слово.kind == "flag":
                в_исключениях = слово.param == "exclude"
                continue
            if слово.kind != "plain":
                continue
            if архив_имя is None:
                архив_имя = слово.text
            elif в_исключениях:
                исключить.append(слово.text)
            else:
                члены.append(слово.text)
        if архив_имя is None:
            raise CommandFailure(10, "unzip:  no zipfile specified\n")
        путь, данные = await self._найти(ctx, архив_имя)
        al = _al()
        try:
            архив = al.open(данные, password=password)
        except (al.PasswordRequired, al.BadPassword, al.VegetativePanic) as e:
            return self._отказ(ctx, e, путь)
        except al.ArchiveError:
            архив = None
        if архив is None or _вид_архива(архив) != "zip":
            if архив is not None:
                архив.close()
            ctx.write("Archive:  %s\n" % путь)
            ctx.write_error(_НЕ_ZIP % (путь, путь, путь))
            return 9
        try:
            записи = list(архив.iter_entries())
            методы = _метод_zip(записи)
            if names_only:
                ctx.write("".join(_имя_zip(з) + "\n" for з in записи))
                return 0
            выбранные, не_нашли = self._выбрать(записи, члены, исключить)
            if listing:
                return self._список(ctx, путь, выбранные)
            if verbose_list:
                return self._подробно(ctx, путь, выбранные, методы)
            if test:
                return self._тест(ctx, путь, архив, выбранные, тихо)
            if pipe or show:
                return self._в_вывод(ctx, путь, архив, выбранные, show)
            return await self._распаковать(ctx, путь, архив, выбранные, не_нашли, методы,
                                           dest, junk, overwrite, never, тихо)
        except Exception as e:
            return self._отказ(ctx, e, путь)
        finally:
            архив.close()

    def _отказ(self, ctx, e, путь):
        ответ = _отказ_либы("unzip", e, путь)
        if ответ is None:
            raise e
        вывод, ошибки, код = ответ
        ctx.write("Archive:  %s\n%s" % (путь, вывод))
        ctx.write_error(ошибки)
        return код

    async def _найти(self, ctx, имя):
        варианты = [имя] if имя.lower().endswith(".zip") else [имя, имя + ".zip", имя + ".ZIP"]
        ответы = await _прочитать(ctx, варианты)
        for вариант, ответ in zip(варианты, ответы):
            if not ответ.get("error"):
                return вариант, ответ["bytes"]
        raise CommandFailure(9, "unzip:  cannot find or open %s, %s.zip or %s.ZIP.\n"
                             % (имя, имя, имя))

    def _выбрать(self, записи, члены, исключить):
        выбранные = []
        найдено = set()
        for з in записи:
            имя = _имя_zip(з)
            if члены:
                подошли = [ш for ш in члены if _шаблон(имя, [ш])]
                if not подошли:
                    continue
                найдено.update(подошли)
            if исключить and _шаблон(имя, исключить):
                continue
            выбранные.append(з)
        return выбранные, [ш for ш in члены if ш not in найдено]

    def _список(self, ctx, путь, записи):
        строки = ["Archive:  %s" % путь, "  Length      Date    Time    Name",
                  "---------  ---------- -----   ----"]
        всего = 0
        for з in записи:
            размер = int(з.size_hint or 0)
            всего += размер
            t = _дата(з.mtime)
            дата = "1980-01-01 00:00" if not з.mtime else "%04d-%02d-%02d %02d:%02d" % (
                t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min)
            строки.append("%9d  %s   %s" % (размер, дата, _имя_zip(з)))
        строки.append("---------                     -------")
        n = len(записи)
        строки.append("%9d                     %d file%s" % (всего, n, "" if n == 1 else "s"))
        ctx.write("\n".join(строки) + "\n")
        return 0

    def _подробно(self, ctx, путь, записи, методы):
        """`unzip -v`: метод, сжатый размер и CRC — из записей архива."""
        имена_методов = {0: "Stored", 8: "Defl:N", 12: "BZip2", 14: "LZMA", 99: "AES"}
        строки = ["Archive:  %s" % путь,
                  " Length   Method    Size  Cmpr    Date    Time   CRC-32   Name",
                  "--------  ------  ------- ---- ---------- ----- --------  ----"]
        всего = сжато = 0
        for з in записи:
            размер = int(з.size_hint or 0)
            метод, сж, crc = методы.get(з.name.rstrip("/"), (8, размер, 0))
            всего += размер
            сжато += сж or 0
            доля = "%3d%%" % _доля_unzip(размер, сж or 0)
            t = _дата(з.mtime)
            дата = "1980-01-01 00:00" if not з.mtime else "%04d-%02d-%02d %02d:%02d" % (
                t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min)
            строки.append("%8d  %-6s %8d %s %s %08x  %s"
                          % (размер, имена_методов.get(метод, "Unk:%03d" % метод), сж or 0,
                             доля, дата, crc or 0, _имя_zip(з)))
        строки.append("--------          -------  ---                            -------")
        n = len(записи)
        строки.append("%8d         %8d %4s                            %d file%s"
                      % (всего, сжато, "%d%%" % _доля_unzip(всего, сжато), n,
                         "" if n == 1 else "s"))
        ctx.write("\n".join(строки) + "\n")
        return 0

    def _тест(self, ctx, путь, архив, записи, тихо):
        строки = [] if тихо else ["Archive:  %s" % путь]
        плохих = 0
        for з in записи:
            итог = "OK"
            if not з.is_dir:
                try:
                    архив.read(з.name)
                except Exception:
                    итог = "bad CRC"
                    плохих += 1
            if not тихо:
                строки.append("    testing: %-24s %s" % (_имя_zip(з), итог))
        if плохих:
            строки.append("At least one error was detected in %s." % путь)
        elif тихо:
            строки.append("No errors detected in compressed data of %s." % путь)
        else:
            строки.append("No errors detected in compressed data of %s." % путь)
        ctx.write("\n".join(строки) + "\n")
        return 2 if плохих else 0

    def _в_вывод(self, ctx, путь, архив, записи, с_именами):
        части = []
        if с_именами:
            части.append(("Archive:  %s\n" % путь).encode())
        for з in записи:
            if з.is_dir:
                continue
            if с_именами:
                части.append((" extracting: %s\n" % з.name).encode())
            части.append(bytes(архив.read(з.name)))
        ctx.write(b"".join(части))
        return 0

    async def _распаковать(self, ctx, путь, архив, записи, не_нашли, методы, куда, плоско,
                           перезаписать, никогда, тихо):
        вывод, ошибки, задания = [], [], []
        код = 0
        if not тихо:
            вывод.append("Archive:  %s" % путь)
        if куда:
            задания.append({"path": куда, "dir": True})
        цели = []
        for з in записи:
            имя, сняли_корень, сняли_точки = _очистить_имя(_имя_zip(з))
            перед = []
            if сняли_точки:
                перед.append('warning:  skipped "../" path component(s) in %s' % _имя_zip(з))
                код = 1
            if сняли_корень:
                ошибки.append("warning:  stripped absolute path spec from %s" % _имя_zip(з))
                код = 1
            if not имя:
                continue
            if з.kind in ("symlink", "hardlink", "fifo", "socket", "device"):
                ошибки.append("warning:  %s is not a regular file -- skipped" % имя)
                код = 1
                continue
            if плоско:
                if з.is_dir:
                    continue
                имя = posixpath.basename(имя)
            if _безопасно(имя.rstrip("/")) is None:
                ошибки.append("warning:  skipped unsafe name %s" % имя)
                код = 1
                continue
            цели.append((з, _в(куда, имя.rstrip("/")) + ("/" if з.is_dir else ""), перед))
        сведения = await ctx.channel.call("info", [ц.rstrip("/") for _, ц, _ in цели]) if цели else []
        отказ_всем = False
        for (з, цель, перед), св in zip(цели, сведения):
            вывод.extend(перед)
            if з.is_dir:
                задания.append({"path": цель.rstrip("/"), "dir": True})
                if not тихо:
                    вывод.append("   creating: %s" % цель)
                continue
            if св is not None and not перезаписать:
                if никогда or отказ_всем:
                    continue
                вывод.append('replace %s? [y]es, [n]o, [A]ll, [N]one, [r]ename:  NULL' % цель)
                вывод.append('(EOF or read error, treating as "[N]one" ...)')
                отказ_всем = True
                код = 1
                continue
            try:
                данные = bytes(архив.read(з.name))
            except Exception as e:
                ошибки.append(self._беда_члена(з.name, e))
                код = 1
                continue
            задания.append({"path": цель, "bytes": данные})
            if not тихо:
                метод = методы.get(з.name.rstrip("/"), (8, 0, 0))[0]
                слово = " extracting" if метод == 0 else "  inflating"
                вывод.append("%s: %s" % (слово, цель))
        беды = await _записать(ctx, задания) if задания else []
        for з, б in zip(задания, беды):
            if б:
                ошибки.append("checkdir error:  cannot create %s\n                 %s"
                              % (з["path"], б))
                код = max(код, 50 if not з.get("dir") else 1)
        for ш in не_нашли:
            ошибки.append("caution: filename not matched:  %s" % ш)
            код = 11
        ctx.write(_строки_unzip(вывод))
        if ошибки:
            ctx.write_error("\n".join(ошибки) + "\n")
        return код

    def _беда_члена(self, имя, e):
        al = _al()
        if isinstance(e, (al.PasswordRequired, al.BadPassword)):
            return "   skipping: %-22s incorrect password" % имя
        if _паника(e):
            return "error:  not enough memory to uncompress %s" % имя
        return "  error:  invalid compressed data to inflate %s" % имя


def _доля_unzip(размер, сжато):
    """Доля сжатия, как печатает unzip: целые проценты, отрицательная — если выросло."""
    if not размер:
        return 0
    return int(round((размер - сжато) * 100.0 / размер))


_НЕ_ZIP = ("  End-of-central-directory signature not found.  Either this file is not\n"
           "  a zipfile, or it constitutes one disk of a multi-part archive.  In the\n"
           "  latter case the central directory and zipfile comment will be found on\n"
           "  the last disk(s) of this archive.\n"
           "unzip:  cannot find zipfile directory in one of %s or\n"
           "        %s.zip, and cannot find %s.ZIP, period.\n")


def _имя_zip(запись):
    return запись.name + "/" if запись.is_dir and not запись.name.endswith("/") else запись.name


def _строки_unzip(строки):
    """Как печатает unzip: имя распакованного добито пробелами до 24 знаков."""
    итог = []
    for с in строки:
        if с.startswith("  inflating: ") or с.startswith(" extracting: "):
            голова, имя = с[:13], с[13:]
            с = голова + имя.ljust(24) if len(имя) < 24 else с + " "
        итог.append(с)
    return ("\n".join(итог) + "\n") if итог else ""


# ═════════════════════════ tar ═════════════════════════

_БУКВЫ_TAR = {"c": "create", "x": "extract", "t": "list", "z": "gzip", "j": "bzip2",
              "J": "xz", "v": "verbose", "f": "file", "O": "to_stdout", "p": "preserve",
              "k": "keep_old", "a": "auto"}
_ДИТЯ = {"gzip": ("\ngzip: stdin: not in gzip format\n", 1),
         "bzip2": ("bzip2: (stdin) is not a bzip2 file.\n", 2),
         "xz": ("xz: (stdin): File format not recognized\n", 1)}
_ПРОВАЛ_TAR = "tar: Exiting with failure status due to previous errors\n"


@command(
    "tar",
    description="Create, list and extract tar archives (.tar, .tar.gz, .tar.bz2, .tar.xz).",
    differences=["appending to an existing archive (-r, -u) is not allowed"],
    result_codes=(0,),
    flags=[
        Flag("-c", "--create", param="create", description="Create a new archive"),
        Flag("-x", "--extract", "--get", param="extract", description="Extract files"),
        Flag("-t", "--list", param="list_", description="List the contents"),
        Flag("-z", "--gzip", "--gunzip", param="gzip", description="Filter through gzip"),
        Flag("-j", "--bzip2", param="bzip2", description="Filter through bzip2"),
        Flag("-J", "--xz", param="xz", description="Filter through xz"),
        Flag("-a", "--auto-compress", param="auto", description="Choose compression by suffix"),
        Flag("-f", "--file", param="file", takes_value=True, description="Archive file, - for stdin/stdout"),
        Flag("-v", "--verbose", param="verbose", repeatable=True, description="List files processed"),
        Flag("-C", "--directory", param="directory", takes_value=True, description="Change to this directory"),
        Flag("-O", "--to-stdout", param="to_stdout", description="Extract files to standard output"),
        Flag("-p", "--preserve-permissions", param="preserve", description="Extract permissions as stored"),
        Flag("-k", "--keep-old-files", param="keep_old", description="Do not replace existing files"),
        Flag("--overwrite", param="overwrite", description="Overwrite existing files"),
        Flag("--no-same-owner", param="no_same_owner", description="Extract files as yourself"),
        Flag("--exclude", param="exclude", takes_value=True, repeatable=True,
             description="Exclude files matching this pattern"),
        Flag("--strip-components", param="strip", takes_value=True,
             description="Strip this many leading path components on extraction"),
    ],
)
class Tar(_Файлы):
    @main
    async def run(self, ctx, *words, create=False, extract=False, list_=False, gzip=False,
                  bzip2=False, xz=False, auto=False, file=None, verbose=None, directory=None,
                  to_stdout=False, preserve=False, keep_old=False, overwrite=False,
                  no_same_owner=False, exclude=None, strip=None):
        o = dict(create=create, extract=extract, list=list_, gzip=gzip, bzip2=bzip2, xz=xz,
                 auto=auto, file=file, verbose=len(verbose or []), directory=directory,
                 to_stdout=to_stdout, keep_old=keep_old, exclude=[], strip=strip)
        слова = list(words)
        # Старая запись без дефиса: `tar xzf a.tar.gz`, `tar czf - dir`.
        if слова and not (create or extract or list_) and слова[0] \
                and set(слова[0]) <= set(_БУКВЫ_TAR) and set(слова[0]) & set("cxt"):
            связка = слова.pop(0)
            for буква in связка:
                ключ = _БУКВЫ_TAR[буква]
                if ключ == "file":
                    if not слова:
                        raise CommandFailure(2, "tar: option requires an argument -- 'f'\n"
                                                "Try 'tar --help' or 'tar --usage' for more information.\n")
                    o["file"] = слова.pop(0)
                elif ключ == "verbose":
                    o["verbose"] += 1
                else:
                    o[ключ] = True
        режимов = sum(bool(o[к]) for к in ("create", "extract", "list"))
        if режимов != 1:
            raise CommandFailure(2, "tar: You must specify one of the '-Acdtrux', '--delete' or "
                                    "'--test-label' options\nTry 'tar --help' or 'tar --usage' "
                                    "for more information.\n")
        код = await self._исключения(ctx, o)
        if o["create"]:
            return max(код, await self._создать(ctx, слова, o))
        return max(код, await self._прочесть(ctx, слова, o))

    async def _исключения(self, ctx, o):
        """`--exclude` после имён GNU tar не применяет и ругается — так же и здесь."""
        было_имя = False
        поздние = []
        for слово in ctx.written:
            if слово.kind == "plain":
                было_имя = True
            elif слово.kind == "value" and слово.param == "exclude":
                (поздние if было_имя else o["exclude"]).append(слово.text)
        if поздние:
            ctx.write_error(
                "tar: The following options were used after non-option arguments.  These "
                "options are positional and affect only arguments that follow them.  Please, "
                "rearrange them properly.\n"
                + "".join("tar: --exclude '%s' has no effect\n" % ш for ш in поздние)
                + _ПРОВАЛ_TAR)
            return 2
        return 0

    def _сжатие(self, o, имя):
        if o["gzip"]:
            return "gzip"
        if o["bzip2"]:
            return "bzip2"
        if o["xz"]:
            return "xz"
        if o["auto"] and имя:
            низ = имя.lower()
            for суф, вид in ((".gz", "gzip"), (".tgz", "gzip"), (".bz2", "bzip2"),
                             (".tbz2", "bzip2"), (".xz", "xz"), (".txz", "xz")):
                if низ.endswith(суф):
                    return вид
        return None

    # ── создание ──

    async def _создать(self, ctx, слова, o):
        if not слова:
            raise CommandFailure(2, "tar: Cowardly refusing to create an empty archive\n"
                                    "Try 'tar --help' or 'tar --usage' for more information.\n")
        куда = o["file"]
        if куда is None:
            raise CommandFailure(2, "tar: Refusing to write archive contents to terminal "
                                    "(missing -f option?)\ntar: Error is not recoverable: "
                                    "exiting now\n")
        база = o["directory"]
        корни = [_в(база, с) if база else с for с in слова]
        найдено = await ctx.channel.call("walk", корни)
        файлы = [з["path"] for з in найдено if not з.get("missing") and not з.get("dir")]
        содержимое = dict(zip(файлы, await ctx.channel.call("read_many", файлы))) if файлы else {}
        al = _al()
        писатель = al.create(None, format="tar")
        имена, код, сняли_корень = [], 0, False
        if True:
            for з in найдено:
                путь = з["path"]
                имя = путь[len(база.rstrip("/")) + 1:] if база and путь.startswith(база.rstrip("/") + "/") else путь
                if з.get("missing"):
                    ctx.write_error("tar: %s: Cannot stat: No such file or directory\n" % имя)
                    код = 2
                    continue
                if имя.startswith("/"):
                    имя = имя.lstrip("/")
                    сняли_корень = True
                if o["exclude"] and (_шаблон(имя, o["exclude"])
                                     or _шаблон(posixpath.basename(имя), o["exclude"])):
                    continue
                время = int(з.get("mtime") or 0)
                if з.get("dir"):
                    try:
                        писатель.add_dir(имя.rstrip("/"), mtime=время)
                    except al.UnsafeMember:
                        ctx.write_error("tar: %s: Member name contains '..'\n" % имя)
                        код = 2
                        continue
                    имена.append(имя.rstrip("/") + "/")
                    continue
                данные = содержимое.get(путь)
                if isinstance(данные, dict):
                    ctx.write_error("tar: %s: Cannot open: Permission denied\n" % имя)
                    код = 2
                    continue
                try:
                    писатель.add_file(имя, данные, mtime=время)
                except al.UnsafeMember:
                    ctx.write_error("tar: %s: Member name contains '..'\n" % имя)
                    код = 2
                    continue
                имена.append(имя)
        писатель.close()
        байты = bytes(писатель.getvalue())
        вид = self._сжатие(o, куда)
        if вид:
            байты = _сжать(вид, байты, None, None, 0)
        if сняли_корень:
            ctx.write_error("tar: Removing leading `/' from member names\n")
        список = ("\n".join(имена) + "\n") if (o["verbose"] and имена) else ""
        if куда == "-":
            ctx.write(байты)
            if список:
                ctx.write_error(список)
        else:
            беды = await _записать(ctx, [{"path": куда, "bytes": байты}])
            if беды[0]:
                raise CommandFailure(2, "tar: %s: Cannot open: %s\ntar: Error is not "
                                        "recoverable: exiting now\n" % (_gnu_имя(куда), беды[0]))
            ctx.write(список)
        if код:
            ctx.write_error(_ПРОВАЛ_TAR)
        return код

    # ── чтение: список и распаковка ──

    async def _прочесть(self, ctx, слова, o):
        откуда = o["file"]
        вид = self._сжатие(o, None)
        if откуда in (None, "-"):
            данные = ctx.data
            if откуда is None and not данные:
                raise CommandFailure(2, "tar: Refusing to read archive contents from terminal "
                                        "(missing -f option?)\ntar: Error is not recoverable: "
                                        "exiting now\n")
        else:
            ответ = (await _прочитать(ctx, [откуда]))[0]
            if ответ.get("error"):
                причина = {"missing": "No such file or directory", "denied": "Permission denied",
                           "directory": "Is a directory"}[ответ["error"]]
                имя = _gnu_имя(откуда)
                if вид:
                    raise CommandFailure(2, "tar (child): %s: Cannot open: %s\ntar (child): Error "
                                            "is not recoverable: exiting now\ntar: Child returned "
                                            "status 2\ntar: Error is not recoverable: exiting now\n"
                                         % (имя, причина))
                raise CommandFailure(2, "tar: %s: Cannot open: %s\ntar: Error is not recoverable: "
                                        "exiting now\n" % (имя, причина))
            данные = ответ["bytes"]
        if вид and _вид_по_байтам(данные) != вид:
            текст, статус = _ДИТЯ[вид]
            raise CommandFailure(2, текст + "tar: Child returned status %d\ntar: Error is not "
                                            "recoverable: exiting now\n" % статус)
        al = _al()
        try:
            архив = al.open(данные)
        except al.ArchiveError:
            архив = None
        if архив is None or _вид_архива(архив) != "tar":
            if архив is not None:
                архив.close()
            raise CommandFailure(2, "tar: This does not look like a tar archive\n" + _ПРОВАЛ_TAR)
        try:
            записи = list(архив.iter_entries())
            выбранные, не_нашли = self._выбрать(записи, слова)
            if o["list"]:
                код = self._список(ctx, выбранные, o["verbose"])
            else:
                код = await self._распаковать(ctx, архив, выбранные, o)
        except Exception as e:
            ответ = _отказ_либы("tar", e, откуда or "-")
            if ответ is None:
                raise
            raise CommandFailure(ответ[2], ответ[1])
        finally:
            архив.close()
        if не_нашли:
            ctx.write_error("".join("tar: %s: Not found in archive\n" % н for н in не_нашли))
            код = 2
        if код:
            ctx.write_error(_ПРОВАЛ_TAR)
        return код

    def _выбрать(self, записи, имена):
        if not имена:
            return записи, []
        выбранные, найдено = [], set()
        for з in записи:
            for и in имена:
                чистое = и.rstrip("/")
                if з.name == чистое or з.name.startswith(чистое + "/") or fnmatch.fnmatchcase(з.name, и):
                    выбранные.append(з)
                    найдено.add(и)
                    break
        return выбранные, [и for и in имена if и not in найдено]

    def _список(self, ctx, записи, подробно):
        строки = []
        for з in записи:
            имя = з.name + ("/" if з.is_dir and not з.name.endswith("/") else "")
            if not подробно:
                строки.append(имя)
                continue
            вид = {"dir": "d", "symlink": "l", "hardlink": "h", "fifo": "p", "device": "c"}.get(з.kind, "-")
            права = "rwxr-xr-x" if з.is_dir else "rw-r--r--"
            размер = "0" if з.kind in ("symlink", "hardlink") or з.is_dir else str(int(з.size_hint or 0))
            владелец = "0/0"
            t = _дата(з.mtime)
            хвост = " -> %s" % з.link_target if з.kind == "symlink" and з.link_target else ""
            if з.kind == "hardlink" and з.link_target:
                хвост = " link to %s" % з.link_target
            строки.append("%s%s %s %s %04d-%02d-%02d %02d:%02d %s%s" % (
                вид, права, владелец, размер.rjust(max(1, 19 - len(владелец) - 1)),
                t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, имя, хвост))
        ctx.write("\n".join(строки) + ("\n" if строки else ""))
        return 0

    async def _распаковать(self, ctx, архив, записи, o):
        куда = o["directory"]
        if куда:
            if (await ctx.channel.call("info", [куда]))[0] is None:
                raise CommandFailure(2, "tar: %s: Cannot open: No such file or directory\ntar: "
                                        "Error is not recoverable: exiting now\n" % _gnu_имя(куда))
        срезать = 0
        if o["strip"] is not None:
            try:
                срезать = int(o["strip"])
            except ValueError:
                raise CommandFailure(2, "tar: Invalid number of elements: '%s'\n" % o["strip"])
        ошибки, имена, задания, в_вывод = [], [], [], []
        код = 0
        сняли_корень = False
        for з in записи:
            имя = з.name
            if имя.startswith("/"):
                имя = имя.lstrip("/")
                сняли_корень = True
            if ".." in имя.split("/"):
                ошибки.append("tar: %s: Member name contains '..'" % з.name)
                код = 2
                continue
            if срезать:
                части = имя.split("/")
                if len(части) <= срезать:
                    continue
                имя = "/".join(части[срезать:])
            if not имя:
                continue
            if o["verbose"]:
                имена.append(имя + ("/" if з.is_dir and not имя.endswith("/") else ""))
            if з.kind == "symlink":
                ошибки.append("tar: %s: Cannot create symlink to '%s': Operation not permitted"
                              % (имя, з.link_target or ""))
                код = 2
                continue
            if з.kind == "hardlink":
                ошибки.append("tar: %s: Cannot hard link to '%s': Operation not permitted"
                              % (имя, з.link_target or ""))
                код = 2
                continue
            if з.kind in ("fifo", "socket", "device"):
                ошибки.append("tar: %s: Cannot mknod: Operation not permitted" % имя)
                код = 2
                continue
            if _безопасно(имя.rstrip("/")) is None:
                ошибки.append("tar: %s: Cannot open: Invalid argument" % имя)
                код = 2
                continue
            if з.is_dir:
                if not o["to_stdout"]:
                    задания.append({"path": _в(куда, имя.rstrip("/")), "dir": True})
                continue
            данные = bytes(архив.read(з.name))
            if o["to_stdout"]:
                в_вывод.append(данные)
            else:
                задания.append({"path": _в(куда, имя), "bytes": данные})
        if o["keep_old"] and задания:
            сведения = await ctx.channel.call("info", [з["path"] for з in задания])
            остались = []
            for з, св in zip(задания, сведения):
                if св is not None and not з.get("dir"):
                    ошибки.append("tar: %s: Cannot open: File exists" % з["path"])
                    код = 2
                else:
                    остались.append(з)
            задания = остались
        беды = await _записать(ctx, задания) if задания else []
        for з, б in zip(задания, беды):
            if б:
                ошибки.append("tar: %s: Cannot open: %s" % (з["path"], б))
                код = 2
        if сняли_корень:
            ошибки.insert(0, "tar: Removing leading `/' from member names")
        if o["to_stdout"]:
            ctx.write(b"".join(в_вывод))
        elif имена:
            ctx.write("\n".join(имена) + "\n")
        if ошибки:
            ctx.write_error("\n".join(ошибки) + "\n")
        return код


# ═════════════════════════ 7z ═════════════════════════

_ТИП_7Z = {"zip": "zip", "tar": "tar", "7z": "7z", "rar": "Rar", "rar5": "Rar5",
           "cpio": "Cpio", "ar": "Ar", "single": None}


@command(
    "7z",
    description="7-Zip: list, test and extract 7z, zip, rar, tar and other archives.",
    differences=["the a command creates zip archives (`7z a out.zip …` or -tzip)"],
    result_codes=(0, 1),
    flags=[
        Flag("-o", param="output", takes_value=True, description="Output directory: -o{dir}"),
        Flag("-p", param="password", takes_value=True, description="Password: -p{password}"),
        Flag("-y", param="yes", description="Assume Yes on all queries"),
        Flag("-r", param="recurse", description="Recurse subdirectories"),
        Flag("-t", param="type", takes_value=True, description="Archive type: -tzip"),
        Flag("-m", param="method", takes_value=True, description="Compression method: -mx=9"),
        Flag("-a", param="overwrite_mode", takes_value=True, description="Overwrite mode: -aoa, -aos"),
        Flag("-b", param="output_stream", takes_value=True, description="Output streams: -bd, -bso0"),
        Flag("-s", param="stdout_mode", takes_value=True, description="-so: write extracted data to standard output"),
    ],
)
class SevenZip(_Файлы):
    # ⚠ ctx.write ЗАМЕНЯЕТ вывод: шапка, сведения и итог копятся здесь и уходят одним
    # вызовом. Первая версия писала их тремя — и до агента доходил только хвост.
    def _пиши(self, текст):
        self._вывод.append(текст if isinstance(текст, bytes) else текст.encode("utf-8"))

    @main
    async def run(self, ctx, *words, **флаги):
        self._вывод = []
        try:
            return await self._run(ctx, *words, **флаги)
        finally:
            if self._вывод:
                ctx.write(b"".join(self._вывод))

    async def _run(self, ctx, *words, output=None, password=None, yes=False, recurse=False,
                   type=None, method=None, overwrite_mode=None, output_stream=None,
                   stdout_mode=None):
        if not words:
            self._пиши(ЗАГОЛОВОК_7Z.lstrip("\n"))
            raise CommandFailure(7, "\n\nCommand Line Error:\nCannot find the archive name\n")
        приказ, *остальное = words
        if приказ not in ("x", "e", "l", "t", "a"):
            self._пиши(ЗАГОЛОВОК_7Z)
            raise CommandFailure(7, "\n\nCommand Line Error:\nUnsupported command:\n%s\n" % приказ)
        if not остальное:
            self._пиши(ЗАГОЛОВОК_7Z)
            raise CommandFailure(7, "\n\nCommand Line Error:\nCannot find archive name\n")
        имя, *члены = остальное
        if приказ == "a":
            return await self._создать(ctx, имя, члены, type, method)
        молча = output_stream in ("so0", "d") and False
        ответ = (await _прочитать(ctx, [имя]))[0]
        if ответ.get("error"):
            self._пиши(ЗАГОЛОВОК_7Z + "Scanning the drive for archives:\n")
            причина = "No such file or directory" if ответ["error"] == "missing" else "Permission denied"
            ctx.write_error("\nERROR: errno=%d : %s\n%s\n\n\n\nSystem ERROR:\nerrno=%d : %s\n"
                            % (2 if ответ["error"] == "missing" else 13, причина, имя,
                               2 if ответ["error"] == "missing" else 13, причина))
            return 2
        данные = ответ["bytes"]
        al = _al()
        шапка = ЗАГОЛОВОК_7Z + "Scanning the drive for archives:\n1 file, %d bytes (%d KiB)\n\n" % (
            len(данные), (len(данные) + 1023) // 1024)
        try:
            архив = al.open(данные, password=password)
        except (al.PasswordRequired, al.BadPassword, al.VegetativePanic) as e:
            вывод, ошибки, код = _отказ_либы("7z", e, имя)
            self._пиши(шапка)
            ctx.write_error(ошибки)
            return код
        except al.ArchiveError:
            архив = None
        try:
            if архив is None:
                raise al.ArchiveError("not an archive")
            тип = _ТИП_7Z.get(_вид_архива(архив), _вид_архива(архив))
            if тип is None:
                тип = {"gzip": "gzip", "bzip2": "bzip2", "xz": "xz"}.get(_вид_по_байтам(данные), "gzip")
        except al.ArchiveError:
            self._пиши(шапка + {"x": "Extracting", "e": "Extracting", "l": "Listing",
                               "t": "Testing"}[приказ] + " archive: %s\n" % имя)
            ctx.write_error("ERROR: %s\n%s\nOpen ERROR: Cannot open the file as archive\n\n\n"
                            "Errors: 1\n" % (имя, имя))
            return 2
        try:
            записи = list(архив.iter_entries())
            сведения = "--\nPath = %s\nType = %s\nPhysical Size = %d\n" % (имя, тип, len(данные))
            if приказ == "l":
                return self._список(ctx, шапка, имя, сведения, записи)
            if stdout_mode == "o" and приказ in ("x", "e"):
                # -so: только данные, без шапки и итога — как у настоящего.
                for з in записи:
                    if not з.is_dir and з.kind == "file" and (not члены or _шаблон(з.name, члены)):
                        self._пиши(bytes(архив.read(з.name)))
                return 0
            return await self._извлечь(ctx, шапка, имя, сведения, архив, записи, члены,
                                       приказ, output, yes or overwrite_mode == "oa",
                                       overwrite_mode, len(данные))
        except Exception as e:
            ответ = _отказ_либы("7z", e, имя)
            if ответ is None:
                raise
            ctx.write_error(ответ[1])
            return ответ[2]
        finally:
            архив.close()

    def _список(self, ctx, шапка, имя, сведения, записи):
        строки = [шапка.rstrip("\n") + "\n", "Listing archive: %s\n" % имя, сведения,
                  "   Date      Time    Attr         Size   Compressed  Name",
                  "------------------- ----- ------------ ------------  ------------------------"]
        всего = файлов = папок = сжато = 0
        последнее = 0
        for з in записи:
            t = _дата(з.mtime)
            последнее = max(последнее, int(з.mtime or 0))
            дата = "%04d-%02d-%02d %02d:%02d:%02d" % (t.tm_year, t.tm_mon, t.tm_mday,
                                                     t.tm_hour, t.tm_min, t.tm_sec)
            if з.is_dir:
                папок += 1
                строки.append("%s D....            0            0  %s" % (дата, з.name.rstrip("/")))
                continue
            файлов += 1
            размер = int(з.size_hint or 0)
            всего += размер
            # сжатый размер — у члена свой; у члена solid-блока либа его не знает: пусто
            сж = "" if з.packed_size is None else "%d" % з.packed_size
            сжато += з.packed_size or 0
            строки.append("%s ....A %12d %12s  %s" % (дата, размер, сж, з.name))
        t = _дата(последнее)
        дата = "%04d-%02d-%02d %02d:%02d:%02d" % (t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour,
                                                 t.tm_min, t.tm_sec)
        строки.append("------------------- ----- ------------ ------------  ------------------------")
        итог = "%d files" % файлов + (", %d folders" % папок if папок else "")
        строки.append("%s       %12d %12s  %s" % (дата, всего, "%d" % сжато if сжато else "",
                                                   итог))
        self._пиши("\n".join(строки) + "\n")
        return 0

    async def _извлечь(self, ctx, шапка, имя, сведения, архив, записи, члены, приказ, куда,
                       перезаписывать, режим, размер_архива):
        слово = {"x": "Extracting", "e": "Extracting", "t": "Testing"}[приказ]
        self._пиши(шапка + "%s archive: %s\n" % (слово, имя) + сведения)
        выбранные = [з for з in записи if not члены or _шаблон(з.name, члены)]
        задания, ошибки = [], []
        файлов = папок = всего = 0
        for з in выбранные:
            чистое, _, _ = _очистить_имя(з.name)
            if not чистое:
                continue
            if з.is_dir:
                папок += 1
                if приказ == "x":
                    задания.append({"path": _в(куда, чистое), "dir": True})
                elif приказ == "e":
                    задания.append({"path": _в(куда, posixpath.basename(чистое)), "dir": True})
                continue
            if з.kind in ("symlink", "hardlink", "fifo", "socket", "device"):
                ошибки.append("ERROR: Can not create symbolic link : Operation not permitted : %s"
                              % чистое)
                continue
            try:
                данные = bytes(архив.read(з.name))
            except Exception as e:
                al = _al()
                if isinstance(e, (al.PasswordRequired, al.BadPassword)):
                    ошибки.append("ERROR: Wrong password : %s" % з.name)
                    continue
                if _паника(e):
                    raise
                ошибки.append("ERROR: Data Error : %s" % з.name)
                continue
            файлов += 1
            всего += len(данные)
            if приказ == "t":
                continue
            путь = _в(куда, чистое if приказ == "x" else posixpath.basename(чистое))
            if _безопасно(путь) is None and куда is None:
                ошибки.append("ERROR: Dangerous link path was ignored : %s" % чистое)
                continue
            задания.append({"path": путь, "bytes": данные})
        if задания and not перезаписывать and режим not in ("os", "ou", "ot"):
            сведения_ф = await ctx.channel.call("info", [з["path"] for з in задания])
            for з, св in zip(задания, сведения_ф):
                if св is not None and not з.get("dir") and not св.get("directory"):
                    self._пиши("\n\nBreak signaled\n\nWould you like to replace the existing file:\n"
                              "  Path:     ./%s\n  Size:     %d bytes\nwith the file from archive:\n"
                              "  Path:     %s\n  Size:     %d bytes\n? (Y)es / (N)o / (A)lways / "
                              "(S)kip all / A(u)to rename all / (Q)uit? \nArchives with Errors: 1\n\n"
                              % (з["path"], св.get("size") or 0, з["path"], len(з["bytes"])))
                    return 255
        if режим == "os" and задания:
            сведения_ф = await ctx.channel.call("info", [з["path"] for з in задания])
            задания = [з for з, св in zip(задания, сведения_ф) if св is None or з.get("dir")]
        if куда and приказ != "t":
            задания.insert(0, {"path": куда, "dir": True})
        беды = await _записать(ctx, задания) if задания else []
        for з, б in zip(задания, беды):
            if б:
                ошибки.append("ERROR: Can not open output file : %s : %s" % (б, з["path"]))
        if ошибки:
            self._пиши("\n")
            ctx.write_error("\n".join(ошибки) + "\n")
            self._пиши("Sub items Errors: %d\n\nArchives with Errors: 1\n" % len(ошибки))
            return 2
        хвост = "\nEverything is Ok\n\n"
        if папок or файлов != 1:
            хвост += ("Folders: %d\n" % папок if папок else "") + "Files: %d\n" % файлов
        хвост += "Size:       %d\nCompressed: %d\n" % (всего, размер_архива)
        self._пиши(хвост)
        return 0

    async def _создать(self, ctx, имя, члены, тип, метод):
        if not (имя.lower().endswith(".zip") or (тип or "").lower() == "zip"):
            self._пиши(ЗАГОЛОВОК_7Z)
            ctx.write_error("\nSystem ERROR:\nE_NOTIMPL : Not implemented\n")
            return 2
        уровень = 6
        if метод and метод.startswith("x"):
            цифры = метод.lstrip("x=")
            if цифры.isdigit():
                уровень = min(9, int(цифры))
        найдено = await ctx.channel.call("walk", list(члены or ["."]))
        файлы = [з["path"] for з in найдено if not з.get("missing") and not з.get("dir")]
        пропало = [з["path"] for з in найдено if з.get("missing")]
        if пропало:
            self._пиши(ЗАГОЛОВОК_7Z + "Scanning the drive:\n")
            ctx.write_error("".join("  WARNING: errno=2 : No such file or directory\n%s\n\n" % п
                                    for п in пропало))
        содержимое = dict(zip(файлы, await ctx.channel.call("read_many", файлы))) if файлы else {}
        старые = []
        ответ = (await _прочитать(ctx, [имя]))[0]
        if not ответ.get("error"):
            al = _al()
            try:
                а = al.open(ответ["bytes"])
                try:
                    старые = [(з.name, b"" if з.is_dir else bytes(а.read(з.name)), з.is_dir)
                              for з in а.iter_entries()]
                finally:
                    а.close()
            except al.ArchiveError:
                self._пиши(ЗАГОЛОВОК_7Z)
                ctx.write_error("\nERROR: %s\n%s\nOpen ERROR: Cannot open the file as [zip] archive\n" % (имя, имя))
                return 2
        новые = {}
        папок = файлов = объём = 0
        for з in найдено:
            if з.get("missing"):
                continue
            n = _имя_в_zip(з["path"])
            if not n:
                continue
            if з.get("dir"):
                папок += 1
                новые[n.rstrip("/") + "/"] = (b"", True)
            else:
                данные = содержимое.get(з["path"])
                if isinstance(данные, dict):
                    continue
                файлов += 1
                объём += len(данные)
                новые[n] = (данные, False)
        al = _al()
        писатель = al.create(None, format="zip", method="deflate", level=max(1, уровень))
        for n, данные, каталог in старые:
            ключ = n.rstrip("/") + "/" if каталог else n
            if ключ in новые:
                continue
            писатель.add_dir(n) if каталог else писатель.add_file(n, данные)
        for n, (данные, каталог) in новые.items():
            писатель.add_dir(n) if каталог else писатель.add_file(n, данные)
        писатель.close()
        готово = bytes(писатель.getvalue())
        беды = await _записать(ctx, [{"path": имя, "bytes": готово}])
        if беды[0]:
            self._пиши(ЗАГОЛОВОК_7Z)
            ctx.write_error("\nSystem ERROR:\nerrno=13 : %s\n" % беды[0])
            return 2
        def _к(n):
            return "%d bytes (%d KiB)" % (n, (n + 1023) // 1024)
        self._пиши(ЗАГОЛОВОК_7Z + "Scanning the drive:\n%d folders, %d files, %s\n\n"
                  "%s archive: %s\n\nAdd new data to archive: %d folders, %d files, %s\n\n\n"
                  "Files read from disk: %d\nArchive size: %s\nEverything is Ok\n"
                  % (папок, файлов, _к(объём), "Updating" if старые else "Creating", имя,
                     папок, файлов, _к(объём), файлов, _к(len(готово))))
        return 1 if пропало else 0


# ═════════════════════════ unrar ═════════════════════════

@command(
    "unrar",
    description="Extract, test and list rar archives.",
    differences=[],
    result_codes=(0,),
    flags=[
        Flag("-o+", param="overwrite", description="Overwrite existing files"),
        Flag("-o-", param="no_overwrite", description="Do not overwrite existing files"),
        Flag("-y", param="yes", description="Assume Yes on all queries"),
        Flag("-p", param="password", takes_value=True, description="Set password: -p<pwd>"),
        Flag("-inul", param="silent", description="Disable all messages"),
        Flag("-idq", param="quiet", description="Quiet mode"),
    ],
)
class Unrar(_Файлы):
    def _пиши(self, текст):
        self._вывод.append(текст if isinstance(текст, bytes) else текст.encode("utf-8"))

    @main
    async def run(self, ctx, *words, overwrite=False, no_overwrite=False, yes=False,
                  password=None, silent=False, quiet=False):
        self._вывод = []
        try:
            return await self._run(ctx, *words, overwrite=overwrite, no_overwrite=no_overwrite,
                                   yes=yes, password=password, silent=silent, quiet=quiet)
        finally:
            if self._вывод:
                ctx.write(b"".join(self._вывод))

    async def _run(self, ctx, *words, overwrite=False, no_overwrite=False, yes=False,
                   password=None, silent=False, quiet=False):
        if not words or words[0] not in ("x", "e", "l", "lb", "t", "p", "v"):
            self._пиши(ЗАГОЛОВОК_UNRAR + "Usage:     unrar <command> -<switch 1> -<switch N> "
                      "<archive> <files...>\n               <@listfiles...> <path_to_extract/>\n")
            return 0 if not words else 0
        приказ, *остальное = words
        if not остальное:
            raise CommandFailure(10, ЗАГОЛОВОК_UNRAR + "No files to extract\n")
        имя, *прочее = остальное
        куда = None
        if прочее and прочее[-1].endswith("/"):
            куда = прочее.pop().rstrip("/") or None
        члены = прочее
        шапка = "" if silent else ЗАГОЛОВОК_UNRAR
        ответ = (await _прочитать(ctx, [имя]))[0]
        if ответ.get("error"):
            self._пиши(шапка)
            ctx.write_error("\nCannot open %s\nNo such file or directory\nNo files to extract\n" % имя)
            return 10
        данные = ответ["bytes"]
        al = _al()
        try:
            архив = al.open(данные, password=password)
        except (al.PasswordRequired, al.BadPassword):
            self._пиши(шапка)
            ctx.write_error("\nProgram aborted\nIncorrect password for %s\n" % имя)
            return 11
        except al.ArchiveError:
            архив = None
        if архив is None or _вид_архива(архив) not in ("rar", "rar5"):
            if архив is not None:
                архив.close()
            self._пиши(шапка)
            ctx.write_error("%s is not RAR archive\nNo files to extract\n" % имя)
            return 10
        try:
            записи = [з for з in архив.iter_entries() if not члены or _шаблон(з.name, члены)]
            if приказ in ("l", "v", "lb"):
                return self._список(ctx, шапка, имя, архив, записи, приказ == "lb")
            return await self._извлечь(ctx, шапка, имя, архив, записи, приказ, куда,
                                       overwrite or yes, no_overwrite, silent or quiet)
        except Exception as e:
            ответ = _отказ_либы("unrar", e, имя)
            if ответ is None:
                raise
            self._пиши(шапка + ответ[0])
            ctx.write_error(ответ[1])
            return ответ[2]
        finally:
            архив.close()

    def _список(self, ctx, шапка, имя, архив, записи, голые):
        if голые:
            self._пиши("".join(з.name + "\n" for з in записи))
            return 0
        версия = "RAR 5" if _вид_архива(архив) == "rar5" else "RAR 4"
        строки = [шапка.rstrip("\n"), "Archive: %s" % имя, "Details: %s" % версия, "",
                  " Attributes      Size     Date    Time   Name",
                  "----------- ---------  ---------- -----  ----"]
        всего = 0
        for з in записи:
            t = _дата(з.mtime)
            размер = int(з.size_hint or 0)
            всего += размер
            атрибуты = " ...D...   " if з.is_dir else " ..A....   "
            строки.append("%s%9d  %04d-%02d-%02d %02d:%02d  %s" % (
                атрибуты, 0 if з.is_dir else размер, t.tm_year, t.tm_mon, t.tm_mday,
                t.tm_hour, t.tm_min, з.name.rstrip("/")))
        строки += ["----------- ---------  ---------- -----  ----",
                   "           %9d                    %d" % (всего, len(записи)), ""]
        self._пиши("\n".join(строки) + "\n")
        return 0

    async def _извлечь(self, ctx, шапка, имя, архив, записи, приказ, куда, перезаписать,
                       не_перезаписывать, тихо):
        строки, задания, в_вывод, ошибки = [], [], [], []
        if приказ != "p" and not тихо:
            строки.append("\n%s from %s\n" % ("Testing archive" if приказ == "t" else "Extracting", имя))
        for з in записи:
            чистое, _, _ = _очистить_имя(з.name)
            if not чистое:
                continue
            цель = _в(куда, чистое if приказ == "x" else posixpath.basename(чистое))
            if з.is_dir:
                if приказ == "x":
                    задания.append({"path": цель, "dir": True})
                    if not тихо:
                        строки.append("Creating    %-55s OK" % цель)
                continue
            if з.kind in ("symlink", "hardlink"):
                ошибки.append("Cannot create %s\nOperation not permitted" % цель)
                continue
            try:
                данные = bytes(архив.read(з.name))
            except Exception as e:
                al = _al()
                if isinstance(e, (al.PasswordRequired, al.BadPassword)):
                    ошибки.append("Incorrect password for %s" % з.name)
                    continue
                if _паника(e):
                    raise
                ошибки.append("%s - checksum error" % з.name)
                continue
            if приказ == "p":
                в_вывод.append(данные)
                continue
            if приказ == "t":
                if not тихо:
                    строки.append("Testing     %-55s OK " % чистое)
                continue
            задания.append({"path": цель, "bytes": данные})
            if not тихо:
                строки.append("Extracting  %-55s OK " % цель)
        if задания and не_перезаписывать:
            сведения = await ctx.channel.call("info", [з["path"] for з in задания])
            задания = [з for з, св in zip(задания, сведения) if св is None or з.get("dir")]
        elif задания and not перезаписать:
            сведения = await ctx.channel.call("info", [з["path"] for з in задания])
            for з, св in zip(задания, сведения):
                if св is not None and not з.get("dir"):
                    строки.append("\nWould you like to replace the existing file %s\n"
                                  "%9d bytes, modified\nwith a new one\n"
                                  "\n[Y]es, [N]o, [A]ll, n[E]ver, [R]ename, [Q]uit \nUser break\n"
                                  % (з["path"], св.get("size") or 0))
                    self._пиши(шапка + "\n".join(строки))
                    return 255
        беды = await _записать(ctx, задания) if задания else []
        for з, б in zip(задания, беды):
            if б:
                ошибки.append("Cannot create %s\n%s" % (з["path"], б))
        if приказ == "p":
            self._пиши(b"".join(в_вывод))
            return 3 if ошибки else 0
        if ошибки:
            self._пиши(шапка + "\n".join(строки) + "\n")
            ctx.write_error("\n".join(ошибки) + "\nTotal errors: %d\n" % len(ошибки))
            return 3
        if not тихо:
            строки.append("All OK")
        self._пиши(шапка + "\n".join(строки) + ("\n" if строки else ""))
        return 0


# ═════════════════════════ версии и справки ═════════════════════════

# Первое, чем модель проверяет утилиту, — `-version`, `--help`, `-list format` (трасса
# модулей 09.11): отказ на них она читает как «утилиты нет». Ответы сняты с настоящих
# утилит; справка — только по флагам, которые у команды есть. Обработка — обёрткой
# главного метода: флаги добавляются к объявлению, ответ уходит до разбора остального.
#
# Правило: формы флага; out/err — тексты; код; «одна» — только если других слов нет
# (`unzip -v` без архива — версия, с архивом — подробный список); пустые формы — команда
# без единого слова; «значение» — флаг со значением (`-list format`).

import inspect as _inspect_спр

from safeshell.declaration import Flag as _Flag_спр, declaration_of as _объявление_спр


def _ответ_справки(ctx, правило, значение=None):
    out, err, код = правило["out"], правило["err"], правило["код"]
    if правило.get("значение") is not None:
        if (значение or "").lower() == правило["значение"]:
            out = _ТЕКСТЫ_СПРАВОК.get("список", "")
        else:
            прог = _ПРЕФИКСЫ_СПРАВОК.get(правило["команда"], правило["команда"])
            известные = ("color", "configure", "delegate", "font", "format", "magic",
                         "module", "resource", "type")
            if (значение or "").lower() in известные:
                err = "%s: list type `%s' is not available; available: format\n" % (прог, значение)
            else:
                err = "%s: unrecognized list type `%s' @ error/%s.c/%sImageCommand/%s.\n" % (
                    прог, значение, правило["команда"], правило["команда"].capitalize(),
                    {"convert": 1979, "identify": 719}.get(правило["команда"], 0))
            out, код = "", 1
    if out:
        ctx.write(out)
    if err:
        ctx.write_error(_ТЕКСТЫ_СПРАВОК.get(err, err))
    return код


def _справки(cls, правила):
    д = _объявление_спр(cls)
    занятые = set(д.supported_forms())
    новые = []
    for i, пр in enumerate(правила):
        свои = [ф for ф in пр["формы"] if ф not in занятые]
        if свои:
            занятые.update(свои)
            новые.append(_Flag_спр(*свои, param="_спр%d" % i,
                                   takes_value=пр.get("значение") is not None,
                                   description=("Print version information" if any(
                                       "ver" in ф for ф in свои) else "Print help")))
    оригинал = д.main
    имена = [ф.param for ф in новые]

    async def главный(self, ctx, *слова, **kw):
        for имя in имена:
            kw.pop(имя, None)
        написано = [с for с in ctx.written if с.kind in ("flag", "plain")]
        for пр in правила:
            if not пр["формы"]:
                if not написано:
                    return _ответ_справки(ctx, пр)
                continue
            for i, с in enumerate(ctx.written):
                if с.kind == "flag" and с.text in пр["формы"]:
                    if пр["одна"] and len(написано) != 1:
                        break
                    значение = None
                    if i + 1 < len(ctx.written) and ctx.written[i + 1].kind == "value":
                        значение = ctx.written[i + 1].text
                    return _ответ_справки(ctx, пр, значение)
        итог = оригинал(self, ctx, *слова, **kw)
        if _inspect_спр.isawaitable(итог):
            итог = await итог
        return итог

    подпись = _inspect_спр.signature(оригинал)
    параметры = list(подпись.parameters.values())
    хвост = [п for п in параметры if п.kind is _inspect_спр.Parameter.VAR_KEYWORD]
    параметры = [п for п in параметры if п.kind is not _inspect_спр.Parameter.VAR_KEYWORD]
    параметры += [_inspect_спр.Parameter(имя, _inspect_спр.Parameter.KEYWORD_ONLY, default=None)
                  for имя in имена] + хвост
    главный.__signature__ = подпись.replace(parameters=параметры)
    главный.__name__ = оригинал.__name__
    главный.__safeshell_main__ = True
    setattr(cls, оригинал.__name__, главный)
    д.main = главный
    д.flags = tuple(д.flags) + tuple(новые)
    д.result_codes = frozenset(д.result_codes) | {пр["код"] for пр in правила} | (
        {1} if any(пр.get("значение") is not None for пр in правила) else set())


def _приложить_справки():
    for значение in list(globals().values()):
        if isinstance(значение, type):
            д = _объявление_спр(значение)
            if д is not None and д.cls is значение and д.name in _СПРАВКИ:
                правила = [dict(пр, команда=д.name) for пр in _СПРАВКИ[д.name]]
                _справки(значение, правила)

_СПРАВКИ = {'zip': [{'формы': ['-h', '--help', '-?'],
          'out': 'Copyright (c) 1990-2008 Info-ZIP - Type \'zip "-L"\' for software license.\n'
                 'Zip 3.0 (July 5th 2008). Usage:\n'
                 'zip [-options] [-b path] [-t mmddyyyy] [-n suffixes] [zipfile list] [-xi list]\n'
                 '  The default action is to add or replace zipfile entries from list, which\n'
                 '  can include the special name - to compress standard input.\n'
                 '  If zipfile and list are omitted, zip compresses stdin to stdout.\n'
                 '  -u   update: only changed or new files\n'
                 '  -d   delete entries in zipfile\n'
                 '  -m   move into zipfile (delete OS files)\n'
                 '  -r   recurse into directories\n'
                 "  -j   junk (don't record) directory names\n"
                 '  -0   store only\n'
                 '  -1   compress faster\n'
                 '  -9   compress better\n'
                 '  -q   quiet operation\n'
                 '  -v   verbose operation/print version info\n'
                 '  -x   exclude the following names\n'
                 '  -y   store symbolic links as the link instead of the referenced file\n'
                 '  \n',
          'err': '',
          'код': 0,
          'одна': False,
          'значение': None},
         {'формы': ['-v'],
          'out': 'Copyright (c) 1990-2008 Info-ZIP - Type \'zip "-L"\' for software license.\n'
                 'This is Zip 3.0 (July 5th 2008), by Info-ZIP.\n'
                 'Currently maintained by E. Gordon.  Please send bug reports to\n'
                 'the authors using the web page at www.info-zip.org; see README for details.\n'
                 '\n'
                 'Latest sources and executables are at ftp://ftp.info-zip.org/pub/infozip,\n'
                 'as of above date; see http://www.info-zip.org/ for other sites.\n'
                 '\n'
                 'Compiled with gcc 13.3.0 for Unix (Linux ELF).\n'
                 '\n'
                 'Zip special compilation options:\n'
                 '\tUSE_EF_UT_TIME       (store Universal Time)\n'
                 '\tBZIP2_SUPPORT        (bzip2 library version 1.0.8, 13-Jul-2019)\n'
                 '\t    bzip2 code and library copyright (c) Julian R Seward\n'
                 '\t    (See the bzip2 license for terms of use)\n'
                 '\tSYMLINK_SUPPORT      (symbolic links supported)\n'
                 '\tLARGE_FILE_SUPPORT   (can read and write large files on file system)\n'
                 '\tZIP64_SUPPORT        (use Zip64 to store large files in archives)\n'
                 '\tUNICODE_SUPPORT      (store and read UTF-8 Unicode paths)\n'
                 '\tSTORE_UNIX_UIDs_GIDs (store UID/GID sizes/values using new extra field)\n'
                 '\tUIDGID_NOT_16BIT     (old Unix 16-bit UID/GID extra field not used)\n'
                 '\t[encryption, version 2.91 of 05 Jan 2007] (modified for Zip 3)\n'
                 '\n'
                 'Encryption notice:\n'
                 '\tThe encryption code of this program is not copyrighted and is\n'
                 '\tput in the public domain.  It was originally written in Europe\n'
                 '\tand, to the best of our knowledge, can be freely distributed\n'
                 '\tin both source and object forms from any country, including\n'
                 '\tthe USA under License Exception TSU of the U.S. Export\n'
                 '\tAdministration Regulations (section 740.13(e)) of 6 June 2002.\n'
                 '\n'
                 'Zip environment options:\n'
                 '             ZIP:  [none]\n'
                 '          ZIPOPT:  [none]\n',
          'err': '',
          'код': 0,
          'одна': True,
          'значение': None}],
 'unzip': [{'формы': [],
            'out': 'UnZip 6.00 of 20 April 2009, by Debian. Original by Info-ZIP.\n'
                   '\n'
                   'Usage: unzip [-Z] [-opts[modifiers]] file[.zip] [list] [-x xlist] [-d exdir]\n'
                   '  Default action is to extract files in list, except those in xlist, to '
                   'exdir;\n'
                   '  file[.zip] may be a wildcard.  -Z => ZipInfo mode ("unzip -Z" for usage).\n'
                   '\n'
                   '  -p  extract files to pipe, no messages\n'
                   '  -l  list files (short format)\n'
                   '  -t  test compressed archive data\n'
                   '  -v  list verbosely/show version info\n'
                   '  -x  exclude files that follow (in xlist)\n'
                   '  -d  extract files into exdir\n'
                   'modifiers:\n'
                   '  -n  never overwrite existing files\n'
                   '  -q  quiet mode (-qq => quieter)\n'
                   '  -o  overwrite files WITHOUT prompting\n'
                   '  -j  junk paths (do not make directories)\n'
                   '\n'
                   'See "unzip -hh" or unzip.txt for more help.  Examples:\n'
                   '  unzip data1 -x joe   => extract all files except joe from zipfile data1.zip\n'
                   '  unzip -p foo | more  => send contents of foo.zip via pipe into program more\n'
                   '  unzip -fo foo ReadMe => quietly replace existing ReadMe if archive file '
                   'newer\n',
            'err': '',
            'код': 0,
            'одна': True,
            'значение': None},
           {'формы': ['-h', '--help'],
            'out': 'UnZip 6.00 of 20 April 2009, by Debian. Original by Info-ZIP.\n'
                   '\n'
                   'Usage: unzip [-Z] [-opts[modifiers]] file[.zip] [list] [-x xlist] [-d exdir]\n'
                   '  Default action is to extract files in list, except those in xlist, to '
                   'exdir;\n'
                   '  file[.zip] may be a wildcard.  -Z => ZipInfo mode ("unzip -Z" for usage).\n'
                   '\n'
                   '  -p  extract files to pipe, no messages\n'
                   '  -l  list files (short format)\n'
                   '  -t  test compressed archive data\n'
                   '  -v  list verbosely/show version info\n'
                   '  -x  exclude files that follow (in xlist)\n'
                   '  -d  extract files into exdir\n'
                   'modifiers:\n'
                   '  -n  never overwrite existing files\n'
                   '  -q  quiet mode (-qq => quieter)\n'
                   '  -o  overwrite files WITHOUT prompting\n'
                   '  -j  junk paths (do not make directories)\n'
                   '\n'
                   'See "unzip -hh" or unzip.txt for more help.  Examples:\n'
                   '  unzip data1 -x joe   => extract all files except joe from zipfile data1.zip\n'
                   '  unzip -p foo | more  => send contents of foo.zip via pipe into program more\n'
                   '  unzip -fo foo ReadMe => quietly replace existing ReadMe if archive file '
                   'newer\n',
            'err': '',
            'код': 0,
            'одна': False,
            'значение': None},
           {'формы': ['-v'],
            'out': 'UnZip 6.00 of 20 April 2009, by Debian. Original by Info-ZIP.\n'
                   '\n'
                   'Latest sources and executables are at ftp://ftp.info-zip.org/pub/infozip/ ;\n'
                   'see ftp://ftp.info-zip.org/pub/infozip/UnZip.html for other sites.\n'
                   '\n'
                   'Compiled with gcc 13.2.0 for Unix (Linux ELF).\n'
                   '\n'
                   'UnZip special compilation options:\n'
                   '        ACORN_FTYPE_NFS\n'
                   '        COPYRIGHT_CLEAN (PKZIP 0.9x unreducing method not supported)\n'
                   '        SET_DIR_ATTRIB\n'
                   '        SYMLINKS (symbolic links supported, if RTL and file system permit)\n'
                   '        TIMESTAMP\n'
                   '        UNIXBACKUP\n'
                   '        USE_EF_UT_TIME\n'
                   '        USE_UNSHRINK (PKZIP/Zip 1.x unshrinking method supported)\n'
                   '        USE_DEFLATE64 (PKZIP 4.x Deflate64(tm) supported)\n'
                   '        UNICODE_SUPPORT [wide-chars, char coding: other] (handle UTF-8 paths)\n'
                   '        LARGE_FILE_SUPPORT (large files over 2 GiB supported)\n'
                   '        ZIP64_SUPPORT (archives using Zip64 for large files supported)\n'
                   '        USE_BZIP2 (PKZIP 4.6+, using bzip2 lib version 1.0.8, 13-Jul-2019)\n'
                   '        VMS_TEXT_CONV\n'
                   '        WILD_STOP_AT_DIR\n'
                   '        [decryption, version 2.11 of 05 Jan 2007]\n'
                   '\n'
                   'UnZip and ZipInfo environment options:\n'
                   '           UNZIP:  [none]\n'
                   '        UNZIPOPT:  [none]\n'
                   '         ZIPINFO:  [none]\n'
                   '      ZIPINFOOPT:  [none]\n',
            'err': '',
            'код': 0,
            'одна': True,
            'значение': None}],
 'tar': [{'формы': ['--version'],
          'out': 'tar (GNU tar) 1.35\n'
                 'Copyright (C) 2023 Free Software Foundation, Inc.\n'
                 'License GPLv3+: GNU GPL version 3 or later <https://gnu.org/licenses/gpl.html>.\n'
                 'This is free software: you are free to change and redistribute it.\n'
                 'There is NO WARRANTY, to the extent permitted by law.\n'
                 '\n'
                 'Written by John Gilmore and Jay Fenlason.\n',
          'err': '',
          'код': 0,
          'одна': False,
          'значение': None},
         {'формы': ['--help', '-?'],
          'out': 'Usage: tar [OPTION...] [FILE]...\n'
                 "GNU 'tar' saves many files together into a single tape or disk archive, and can\n"
                 'restore individual files from the archive.\n'
                 '\n'
                 'Examples:\n'
                 '  tar -cf archive.tar foo bar  # Create archive.tar from files foo and bar.\n'
                 '  tar -tvf archive.tar         # List all files in archive.tar verbosely.\n'
                 '  tar -xf archive.tar          # Extract all files from archive.tar.\n'
                 '\n'
                 ' Main operation mode:\n'
                 '\n'
                 '  -c, --create               create a new archive\n'
                 '  -t, --list                 list the contents of an archive\n'
                 '  -x, --extract, --get       extract files from an archive\n'
                 '\n'
                 ' Local file name selection:\n'
                 '\n'
                 '  -C, --directory=DIR        change to directory DIR\n'
                 '      --exclude=PATTERN      exclude files, given as a PATTERN\n'
                 '\n'
                 ' Overwrite control:\n'
                 '\n'
                 "  -k, --keep-old-files       don't replace existing files when extracting,\n"
                 '                             treat them as errors\n'
                 '      --overwrite            overwrite existing files when extracting\n'
                 '\n'
                 ' Select output stream:\n'
                 '\n'
                 '  -O, --to-stdout            extract files to standard output\n'
                 '\n'
                 ' Handling of file attributes:\n'
                 '\n'
                 '      --no-same-owner        extract files as yourself (default for ordinary\n'
                 '                             users)\n'
                 '  -p, --preserve-permissions, --same-permissions\n'
                 '                             extract information about file permissions\n'
                 '                             (default for superuser)\n'
                 '\n'
                 ' Device selection and switching:\n'
                 '\n'
                 '  -f, --file=ARCHIVE         use archive file or device ARCHIVE\n'
                 '\n'
                 ' Compression options:\n'
                 '\n'
                 '  -a, --auto-compress        use archive suffix to determine the compression\n'
                 '                             program\n'
                 '  -j, --bzip2                filter the archive through bzip2\n'
                 '  -J, --xz                   filter the archive through xz\n'
                 '  -z, --gzip, --gunzip, --ungzip   filter the archive through gzip\n'
                 '\n'
                 ' File name transformations:\n'
                 '\n'
                 '      --strip-components=NUMBER   strip NUMBER leading components from file\n'
                 '                             names on extraction\n'
                 '\n'
                 ' Informative output:\n'
                 '\n'
                 '  -v, --verbose              verbosely list files processed\n'
                 '\n'
                 ' Other options:\n'
                 '\n'
                 '  -?, --help                 give this help list\n'
                 '      --usage                give a short usage message\n'
                 '      --version              print program version\n',
          'err': '',
          'код': 0,
          'одна': False,
          'значение': None}],
 'gzip': [{'формы': ['-V', '--version'],
           'out': 'gzip 1.12\n'
                  'Copyright (C) 2018 Free Software Foundation, Inc.\n'
                  'Copyright (C) 1993 Jean-loup Gailly.\n'
                  'This is free software.  You may redistribute copies of it under the terms of\n'
                  'the GNU General Public License <https://www.gnu.org/licenses/gpl.html>.\n'
                  'There is NO WARRANTY, to the extent permitted by law.\n'
                  '\n'
                  'Written by Jean-loup Gailly.\n',
           'err': '',
           'код': 0,
           'одна': False,
           'значение': None},
          {'формы': ['-h', '--help'],
           'out': 'Usage: gzip [OPTION]... [FILE]...\n'
                  'Compress or uncompress FILEs (by default, compress FILES in-place).\n'
                  '\n'
                  'Mandatory arguments to long options are mandatory for short options too.\n'
                  '\n'
                  '  -c, --stdout      write on standard output, keep original files unchanged\n'
                  '  -d, --decompress  decompress\n'
                  '  -f, --force       force overwrite of output file and compress links\n'
                  '  -h, --help        give this help\n'
                  "  -k, --keep        keep (don't delete) input files\n"
                  '  -l, --list        list compressed file contents\n'
                  '  -n, --no-name     do not save or restore the original name and timestamp\n'
                  '  -N, --name        save or restore the original name and timestamp\n'
                  '  -q, --quiet       suppress all warnings\n'
                  '  -r, --recursive   operate recursively on directories\n'
                  '  -t, --test        test compressed file integrity\n'
                  '  -v, --verbose     verbose mode\n'
                  '  -V, --version     display version number\n'
                  '  -1, --fast        compress faster\n'
                  '  -9, --best        compress better\n'
                  '\n'
                  'With no FILE, or when FILE is -, read standard input.\n'
                  '\n'
                  'Report bugs to <bug-gzip@gnu.org>.\n',
           'err': '',
           'код': 0,
           'одна': False,
           'значение': None}],
 'gunzip': [{'формы': ['-V', '--version'],
             'out': 'gunzip (gzip) 1.12\n'
                    'Copyright (C) 2007, 2011-2018 Free Software Foundation, Inc.\n'
                    'This is free software.  You may redistribute copies of it under the terms of\n'
                    'the GNU General Public License <https://www.gnu.org/licenses/gpl.html>.\n'
                    'There is NO WARRANTY, to the extent permitted by law.\n'
                    '\n'
                    'Written by Paul Eggert.\n',
             'err': '',
             'код': 0,
             'одна': False,
             'значение': None},
            {'формы': ['-h', '--help'],
             'out': 'Usage: /usr/bin/gunzip [OPTION]... [FILE]...\n'
                    'Uncompress FILEs (by default, in-place).\n'
                    '\n'
                    'Mandatory arguments to long options are mandatory for short options too.\n'
                    '\n'
                    '  -c, --stdout      write on standard output, keep original files unchanged\n'
                    '  -f, --force       force overwrite of output file and compress links\n'
                    "  -k, --keep        keep (don't delete) input files\n"
                    '  -l, --list        list compressed file contents\n'
                    '  -n, --no-name     do not save or restore the original name and timestamp\n'
                    '  -N, --name        save or restore the original name and timestamp\n'
                    '  -q, --quiet       suppress all warnings\n'
                    '  -r, --recursive   operate recursively on directories\n'
                    '  -t, --test        test compressed file integrity\n'
                    '  -v, --verbose     verbose mode\n'
                    '      --help        display this help and exit\n'
                    '      --version     display version information and exit\n'
                    '\n'
                    'With no FILE, or when FILE is -, read standard input.\n'
                    '\n'
                    'Report bugs to <bug-gzip@gnu.org>.\n',
             'err': '',
             'код': 0,
             'одна': False,
             'значение': None}],
 'zcat': [{'формы': ['-V', '--version'],
           'out': 'zcat (gzip) 1.12\n'
                  'Copyright (C) 2007, 2011-2018 Free Software Foundation, Inc.\n'
                  'This is free software.  You may redistribute copies of it under the terms of\n'
                  'the GNU General Public License <https://www.gnu.org/licenses/gpl.html>.\n'
                  'There is NO WARRANTY, to the extent permitted by law.\n'
                  '\n'
                  'Written by Paul Eggert.\n',
           'err': '',
           'код': 0,
           'одна': False,
           'значение': None},
          {'формы': ['-h', '--help'],
           'out': 'Usage: /usr/bin/zcat [OPTION]... [FILE]...\n'
                  'Uncompress FILEs to standard output.\n'
                  '\n'
                  '  -f, --force       force; read compressed data even from a terminal\n'
                  '  -l, --list        list compressed file contents\n'
                  '  -q, --quiet       suppress all warnings\n'
                  '  -r, --recursive   operate recursively on directories\n'
                  '  -t, --test        test compressed file integrity\n'
                  '  -v, --verbose     verbose mode\n'
                  '      --help        display this help and exit\n'
                  '      --version     display version information and exit\n'
                  '\n'
                  'With no FILE, or when FILE is -, read standard input.\n'
                  '\n'
                  'Report bugs to <bug-gzip@gnu.org>.\n',
           'err': '',
           'код': 0,
           'одна': False,
           'значение': None}],
 'bzip2': [{'формы': ['-V', '--version', '-L', '--license'],
            'out': '',
            'err': 'bzip2, a block-sorting file compressor.  Version 1.0.8, 13-Jul-2019.\n'
                   '   \n'
                   '   Copyright (C) 1996-2019 by Julian Seward.\n'
                   '   \n'
                   '   This program is free software; you can redistribute it and/or modify\n'
                   '   it under the terms set out in the LICENSE file, which is included\n'
                   '   in the bzip2 source distribution.\n'
                   '   \n'
                   '   This program is distributed in the hope that it will be useful,\n'
                   '   but WITHOUT ANY WARRANTY; without even the implied warranty of\n'
                   '   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the\n'
                   '   LICENSE file for more details.\n'
                   '   \n',
            'код': 0,
            'одна': False,
            'значение': None},
           {'формы': ['-h', '--help'],
            'out': '',
            'err': 'bzip2, a block-sorting file compressor.  Version 1.0.8, 13-Jul-2019.\n'
                   '\n'
                   '   usage: bzip2 [flags and input files in any order]\n'
                   '\n'
                   '   -h --help           print this message\n'
                   '   -d --decompress     force decompression\n'
                   '   -z --compress       force compression\n'
                   "   -k --keep           keep (don't delete) input files\n"
                   '   -f --force          overwrite existing output files\n'
                   '   -t --test           test compressed file integrity\n'
                   '   -c --stdout         output to standard out\n'
                   '   -q --quiet          suppress noncritical error messages\n'
                   '   -v --verbose        be verbose (a 2nd -v gives more)\n'
                   '   -L --license        display software version & license\n'
                   '   -V --version        display software version & license\n'
                   '   -s --small          use less memory (at most 2500k)\n'
                   '   -1 .. -9            set block size to 100k .. 900k\n'
                   '   --fast              alias for -1\n'
                   '   --best              alias for -9\n'
                   '\n'
                   "   If invoked as `bzip2', default action is to compress.\n"
                   "              as `bunzip2',  default action is to decompress.\n"
                   "              as `bzcat', default action is to decompress to stdout.\n"
                   '\n'
                   '   If no file names are given, bzip2 compresses or decompresses\n'
                   '   from standard input to standard output.  You can combine\n'
                   "   short flags, so `-v -4' means the same as -v4 or -4v, &c.\n"
                   '\n',
            'код': 0,
            'одна': False,
            'значение': None}],
 'bunzip2': [{'формы': ['-V', '--version', '-L', '--license'],
              'out': '',
              'err': 'bzip2, a block-sorting file compressor.  Version 1.0.8, 13-Jul-2019.\n'
                     '   \n'
                     '   Copyright (C) 1996-2019 by Julian Seward.\n'
                     '   \n'
                     '   This program is free software; you can redistribute it and/or modify\n'
                     '   it under the terms set out in the LICENSE file, which is included\n'
                     '   in the bzip2 source distribution.\n'
                     '   \n'
                     '   This program is distributed in the hope that it will be useful,\n'
                     '   but WITHOUT ANY WARRANTY; without even the implied warranty of\n'
                     '   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the\n'
                     '   LICENSE file for more details.\n'
                     '   \n',
              'код': 0,
              'одна': False,
              'значение': None},
             {'формы': ['-h', '--help'],
              'out': '',
              'err': 'bzip2, a block-sorting file compressor.  Version 1.0.8, 13-Jul-2019.\n'
                     '\n'
                     '   usage: bunzip2 [flags and input files in any order]\n'
                     '\n'
                     '   -h --help           print this message\n'
                     '   -d --decompress     force decompression\n'
                     '   -z --compress       force compression\n'
                     "   -k --keep           keep (don't delete) input files\n"
                     '   -f --force          overwrite existing output files\n'
                     '   -t --test           test compressed file integrity\n'
                     '   -c --stdout         output to standard out\n'
                     '   -q --quiet          suppress noncritical error messages\n'
                     '   -v --verbose        be verbose (a 2nd -v gives more)\n'
                     '   -L --license        display software version & license\n'
                     '   -V --version        display software version & license\n'
                     '   -s --small          use less memory (at most 2500k)\n'
                     '   -1 .. -9            set block size to 100k .. 900k\n'
                     '   --fast              alias for -1\n'
                     '   --best              alias for -9\n'
                     '\n'
                     "   If invoked as `bzip2', default action is to compress.\n"
                     "              as `bunzip2',  default action is to decompress.\n"
                     "              as `bzcat', default action is to decompress to stdout.\n"
                     '\n'
                     '   If no file names are given, bzip2 compresses or decompresses\n'
                     '   from standard input to standard output.  You can combine\n'
                     "   short flags, so `-v -4' means the same as -v4 or -4v, &c.\n"
                     '\n',
              'код': 0,
              'одна': False,
              'значение': None}],
 'bzcat': [{'формы': ['-V', '--version', '-L', '--license'],
            'out': '',
            'err': 'bzip2, a block-sorting file compressor.  Version 1.0.8, 13-Jul-2019.\n'
                   '   \n'
                   '   Copyright (C) 1996-2019 by Julian Seward.\n'
                   '   \n'
                   '   This program is free software; you can redistribute it and/or modify\n'
                   '   it under the terms set out in the LICENSE file, which is included\n'
                   '   in the bzip2 source distribution.\n'
                   '   \n'
                   '   This program is distributed in the hope that it will be useful,\n'
                   '   but WITHOUT ANY WARRANTY; without even the implied warranty of\n'
                   '   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the\n'
                   '   LICENSE file for more details.\n'
                   '   \n',
            'код': 0,
            'одна': False,
            'значение': None},
           {'формы': ['-h', '--help'],
            'out': '',
            'err': 'bzip2, a block-sorting file compressor.  Version 1.0.8, 13-Jul-2019.\n'
                   '\n'
                   '   usage: bzcat [flags and input files in any order]\n'
                   '\n'
                   '   -h --help           print this message\n'
                   '   -d --decompress     force decompression\n'
                   '   -z --compress       force compression\n'
                   "   -k --keep           keep (don't delete) input files\n"
                   '   -f --force          overwrite existing output files\n'
                   '   -t --test           test compressed file integrity\n'
                   '   -c --stdout         output to standard out\n'
                   '   -q --quiet          suppress noncritical error messages\n'
                   '   -v --verbose        be verbose (a 2nd -v gives more)\n'
                   '   -L --license        display software version & license\n'
                   '   -V --version        display software version & license\n'
                   '   -s --small          use less memory (at most 2500k)\n'
                   '   -1 .. -9            set block size to 100k .. 900k\n'
                   '   --fast              alias for -1\n'
                   '   --best              alias for -9\n'
                   '\n'
                   "   If invoked as `bzip2', default action is to compress.\n"
                   "              as `bunzip2',  default action is to decompress.\n"
                   "              as `bzcat', default action is to decompress to stdout.\n"
                   '\n'
                   '   If no file names are given, bzip2 compresses or decompresses\n'
                   '   from standard input to standard output.  You can combine\n'
                   "   short flags, so `-v -4' means the same as -v4 or -4v, &c.\n"
                   '\n',
            'код': 0,
            'одна': False,
            'значение': None}],
 'xz': [{'формы': ['-V', '--version'],
         'out': 'xz (XZ Utils) 5.4.5\nliblzma 5.4.5\n',
         'err': '',
         'код': 0,
         'одна': False,
         'значение': None},
        {'формы': ['-h', '--help'],
         'out': 'Usage: xz [OPTION]... [FILE]...\n'
                'Compress or decompress FILEs in the .xz format.\n'
                '\n'
                '  -z, --compress      force compression\n'
                '  -d, --decompress    force decompression\n'
                '  -t, --test          test compressed file integrity\n'
                '  -l, --list          list information about .xz files\n'
                "  -k, --keep          keep (don't delete) input files\n"
                '  -f, --force         force overwrite of output file and (de)compress links\n'
                "  -c, --stdout        write to standard output and don't delete input files\n"
                '  -0 ... -9           compression preset; default is 6; take compressor *and*\n'
                '                      decompressor memory usage into account before using 7-9!\n'
                '  -e, --extreme       try to improve compression ratio by using more CPU time;\n'
                '                      does not affect decompressor memory requirements\n'
                '  -T, --threads=NUM   use at most NUM threads; the default is 1; set to 0\n'
                '                      to use as many threads as there are processor cores\n'
                '  -q, --quiet         suppress warnings; specify twice to suppress errors too\n'
                '  -v, --verbose       be verbose; specify twice for even more verbose\n'
                '  -h, --help          display this short help and exit\n'
                '  -V, --version       display the version number and exit\n'
                '\n'
                'With no FILE, or when FILE is -, read standard input.\n'
                '\n'
                'Report bugs to <xz@tukaani.org> (in English or Finnish).\n'
                'XZ Utils home page: <https://tukaani.org/xz/>\n',
         'err': '',
         'код': 0,
         'одна': False,
         'значение': None}],
 'unxz': [{'формы': ['-V', '--version'],
           'out': 'xz (XZ Utils) 5.4.5\nliblzma 5.4.5\n',
           'err': '',
           'код': 0,
           'одна': False,
           'значение': None},
          {'формы': ['-h', '--help'],
           'out': 'Usage: unxz [OPTION]... [FILE]...\n'
                  'Compress or decompress FILEs in the .xz format.\n'
                  '\n'
                  '  -z, --compress      force compression\n'
                  '  -d, --decompress    force decompression\n'
                  '  -t, --test          test compressed file integrity\n'
                  '  -l, --list          list information about .xz files\n'
                  "  -k, --keep          keep (don't delete) input files\n"
                  '  -f, --force         force overwrite of output file and (de)compress links\n'
                  "  -c, --stdout        write to standard output and don't delete input files\n"
                  '  -0 ... -9           compression preset; default is 6; take compressor *and*\n'
                  '                      decompressor memory usage into account before using 7-9!\n'
                  '  -e, --extreme       try to improve compression ratio by using more CPU time;\n'
                  '                      does not affect decompressor memory requirements\n'
                  '  -T, --threads=NUM   use at most NUM threads; the default is 1; set to 0\n'
                  '                      to use as many threads as there are processor cores\n'
                  '  -q, --quiet         suppress warnings; specify twice to suppress errors too\n'
                  '  -v, --verbose       be verbose; specify twice for even more verbose\n'
                  '  -h, --help          display this short help and exit\n'
                  '  -V, --version       display the version number and exit\n'
                  '\n'
                  'With no FILE, or when FILE is -, read standard input.\n'
                  '\n'
                  'Report bugs to <xz@tukaani.org> (in English or Finnish).\n'
                  'XZ Utils home page: <https://tukaani.org/xz/>\n',
           'err': '',
           'код': 0,
           'одна': False,
           'значение': None}],
 'xzcat': [{'формы': ['-V', '--version'],
            'out': 'xz (XZ Utils) 5.4.5\nliblzma 5.4.5\n',
            'err': '',
            'код': 0,
            'одна': False,
            'значение': None},
           {'формы': ['-h', '--help'],
            'out': 'Usage: xzcat [OPTION]... [FILE]...\n'
                   'Compress or decompress FILEs in the .xz format.\n'
                   '\n'
                   '  -z, --compress      force compression\n'
                   '  -d, --decompress    force decompression\n'
                   '  -t, --test          test compressed file integrity\n'
                   '  -l, --list          list information about .xz files\n'
                   "  -k, --keep          keep (don't delete) input files\n"
                   '  -f, --force         force overwrite of output file and (de)compress links\n'
                   "  -c, --stdout        write to standard output and don't delete input files\n"
                   '  -0 ... -9           compression preset; default is 6; take compressor *and*\n'
                   '                      decompressor memory usage into account before using '
                   '7-9!\n'
                   '  -e, --extreme       try to improve compression ratio by using more CPU '
                   'time;\n'
                   '                      does not affect decompressor memory requirements\n'
                   '  -T, --threads=NUM   use at most NUM threads; the default is 1; set to 0\n'
                   '                      to use as many threads as there are processor cores\n'
                   '  -q, --quiet         suppress warnings; specify twice to suppress errors too\n'
                   '  -v, --verbose       be verbose; specify twice for even more verbose\n'
                   '  -h, --help          display this short help and exit\n'
                   '  -V, --version       display the version number and exit\n'
                   '\n'
                   'With no FILE, or when FILE is -, read standard input.\n'
                   '\n'
                   'Report bugs to <xz@tukaani.org> (in English or Finnish).\n'
                   'XZ Utils home page: <https://tukaani.org/xz/>\n',
            'err': '',
            'код': 0,
            'одна': False,
            'значение': None}],
 'zgrep': [{'формы': ['-V', '--version'],
            'out': 'zgrep (gzip) 1.12\n'
                   'Copyright (C) 2010-2018 Free Software Foundation, Inc.\n'
                   'This is free software.  You may redistribute copies of it under the terms of\n'
                   'the GNU General Public License <https://www.gnu.org/licenses/gpl.html>.\n'
                   'There is NO WARRANTY, to the extent permitted by law.\n'
                   '\n'
                   'Written by Jean-loup Gailly.\n',
            'err': '',
            'код': 0,
            'одна': False,
            'значение': None},
           {'формы': ['--help'],
            'out': 'Usage: /usr/bin/zgrep [OPTION]... [-e] PATTERN [FILE]...\n'
                   'Look for instances of PATTERN in the input FILEs, using their\n'
                   'uncompressed contents if they are compressed.\n'
                   '\n'
                   "OPTIONs are the same as for 'grep', except that the following 'grep'\n"
                   'options are not supported: --dereference-recursive (-R), --directories (-d),\n'
                   '--exclude, --exclude-from, --exclude-dir, --include, --null (-Z),\n'
                   '--null-data (-z), and --recursive (-r).\n'
                   '\n'
                   'Report bugs to <bug-gzip@gnu.org>.\n',
            'err': '',
            'код': 0,
            'одна': False,
            'значение': None}],
 '7z': [{'формы': ['-h', '--help'],
         'out': '\n'
                '7-Zip 23.01 (x64) : Copyright (c) 1999-2023 Igor Pavlov : 2023-06-20\n'
                ' 64-bit locale=C.UTF-8 Threads:2 OPEN_MAX:20000\n'
                '\n'
                'Usage: 7z <command> [<switches>...] <archive_name> [<file_names>...] [@listfile]\n'
                '\n'
                '<Commands>\n'
                '  e : Extract files from archive (without using directory names)\n'
                '  l : List contents of archive\n'
                '  t : Test integrity of archive\n'
                '  x : eXtract files with full paths\n'
                '\n'
                '<Switches>\n'
                '  -ao{a|s|t|u} : set Overwrite mode\n'
                '  -bb[0-3] : set output log level\n'
                '  -bd : disable progress indicator\n'
                '  -bs{o|e|p}{0|1|2} : set output stream for output/error/progress line\n'
                '  -m{Parameters} : set compression Method\n'
                '    -mx[N] : set compression level: -mx1 (fastest) ... -mx9 (ultra)\n'
                '  -o{Directory} : set Output directory\n'
                '  -p{Password} : set Password\n'
                '  -r[-|0] : Recurse subdirectories for name search\n'
                '  -so : write data to stdout\n'
                '  -t{Type} : Set type of archive\n'
                '  -y : assume Yes on all queries\n',
         'err': '',
         'код': 0,
         'одна': False,
         'значение': None},
        {'формы': [],
         'out': '\n'
                '7-Zip 23.01 (x64) : Copyright (c) 1999-2023 Igor Pavlov : 2023-06-20\n'
                ' 64-bit locale=C.UTF-8 Threads:2 OPEN_MAX:20000\n'
                '\n'
                'Usage: 7z <command> [<switches>...] <archive_name> [<file_names>...] [@listfile]\n'
                '\n'
                '<Commands>\n'
                '  e : Extract files from archive (without using directory names)\n'
                '  l : List contents of archive\n'
                '  t : Test integrity of archive\n'
                '  x : eXtract files with full paths\n'
                '\n'
                '<Switches>\n'
                '  -ao{a|s|t|u} : set Overwrite mode\n'
                '  -bb[0-3] : set output log level\n'
                '  -bd : disable progress indicator\n'
                '  -bs{o|e|p}{0|1|2} : set output stream for output/error/progress line\n'
                '  -m{Parameters} : set compression Method\n'
                '    -mx[N] : set compression level: -mx1 (fastest) ... -mx9 (ultra)\n'
                '  -o{Directory} : set Output directory\n'
                '  -p{Password} : set Password\n'
                '  -r[-|0] : Recurse subdirectories for name search\n'
                '  -so : write data to stdout\n'
                '  -t{Type} : Set type of archive\n'
                '  -y : assume Yes on all queries\n',
         'err': '',
         'код': 0,
         'одна': True,
         'значение': None}]}

_ТЕКСТЫ_СПРАВОК = {}
_ПРЕФИКСЫ_СПРАВОК = {}

_приложить_справки()
# ═════════════════════════ конец: версии и справки ═════════════════════════
