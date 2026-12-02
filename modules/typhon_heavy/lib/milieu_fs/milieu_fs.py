# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""
Единый файловый интерфейс для либ семейства (microimg, microread, micro3d,
h264dec, microaudio, microdrive).

Файл САМОДОСТАТОЧЕН: только stdlib, никаких зависимостей от других либ семейства.
Копируется в каждую либу целиком.

Модель — матрёшка:

    либа
      │ вызывает только это
      ▼
    ВНЕШНЯЯ ОБОЛОЧКА (SafeFileSystem)  полное покрытие питоновской ФС
      │                             учёт серотонина и кортизола
      │                             составные операции циклом
      ▼
    ВНУТРЕННЕЕ ЯДРО (Core)          17 обязательных примитивов
                                    про гормоны НЕ знает, доверенный код

Всё внедрение — через Milieu (организм + ядро ФС + режим регистра).
"""

import sys
import os
import errno
import time
import stat as _stat_mod
import random
import string

__all__ = [
    "VegetativeError", "Burnout", "CortisolOverload", "NotSupportedError",
    "MatchMode", "OpenFlags",
    "Organism", "Milieu",
    "Core", "DefaultCore",
    "SafeFileSystem", "FileObject",
    "default_milieu",
]


# ════════════════════════════════════════════════════════════════════════════
#  1. ИСКЛЮЧЕНИЯ
# ════════════════════════════════════════════════════════════════════════════

# ─────────────── ⚠ ПОТОЛКИ ОБЪЁМА ───────────────
#
# **Это НЕ защита от скрипта.** Питоновский скрипт обойдёт ядро обычными средствами — там
# есть `open`, и запретить его нечем.
#
# **Это защита ВЫЗЫВАЮЩЕГО от объёма.** Без потолков скрипт зальёт его процесс миллионом
# записей. Закрываем тот канал, за который отвечаем, и не притворяемся, что закрыли все.
#
# У Typhon потолки выключены: объём душит вегетативка, и второй ограничитель поверх неё
# сдвинул бы цены. У Python включены — там вегетативки нет вовсе.
БЕЗ_ПРЕДЕЛА = -1


class ПределПревышен(Exception):
    """Потолок объёма исчерпан.

    ⚠ Своё исключение, а не `Burnout`: выгорание означает «кончился запас организма», и
    путать его с «вызывающий не разрешил столько» нельзя — это разные вещи с разной реакцией.
    Выгорание чинят, уменьшая работу; предел — договариваясь с вызывающим.
    """


class VegetativeError(Exception):
    """
    Корень вегетативных отказов.

    КРИТИЧНО: НЕ наследуется от OSError/IOError.

    Иначе первый же `except OSError` вокруг файловой операции проглотит
    выгорание, и работа продолжится с исчерпанным бюджетом — то есть защита
    молча отключится. Направление отказа обязано быть в безопасную сторону.
    """


class Burnout(VegetativeError):
    """Серотонин исчерпан. Необратимо."""


class CortisolOverload(VegetativeError):
    """Кортизол пробил потолок: столько живой памяти одновременно нельзя."""


class NotSupportedError(Exception):
    """
    Возможность не покрыта — ГРОМКО, а не молчаливой заглушкой.

    Принцип полноты: агент, переделывающий либу, не должен ни разу попасть в
    ситуацию «объект не умеет X, сделаю как-нибудь через жопу и промолчу».
    """


# Ошибки самой ФС — СТАНДАРТНЫЕ питоновские (FileNotFoundError, IsADirectoryError,
# FileExistsError, NotADirectoryError, PermissionError, OSError). Тогда
# существующий код либ `except FileNotFoundError` продолжает работать без правок.
# Ядро обязано бросать именно их.


# ════════════════════════════════════════════════════════════════════════════
#  2. ПЕРЕЧИСЛЕНИЯ И ФЛАГИ
# ════════════════════════════════════════════════════════════════════════════

class MatchMode:
    """Регистр при сопоставлении имён с шаблоном."""
    NATIVE = "native"            # по sys.platform: win → без регистра, иначе с
    SENSITIVE = "sensitive"      # всегда с регистром
    INSENSITIVE = "insensitive"  # всегда без регистра
    DELEGATED = "delegated"      # спрашиваем match_name() у ядра

    ALL = (NATIVE, SENSITIVE, INSENSITIVE, DELEGATED)


class OpenFlags:
    """Флаги открытия. Комбинируются побитово."""
    READ = 1
    WRITE = 2
    CREATE = 4
    EXCLUSIVE = 8
    TRUNCATE = 16
    APPEND = 32


# whence для seek
SEEK_SET, SEEK_CUR, SEEK_END = 0, 1, 2


# ════════════════════════════════════════════════════════════════════════════
#  3. ОРГАНИЗМ
# ════════════════════════════════════════════════════════════════════════════
#
#  Протокол (утиная типизация, наследование не требуется):
#
#      stress(n)   -> None        серотонин вниз; исчерпан → Burnout
#      charge(n)   -> None        кортизол вверх; выше потолка → CortisolOverload
#      release(n)  -> None        кортизол вниз, С КЛЭМПОМ В НОЛЬ
#
#  Организм ВНЕДРЯЕТСЯ снаружи. Либа своего не создаёт, если ей дали чужой —
#  иначе общий кортизольный пул на прогон не соберётся.
# ════════════════════════════════════════════════════════════════════════════

class Organism:
    """
    Дефолтный организм для автономной работы либы.

    Под хостом сюда приезжает ЧУЖОЙ организм — общий на весь прогон, один на все
    либы. Память физически одна, значит и манометр обязан быть один.
    """

    # Сенсибилизация из канона: спит до порога, дальше медленно поднимает цену.
    SENSITIZATION_FLOOR = 10_000_000
    SENSITIZATION_BASE = 1.00000005

    def __init__(self, serotonin=256_000_000, cortisol_ceiling=512 * 1024 * 1024):
        if serotonin is None or serotonin < 0:
            raise ValueError(
                "серотонин обязан быть неотрицательным числом; "
                "безлимита не бывает — кортизол без потолка вырождается в "
                "монотонный серотонин и теряет себя"
            )
        if cortisol_ceiling is None or cortisol_ceiling < 0:
            raise ValueError("потолок кортизола обязан быть неотрицательным")

        self.serotonin = int(serotonin)
        self.op_num = 0
        self.cortisol = 0
        self.cortisol_peak = 0          # ТЕЛЕМЕТРИЯ, в защите не участвует
        self.cortisol_ceiling = int(cortisol_ceiling)  # ЗАСЛОНКА

    # ─── серотонин ────────────────────────────────────────────────────────
    def stress(self, n):
        """Списать серотонин. Пол — 1 единица, всегда, без исключений."""
        n = 1 if n < 1 else int(n)
        self.op_num += 1
        if self.op_num > self.SENSITIZATION_FLOOR:
            k = self.op_num - self.SENSITIZATION_FLOOR
            n = int(n * (self.SENSITIZATION_BASE ** min(k, 1_000_000)))
            if n < 1:
                n = 1
        self.serotonin -= n
        if self.serotonin <= 0:
            raise Burnout(
                "серотонин исчерпан (операций: %d)" % self.op_num
            )

    # ─── кортизол ─────────────────────────────────────────────────────────
    def charge(self, n):
        """Поднять кортизол ПЕРЕД выделением памяти."""
        if n <= 0:
            return
        n = int(n)
        c = self.cortisol + n
        if c > self.cortisol_ceiling:
            raise CortisolOverload(
                "кортизол %d + %d > потолка %d" % (self.cortisol, n, self.cortisol_ceiling)
            )
        self.cortisol = c
        if c > self.cortisol_peak:
            self.cortisol_peak = c

    def release(self, n):
        """
        Опустить кортизол ПОСЛЕ освобождения памяти.

        КЛЭМП В НОЛЬ ОБЯЗАТЕЛЕН. Без него двойной release уводит кортизол в
        минус, и следующий charge стартует с форой — то есть заряд, который
        должен был упереться в потолок, проходит. Отказ в опасную сторону.
        """
        if n <= 0:
            return
        self.cortisol -= int(n)
        if self.cortisol < 0:
            self.cortisol = 0


# ════════════════════════════════════════════════════════════════════════════
#  4. MILIEU — единый контекст внедрения
# ════════════════════════════════════════════════════════════════════════════

class Milieu:
    """
    Внутренняя среда, в которой живёт организм (milieu intérieur К. Бернара).

    Несёт ВСЕ внедряемые возможности одним объектом:
        organism    серотонин + кортизол, общий на прогон
        core        внутреннее ядро ФС
        match_mode  режим регистра при сопоставлении имён

    Почему одним объектом, а не отдельными сеттерами: организм — возможность
    тратить ресурсы, ФС — возможность трогать файлы. Одна механика, применённая
    дважды. Два раздельных сеттера позволяют поставить ФС и забыть организм —
    тогда либа поедет на своём, и общий пул не соберётся.

    Третья ось (сеть, время), если появится, ложится сюда же.
    """

    __slots__ = ("organism", "core", "match_mode", "_sfs",
                 "предел_байт", "предел_записей", "предел_операции",
                 "_передано_байт", "_записей")

    def __init__(self, organism=None, core=None, match_mode=MatchMode.NATIVE,
                 предел_байт=БЕЗ_ПРЕДЕЛА, предел_записей=БЕЗ_ПРЕДЕЛА,
                 предел_операции=БЕЗ_ПРЕДЕЛА):
        if match_mode not in MatchMode.ALL:
            raise ValueError("неизвестный match_mode: %r" % (match_mode,))

        self.organism = organism if organism is not None else Organism()
        self.core = core if core is not None else DefaultCore()
        self.match_mode = match_mode

        # ⚠ ПОТОЛКИ. По умолчанию ВЫКЛЮЧЕНЫ — см. `БЕЗ_ПРЕДЕЛА`.
        #
        # Умолчание выбрано так, чтобы поведение под Typhon не изменилось ни на единицу: там
        # объём душит вегетативка, и второй ограничитель поверх неё сдвинул бы цены,
        # закреплённые эталоном.
        self.предел_байт = предел_байт
        self.предел_записей = предел_записей
        self.предел_операции = предел_операции
        self._передано_байт = 0
        self._записей = 0

        _validate_core(self.core, match_mode)
        self._sfs = None

    def учесть_запись(self, байт):
        """Учесть запись и проверить потолки. Зовётся из единственной точки записи.

        ⚠ Порядок проверок — от частного к общему: сначала размер ОДНОЙ операции, потом
        накопленные. Так отказ называет ближайшую причину: скрипт, пытающийся записать
        гигабайт за раз, услышит про размер операции, а не про исчерпанный суммарный объём.
        """
        if self.предел_операции != БЕЗ_ПРЕДЕЛА and байт > self.предел_операции:
            raise ПределПревышен(
                "одна запись в %d байт превышает предел операции (%d). Это ограничение "
                "вызывающего, а не организма: разбейте запись или договоритесь о большем"
                % (байт, self.предел_операции))

        if self.предел_записей != БЕЗ_ПРЕДЕЛА and self._записей >= self.предел_записей:
            raise ПределПревышен(
                "исчерпан предел числа записей за прогон (%d). Это ограничение вызывающего, "
                "а не организма" % self.предел_записей)

        if self.предел_байт != БЕЗ_ПРЕДЕЛА and self._передано_байт + байт > self.предел_байт:
            raise ПределПревышен(
                "исчерпан предел объёма за прогон: записано %d, просят ещё %d, разрешено %d. "
                "Это ограничение вызывающего, а не организма"
                % (self._передано_байт, байт, self.предел_байт))

        # ⚠ Счётчики двигаются ПОСЛЕ всех проверок: иначе отвергнутая запись всё равно
        # съедала бы лимит, и скрипт, упёршийся в предел операции, терял бы ещё и объём.
        self._записей += 1
        self._передано_байт += байт

    @property
    def sfs(self):
        """Внешняя оболочка. Единственное, что вызывает либа.

        ⚠ Имя `sfs` — safe file system. `fs` занято известным сторонним пакетом
        PyFilesystem2 с похожим назначением: агент, знающий его, написал бы `fs.open_fs(...)`
        и получил отказ — причём отказ, который запутает сильнее обычного, потому что имя
        знакомое.

        `sfs` свободно и читается одинаково в обоих языках.
        """
        if self._sfs is None:
            self._sfs = SafeFileSystem(self)
        return self._sfs


def default_milieu():
    """Milieu по умолчанию: свой организм + настоящая ФС. Для автономной работы."""
    return Milieu()


_REQUIRED_PRIMITIVES = (
    # содержимое (7)
    "open", "close", "readinto", "write", "seek", "truncate", "flush",
    # пути (3)
    "normalize", "split", "join",
    # метаданные (2)
    "stat", "lstat",
    # пространство имён (5)
    "listdir", "mkdir", "rmdir", "unlink", "rename",
)


def _validate_core(core, match_mode):
    """
    Проверка ядра при установке Milieu — а не при первом вызове.

    Отказ должен прилетать в момент интеграции, когда его видит тот, кто
    ядро писал. Не через час работы в середине скрипта.
    """
    missing = [n for n in _REQUIRED_PRIMITIVES if not callable(getattr(core, n, None))]
    if missing:
        raise NotSupportedError(
            "ядро %s не реализует обязательные примитивы: %s"
            % (type(core).__name__, ", ".join(missing))
        )
    if match_mode == MatchMode.DELEGATED and not callable(getattr(core, "match_name", None)):
        raise NotSupportedError(
            "match_mode=DELEGATED требует примитива match_name(name, pattern); "
            "ядро %s его не имеет" % type(core).__name__
        )


# ════════════════════════════════════════════════════════════════════════════
#  5. ВНУТРЕННЕЕ ЯДРО
# ════════════════════════════════════════════════════════════════════════════

class Core:
    """
    Контракт внутреннего ядра. Наследование НЕ обязательно (утиная типизация) —
    класс существует как документация в машиночитаемом виде.

    Тот, кто пишет ядро, НЕ обязан читать канон вегетативки. Он пишет обычный
    файловый адаптер. Гормоны — забота оболочки.

    ═══ ОБЯЗАТЕЛЬНЫЕ (17) ═══

    Содержимое:
        open(path, flags) -> handle
        close(handle)
        readinto(handle, memoryview) -> int    МОЖЕТ вернуть меньше; 0 = EOF
        write(handle, data) -> int             МОЖЕТ записать меньше len(data)
        seek(handle, offset, whence) -> int
        truncate(handle, size)
        flush(handle)

    Пути (платформозависимы — потому здесь, а не в оболочке):
        normalize(path) -> str                 → абсолютный, ".." снят
        split(path) -> (anchor, [components])
        join(anchor, components) -> str

    Метаданные:
        stat(path)  -> dict | None             None если нет
        lstat(path) -> dict | None             без разыменования ссылки

    Пространство имён:
        listdir(path) -> [str]                 ОДИН уровень, без "." и ".."
        mkdir(path)                            ОДИН уровень, без parents
        rmdir(path)
        unlink(path)
        rename(src, dst)

    ═══ НЕОБЯЗАТЕЛЬНЫЕ ═══

        scandir(path) -> [dict]                имя+kind+size одним проходом
        is_implicitly_hidden(path) -> bool    закрыт по умолчанию, без явного правила
        symlink(target, path)
        readlink(path) -> str
        link(target, path)
        set_times(path, mtime=None, atime=None)
        disk_usage(path) -> (total, used, free)
        lock(handle, exclusive, blocking)      нужно vbdisk (shared_memory)
        unlock(handle)
        match_name(name, pattern) -> bool      для MatchMode.DELEGATED

    ═══ АСИНХРОННОЕ ЗЕРКАЛО ═══

    Постфикс _async: open_async, readinto_async, write_async, ...
    Без них асинхронная половина оболочки недоступна: read_bytes_async дёргал бы
    блокирующий примитив и вешал цикл событий.

    ═══ ФОРМАТ stat ═══

        {
          "size": int,
          "kind": "file" | "dir" | "link" | "other",
          "mtime": float | None,     изменение содержимого   (LastWriteTime)
          "atime": float | None,     последний доступ        (LastAccessTime)
          "btime": float | None,     создание, birth         (CreationTime)
          "metatime": float | None,  изменение метаданных инода (только Unix)
        }

    ctime НЕТ НАМЕРЕННО: в питоне это поле означает разное на разных системах
    (Unix — метаданные инода, Windows — время создания). Одно имя, два смысла.

    Чего ядро не знает — None, НИКОГДА выдуманное значение.

    ═══ ОШИБКИ ═══

    Ядро бросает СТАНДАРТНЫЕ питоновские: FileNotFoundError, FileExistsError,
    IsADirectoryError, NotADirectoryError, PermissionError, OSError.
    Тогда `except FileNotFoundError` в коде либ продолжает работать.
    """


class DefaultCore:
    """
    Дефолтное ядро — тонкая обёртка над настоящей ФС.

    База для относительных путей: строка или callable (для агентной ОС —
    working_dir, которая может меняться). Дёргается на каждую нормализацию;
    интерфейс её НЕ кэширует.

    НОРМАТИВНОЕ ТРЕБОВАНИЕ К РЕАЛИЗАЦИИ:
        base обязан возвращать одно и то же значение на протяжении логической
        единицы работы вызывающего. Если возвращает разное — поведение не
        определено. Интерфейс от этого не защищает и защищать не берётся:
        инвариант держит тот, кто владеет источником.

        Чем платит нарушитель:
            либа читает "model.max" → база /a → прочитано /a/model.max
            ... либа час считает ...
            хост переставил working_dir на /b
            либа пишет "model.out"  → база /b → записано /b/model.out
        Результат уехал не туда, откуда бралось исходное.
    """

    _WIN = sys.platform.startswith("win")

    _WIN_RESERVED = frozenset(
        ["CON", "PRN", "AUX", "NUL"]
        + ["COM%d" % i for i in range(1, 10)]
        + ["LPT%d" % i for i in range(1, 10)]
    )

    MAX_PATH_LEN = 32000
    MAX_COMPONENT_LEN = 255

    def __init__(self, base=None):
        self._base = base if base is not None else os.getcwd

    # ─── база ─────────────────────────────────────────────────────────────
    def _get_base(self):
        b = self._base() if callable(self._base) else self._base
        if not isinstance(b, str) or not b:
            raise ValueError("база обязана быть непустой строкой, получено %r" % (b,))
        return b

    # ─── пути ─────────────────────────────────────────────────────────────
    def normalize(self, path):
        """
        Единственная точка, где решаются ВСЕ вопросы семантики пути:
        база, "..", ".", разделители, абсолютность, платформенные выкрутасы.

        Оболочка о них не знает вовсе.
        """
        if not isinstance(path, str):
            raise TypeError("путь обязан быть строкой, получено %r" % type(path).__name__)
        if "\x00" in path:
            raise ValueError("нулевой байт в пути (обрезает строку в системных вызовах)")
        if not path:
            raise ValueError("пустой путь")

        if not self._is_absolute(path):
            path = os.path.join(self._get_base(), path)

        p = os.path.normpath(path)
        p = p.replace("\\", "/")

        if len(p) > self.MAX_PATH_LEN:
            raise ValueError("путь длиннее %d символов" % self.MAX_PATH_LEN)

        anchor, comps = self.split(p)
        for c in comps:
            self._validate_component(c)
        return p

    def _is_absolute(self, path):
        """
        ВНИМАНИЕ: "C:file.txt" и "\\file.txt" на Windows — НЕ абсолютные.
        Первое зависит от cwd-на-диск, второе от текущего диска — оба глобальное
        состояние процесса, которое мы выкинули (§2.2). Приклеиваем к базе.
        """
        if self._WIN:
            p = path.replace("\\", "/")
            if p.startswith("//"):                    # UNC: //server/share
                return True
            if len(p) >= 3 and p[1] == ":" and p[2] == "/":   # C:/...
                return True
            return False
        return path.startswith("/")

    def _validate_component(self, c):
        if not c or c == ".":
            return
        if len(c) > self.MAX_COMPONENT_LEN:
            raise ValueError("компонент пути длиннее %d: %r" % (self.MAX_COMPONENT_LEN, c[:40]))
        if not self._WIN:
            return
        # Windows: зарезервированные имена срабатывают С ЛЮБЫМ расширением.
        stem = c.split(".", 1)[0].upper()
        if stem in self._WIN_RESERVED:
            raise ValueError("зарезервированное имя Windows: %r (CON.txt — это всё ещё консоль)" % c)
        if ":" in c:
            raise ValueError("альтернативный поток данных (ADS) в имени: %r" % c)
        if c != c.rstrip(". "):
            raise ValueError("хвостовые точки/пробелы в имени: %r (Windows их молча схлопывает)" % c)

    def split(self, path):
        """path -> (anchor, [components]).  "C:/a/b" -> ("C:/", ["a","b"])"""
        p = path.replace("\\", "/")
        if self._WIN:
            if p.startswith("//"):                                  # UNC
                rest = p[2:]
                parts = rest.split("/")
                if len(parts) >= 2:
                    anchor = "//" + parts[0] + "/" + parts[1] + "/"
                    tail = parts[2:]
                    return anchor, [c for c in tail if c]
                return "//", [c for c in parts if c]
            if len(p) >= 3 and p[1] == ":" and p[2] == "/":         # C:/
                return p[:3], [c for c in p[3:].split("/") if c]
        if p.startswith("/"):
            return "/", [c for c in p[1:].split("/") if c]
        return "", [c for c in p.split("/") if c]

    def join(self, anchor, components):
        if not components:
            return anchor or "."
        tail = "/".join(components)
        if not anchor:
            return tail
        if anchor.endswith("/"):
            return anchor + tail
        return anchor + "/" + tail

    # ─── содержимое ───────────────────────────────────────────────────────
    def open(self, path, flags):
        f = 0
        if flags & OpenFlags.READ and flags & OpenFlags.WRITE:
            f |= os.O_RDWR
        elif flags & OpenFlags.WRITE:
            f |= os.O_WRONLY
        else:
            f |= os.O_RDONLY
        if flags & OpenFlags.CREATE:
            f |= os.O_CREAT
        if flags & OpenFlags.EXCLUSIVE:
            f |= os.O_EXCL
        if flags & OpenFlags.TRUNCATE:
            f |= os.O_TRUNC
        if flags & OpenFlags.APPEND:
            f |= os.O_APPEND
        if hasattr(os, "O_BINARY"):
            f |= os.O_BINARY
        return os.open(path, f, 0o666)

    def close(self, handle):
        os.close(handle)

    def readinto(self, handle, mv):
        data = os.read(handle, len(mv))
        n = len(data)
        if n:
            mv[:n] = data
        return n

    def write(self, handle, data):
        return os.write(handle, data)

    def seek(self, handle, offset, whence):
        return os.lseek(handle, offset, whence)

    def truncate(self, handle, size):
        os.ftruncate(handle, size)

    def flush(self, handle):
        os.fsync(handle)

    # ─── метаданные ───────────────────────────────────────────────────────
    def _pack_stat(self, st):
        if _stat_mod.S_ISDIR(st.st_mode):
            kind = "dir"
        elif _stat_mod.S_ISLNK(st.st_mode):
            kind = "link"
        elif _stat_mod.S_ISREG(st.st_mode):
            kind = "file"
        else:
            kind = "other"
        btime = getattr(st, "st_birthtime", None)
        if btime is None and self._WIN:
            btime = st.st_ctime
        metatime = None if self._WIN else st.st_ctime
        return {
            "size": st.st_size,
            "kind": kind,
            "mtime": st.st_mtime,
            "atime": st.st_atime,
            "btime": btime,
            "metatime": metatime,
            # Сколько имён у объекта. Нужно слою правил: файл с nlink > 1 доступен под другим
            # именем, возможно снаружи разрешённой зоны, и проверить это средствами stdlib
            # нельзя. Ядро только СООБЩАЕТ факт, решение принимает слой.
            #
            # Ядро, которое считать имена не умеет, обязано вернуть None — «не знаю», а не
            # выдуманную единицу. Это общее правило спеки (§3.3), и nlink под него подпадает.
            "nlink": getattr(st, "st_nlink", None),
        }

    def stat(self, path):
        try:
            return self._pack_stat(os.stat(path))
        except FileNotFoundError:
            return None
        except NotADirectoryError:
            return None

    def lstat(self, path):
        try:
            return self._pack_stat(os.lstat(path))
        except FileNotFoundError:
            return None
        except NotADirectoryError:
            return None

    # ─── пространство имён ────────────────────────────────────────────────
    def listdir(self, path):
        return os.listdir(path)

    def mkdir(self, path):
        os.mkdir(path)

    def rmdir(self, path):
        os.rmdir(path)

    def unlink(self, path):
        os.unlink(path)

    def rename(self, src, dst):
        os.replace(src, dst)

    # ─── необязательные ───────────────────────────────────────────────────
    def scandir(self, path):
        out = []
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        kind = "dir"
                    elif e.is_symlink():
                        kind = "link"
                    elif e.is_file(follow_symlinks=False):
                        kind = "file"
                    else:
                        kind = "other"
                    size = e.stat(follow_symlinks=False).st_size
                except OSError:
                    kind, size = "other", 0
                out.append({"name": e.name, "kind": kind, "size": size})
        return out

    def symlink(self, target, path):
        os.symlink(target, path)

    def readlink(self, path):
        return os.readlink(path)

    def link(self, target, path):
        os.link(target, path)

    def set_times(self, path, mtime=None, atime=None):
        st = os.stat(path)
        os.utime(path, (
            st.st_atime if atime is None else atime,
            st.st_mtime if mtime is None else mtime,
        ))

    def disk_usage(self, path):
        import shutil as _sh
        u = _sh.disk_usage(path)
        return (u.total, u.used, u.free)

    # ─── асинхронное зеркало ──────────────────────────────────────────────
    # Дефолтное ядро работает с настоящей ФС, которая блокирующая. Честная
    # асинхронность здесь невозможна без пула потоков; гоняем через
    # asyncio.to_thread, чтобы цикл событий не вставал.

    async def open_async(self, path, flags):
        import asyncio
        return await asyncio.to_thread(self.open, path, flags)

    async def close_async(self, handle):
        import asyncio
        return await asyncio.to_thread(self.close, handle)

    async def readinto_async(self, handle, mv):
        import asyncio
        buf = bytearray(len(mv))
        n = await asyncio.to_thread(self._readinto_raw, handle, buf)
        if n:
            mv[:n] = buf[:n]
        return n

    def _readinto_raw(self, handle, buf):
        data = os.read(handle, len(buf))
        n = len(data)
        if n:
            buf[:n] = data
        return n

    async def write_async(self, handle, data):
        import asyncio
        return await asyncio.to_thread(self.write, handle, data)

    async def seek_async(self, handle, offset, whence):
        import asyncio
        return await asyncio.to_thread(self.seek, handle, offset, whence)

    async def truncate_async(self, handle, size):
        import asyncio
        return await asyncio.to_thread(self.truncate, handle, size)

    async def flush_async(self, handle):
        import asyncio
        return await asyncio.to_thread(self.flush, handle)

    async def stat_async(self, path):
        import asyncio
        return await asyncio.to_thread(self.stat, path)

    async def lstat_async(self, path):
        import asyncio
        return await asyncio.to_thread(self.lstat, path)

    async def listdir_async(self, path):
        import asyncio
        return await asyncio.to_thread(self.listdir, path)

    async def mkdir_async(self, path):
        import asyncio
        return await asyncio.to_thread(self.mkdir, path)

    async def rmdir_async(self, path):
        import asyncio
        return await asyncio.to_thread(self.rmdir, path)

    async def unlink_async(self, path):
        import asyncio
        return await asyncio.to_thread(self.unlink, path)

    async def rename_async(self, src, dst):
        import asyncio
        return await asyncio.to_thread(self.rename, src, dst)


# ════════════════════════════════════════════════════════════════════════════
#  6. ЦЕНЫ
# ════════════════════════════════════════════════════════════════════════════

CHUNK = 1024 * 1024                 # порция чтения/записи, 1 МиБ

COST_OPEN_BASE = 1
COST_OPEN_NUM_DIV = 1000.0          # + номер_открытия / 1000
COST_OPEN_LIVE_BASE = 1.05          # + 1.05 ^ живых_хэндлов
COST_CLOSE = 1
CORTISOL_PER_HANDLE = 1024          # плоско, парно

COST_CHUNK_FLOOR = 256              # ≈1 за 4 КиБ: чтение — это работа
COST_CHUNK_ESC_MUL = 0.001
COST_CHUNK_ESC_POW = 2              # душит бездонный источник, не мешает гиганту

COST_META = 1                       # stat, exists, is_dir
COST_NAMESPACE = 2                  # mkdir, unlink, rename
COST_LISTDIR_BASE = 1
COST_LISTDIR_DIV = 16               # + N/16 за N имён

DEPTH_FLOOR = 8                     # ниже — ровно, выше — степенью
DEPTH_POW = 2

STAGE = 4096                        # квант поэтапного списания


def _depth_penalty(depth):
    """
    Штраф за глубину. Петля симлинков (a/b -> a) закручивает НАШ цикл в
    walk/rglob/copytree — кортизол её не ловит, итерации транзитные, живое не
    копится. Единственный ограничитель — цена, растущая с глубиной.
    """
    if depth <= DEPTH_FLOOR:
        return 1
    return (depth - DEPTH_FLOOR + 1) ** DEPTH_POW


def _chunk_cost(index):
    return COST_CHUNK_FLOOR + int((index * COST_CHUNK_ESC_MUL) ** COST_CHUNK_ESC_POW)


# ════════════════════════════════════════════════════════════════════════════
#  7. СОПОСТАВЛЕНИЕ С ШАБЛОНОМ
# ════════════════════════════════════════════════════════════════════════════
#
#  СОБСТВЕННЫЙ матчер, а НЕ fnmatch.
#
#  fnmatch.translate строит регулярку и отдаёт её питоновскому `re` с
#  бэктрекингом — то есть поверх обхода дерева накладывается ещё и ReDoS.
#  Здесь двухуказательный алгоритм: worst case O(n*m), экспоненты нет вовсе.
#
#  `**` ВЫКЛЮЧЕН (см. _check_pattern): комбинаторный взрыв на глубоком дереве.
#  Кому нужен рекурсивный обход — есть walk, он платит штраф за глубину.
# ════════════════════════════════════════════════════════════════════════════

def _wildcard_match(name, pat, fold):
    if fold:
        name = name.lower()
        pat = pat.lower()
    n, p = 0, 0
    star_p, star_n = -1, -1
    ln, lp = len(name), len(pat)

    while n < ln:
        if p < lp and pat[p] == "[":
            end = _class_end(pat, p)
            if end != -1:
                if _class_match(pat, p, end, name[n]):
                    n += 1
                    p = end + 1
                    continue
                if star_p >= 0:
                    star_n += 1
                    n = star_n
                    p = star_p + 1
                    continue
                return False
        if p < lp and (pat[p] == name[n] or pat[p] == "?"):
            n += 1
            p += 1
        elif p < lp and pat[p] == "*":
            star_p = p
            star_n = n
            p += 1
        elif star_p >= 0:
            star_n += 1
            n = star_n
            p = star_p + 1
        else:
            return False

    while p < lp and pat[p] == "*":
        p += 1
    return p == lp


def _class_end(pat, i):
    j = i + 1
    if j < len(pat) and pat[j] == "!":
        j += 1
    if j < len(pat) and pat[j] == "]":
        j += 1
    while j < len(pat) and pat[j] != "]":
        j += 1
    return j if j < len(pat) else -1


def _class_match(pat, start, end, ch):
    i = start + 1
    neg = False
    if i < end and pat[i] == "!":
        neg = True
        i += 1
    hit = False
    while i < end:
        if i + 2 < end and pat[i + 1] == "-":
            if pat[i] <= ch <= pat[i + 2]:
                hit = True
            i += 3
        else:
            if pat[i] == ch:
                hit = True
            i += 1
    return hit != neg


def _check_pattern(pat):
    if "**" in pat:
        raise NotSupportedError(
            "рекурсивный glob ('**', rglob, recursive=True) выключен: "
            "комбинаторный взрыв на глубоком дереве плюс ReDoS от построения "
            "регулярки. Используйте walk — он платит штраф за глубину"
        )
    if "\\" in pat:
        raise NotSupportedError(
            "в шаблонах разделитель только '/': на Windows '\\' одновременно "
            "разделитель пути и escape в шаблоне, честно разобрать невозможно"
        )


# ════════════════════════════════════════════════════════════════════════════
#  8. ФАЙЛОВЫЙ ОБЪЕКТ
# ════════════════════════════════════════════════════════════════════════════

class FileObject:
    """
    То, что возвращает SafeFileSystem.open(). Обычный питоновский протокол — чтобы
    код либ (`with open(...) as f: f.read(4096)`) не переписывать.

    Текстовый режим и буферизация живут ЗДЕСЬ, в оболочке. Ядро остаётся
    байтовым.
    """

    def __init__(self, fs, handle, path, mode, encoding=None, errors="strict",
                 newline=None, text=False):
        self._fs = fs
        self._h = handle
        self._path = path
        self._mode = mode
        self._enc = encoding or "utf-8"
        self._errors = errors
        self._newline = newline
        self._text = text
        self._closed = False
        self._chunk_no = 0
        self._pending = b""          # остаток для readline в байтовом режиме

    # ─── свойства ─────────────────────────────────────────────────────────
    @property
    def closed(self):
        return self._closed

    @property
    def name(self):
        return self._path

    @property
    def mode(self):
        return self._mode

    def fileno(self):
        raise NotSupportedError(
            "сырой дескриптор наружу не выдаётся: через него можно обойти учёт"
        )

    def _check(self):
        if self._closed:
            raise ValueError("операция над закрытым файлом: %s" % self._path)

    # ─── чтение ───────────────────────────────────────────────────────────
    def read(self, size=-1):
        self._check()
        if size is None or size < 0:
            data = self._read_all()
        else:
            data = self._read_n(size)
        if self._text:
            return self._decode(data)
        return data

    def _read_all(self):
        parts = []
        total = 0
        org = self._fs._org
        core = self._fs._core
        try:
            while True:
                self._chunk_no += 1
                org.stress(_chunk_cost(self._chunk_no))
                buf = bytearray(CHUNK)
                n = core.readinto(self._h, memoryview(buf))
                if n == 0:
                    break
                org.charge(n)
                total += n
                parts.append(bytes(buf[:n]))
        except BaseException:
            # частично накопленное освобождаем — либа его не получит
            org.release(total)
            raise
        if self._pending:
            parts.insert(0, self._pending)
            self._pending = b""
        return b"".join(parts)

    def _read_n(self, size):
        if self._pending:
            if len(self._pending) >= size:
                out, self._pending = self._pending[:size], self._pending[size:]
                return out
            head, self._pending = self._pending, b""
        else:
            head = b""
        need = size - len(head)
        parts = [head] if head else []
        total = 0
        org = self._fs._org
        core = self._fs._core
        try:
            while need > 0:
                self._chunk_no += 1
                org.stress(_chunk_cost(self._chunk_no))
                take = CHUNK if need > CHUNK else need
                buf = bytearray(take)
                n = core.readinto(self._h, memoryview(buf))
                if n == 0:
                    break
                org.charge(n)
                total += n
                parts.append(bytes(buf[:n]))
                need -= n
        except BaseException:
            org.release(total)
            raise
        return b"".join(parts)

    def readinto(self, mv):
        """Чтение в чужой буфер: память уже выделена либой, кортизол не наш."""
        self._check()
        if self._text:
            raise NotSupportedError("readinto недоступен в текстовом режиме")
        mv = memoryview(mv).cast("B")
        got = 0
        if self._pending:
            k = min(len(self._pending), len(mv))
            mv[:k] = self._pending[:k]
            self._pending = self._pending[k:]
            got += k
            if got == len(mv):
                return got
        self._chunk_no += 1
        self._fs._org.stress(_chunk_cost(self._chunk_no))
        got += self._fs._core.readinto(self._h, mv[got:])
        return got

    def readline(self, limit=-1):
        self._check()
        sep = b"\n"
        while True:
            i = self._pending.find(sep)
            if i >= 0:
                line, self._pending = self._pending[:i + 1], self._pending[i + 1:]
                return self._decode(line) if self._text else line
            if 0 <= limit <= len(self._pending):
                line, self._pending = self._pending[:limit], self._pending[limit:]
                return self._decode(line) if self._text else line
            self._chunk_no += 1
            self._fs._org.stress(_chunk_cost(self._chunk_no))
            buf = bytearray(CHUNK)
            n = self._fs._core.readinto(self._h, memoryview(buf))
            if n == 0:
                line, self._pending = self._pending, b""
                return self._decode(line) if self._text else line
            self._pending += bytes(buf[:n])

    def readlines(self):
        out = []
        while True:
            ln = self.readline()
            if not ln:
                break
            out.append(ln)
        return out

    def __iter__(self):
        return self

    def __next__(self):
        ln = self.readline()
        if not ln:
            raise StopIteration
        return ln

    def _decode(self, data):
        s = data.decode(self._enc, self._errors)
        if self._newline is None:
            s = s.replace("\r\n", "\n").replace("\r", "\n")
        return s

    # ─── запись ───────────────────────────────────────────────────────────
    def write(self, data):
        self._check()
        if self._text:
            if not isinstance(data, str):
                raise TypeError("в текстовом режиме пишется str")
            if self._newline in (None, "\n"):
                pass
            elif self._newline:
                data = data.replace("\n", self._newline)
            data = data.encode(self._enc, self._errors)
        elif isinstance(data, str):
            raise TypeError("в байтовом режиме пишутся bytes")

        mv = memoryview(data).cast("B")
        total = len(mv)
        # ⚠ ПОТОЛКИ проверяются ЗДЕСЬ — в единственной точке, через которую проходят все
        # записи: `write_bytes`, `write_text`, `append_bytes` и прямая работа с объектом файла
        # сходятся сюда.
        #
        # ДО цикла, а не внутри: объём известен целиком, и отказ приходит прежде, чем половина
        # данных уже записана. Отказ на середине оставил бы файл в состоянии, которого автор
        # скрипта не заказывал.
        self._fs._m.учесть_запись(total)
        off = 0
        while off < total:
            self._chunk_no += 1
            self._fs._org.stress(_chunk_cost(self._chunk_no))
            end = off + CHUNK
            if end > total:
                end = total
            # короткая запись — норма, крутим цикл
            while off < end:
                n = self._fs._core.write(self._h, bytes(mv[off:end]))
                if n <= 0:
                    raise OSError(errno.EIO, "запись вернула %d" % n, self._path)
                off += n
        return total

    def writelines(self, lines):
        for ln in lines:
            self.write(ln)

    # ─── позиция ──────────────────────────────────────────────────────────
    def seek(self, offset, whence=SEEK_SET):
        self._check()
        self._fs._org.stress(COST_META)
        self._pending = b""
        return self._fs._core.seek(self._h, offset, whence)

    def tell(self):
        self._check()
        self._fs._org.stress(COST_META)
        pos = self._fs._core.seek(self._h, 0, SEEK_CUR)
        return pos - len(self._pending)

    def truncate(self, size=None):
        self._check()
        self._fs._org.stress(COST_NAMESPACE)
        if size is None:
            size = self._fs._core.seek(self._h, 0, SEEK_CUR)
        self._fs._core.truncate(self._h, size)
        return size

    def flush(self):
        if self._closed:
            return
        self._fs._org.stress(COST_META)
        self._fs._core.flush(self._h)

    # ─── закрытие ─────────────────────────────────────────────────────────
    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._fs._core.close(self._h)
        finally:
            # разряд кортизола и снятие с учёта — ВСЕГДА, даже если close упал
            self._fs._forget_handle(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __del__(self):
        try:
            if not self._closed:
                self.close()
        except BaseException:
            pass


# ════════════════════════════════════════════════════════════════════════════
#  9. ВНЕШНЯЯ ОБОЛОЧКА
# ════════════════════════════════════════════════════════════════════════════

# ─────────────── ⚠ УЗКИЙ НАБОР ДЛЯ ФАСАДА ───────────────
#
# Верхняя оболочка даёт 72 операции — от `read_bytes` до `mmap`, `sendfile`, `glob`,
# `copytree`, `make_archive`. **Фасаду разрешено опираться только на список ниже.**
#
# Зачем ограничение, если остальное работает:
#
#     фасад переносим     потребитель, поднимающий свой файловый слой, повторяет
#                         тринадцать операций, а не семьдесят две
#     видно границу       сейчас автор фасада видит «полное покрытие питоновской ФС»
#                         и может опереться на экзотику, которой в другом слое не будет
#
# Остальные 59 операций — РАСШИРЕНИЕ. Они работают под Typhon и, вероятно, будут работать у
# потребителя, но опираться на них фасад не вправе: сломается при переносе, и виноват будет
# автор фасада, а не тот, кто слой писал.
#
# ⚠ Состав выведен по двум живым фасадам — эталонному и microimg, — а не назначен: взято то,
# без чего они не обходятся, плюс ориентир потребителя. Совпало полностью, кроме имени
# `append` (у нас `append_bytes`).
# Методы объекта файла, который возвращает `open`. Часть того же договора.
НАБОР_ОБЪЕКТА_ФАЙЛА = ("read", "readinto", "write", "seek", "tell", "flush", "close")

НАБОР_ДЛЯ_ФАСАДА = (
    # содержимое целиком
    "read_bytes", "write_bytes", "append_bytes",
    "read_text", "write_text",
    # содержимое кусками — через объект файла, который возвращает `open`
    #
    # ⚠ `close`, `read`, `write` живут на ОБЪЕКТЕ ФАЙЛА, а не на оболочке. Первая версия
    # списка вписала их сюда наугад — сторож поймал сразу, и это ровно то, ради чего он и
    # написан: договор, разошедшийся с кодом, хуже отсутствующего.
    "open",
    # сведения
    "size", "exists", "is_dir", "listdir",
    # каталоги и имена
    "mkdir", "rmdir", "remove", "rename",
)


def проверить_набор(оболочка=None):
    """Убедиться, что узкий набор целиком реализован. Сторож структурой, а не памятью.

    ⚠ Нужен потому, что список выше — договор с автором фасада, и договор, который однажды
    разойдётся с кодом, хуже отсутствующего: фасад обопрётся на обещанное и сломается.
    """
    цель = оболочка if оболочка is not None else SafeFileSystem
    нет = [и for и in НАБОР_ДЛЯ_ФАСАДА if not hasattr(цель, и)]
    if нет:
        raise NotSupportedError(
            "узкий набор для фасада неполон: нет %s. Список НАБОР_ДЛЯ_ФАСАДА — договор с "
            "автором фасада, и расходиться с кодом он не вправе" % ", ".join(нет))
    # Объект файла проверяется отдельно: его методы живут не на оболочке.
    нет_у_файла = [и for и in НАБОР_ОБЪЕКТА_ФАЙЛА if not hasattr(FileObject, и)]
    if нет_у_файла:
        raise NotSupportedError(
            "у объекта файла нет %s — а он часть того же договора" % ", ".join(нет_у_файла))
    return True


# ⚠ ИМЯ `SafeFileSystem`, а не `FileSystem`.
#
# Наружу имя класса не видно — агент его не пишет никогда. Правка ради внутренней опрятности:
# читатель кода спотыкался о `sfs` рядом с `FileSystem`.
#
# Столкновений нет: в стандартной библиотеке `FileSystem` отсутствует, а в сторонних
# (`pyarrow.fs.FileSystem`, `fsspec.AbstractFileSystem`) это классы внутри пакетов, а не
# глобальные имена. С `fs` было иначе — там имя занято на уровне `import`, и это создавало
# ложные ожидания.
class SafeFileSystem:
    """
    Единственное, что вызывает либа.

    Правила, по которым написан каждый публичный метод:

      1. normalize аргумента-пути — ОДИН раз, на входе. Дальше работаем
         списком компонентов, строковой арифметики нет.
      2. Составная операция = цикл в оболочке, списание НА КАЖДОЙ ИТЕРАЦИИ.
         Пробросить copytree в ядро одним вызовом нельзя: тогда гормоны
         спишутся один раз на сто тысяч файлов, и вегетативка выключится.
      3. Каждый charge парен release'у через try/finally. Без исключений.
      4. Непокрытое → NotSupportedError, громко.
    """

    def __init__(self, milieu):
        self._m = milieu
        self._org = milieu.organism
        self._core = milieu.core
        self._open_count = 0
        self._live = {}                 # id(FileObject) -> FileObject
        self._fold = self._resolve_fold(milieu.match_mode)

    # ─── служебное ────────────────────────────────────────────────────────
    def _resolve_fold(self, mode):
        if mode == MatchMode.SENSITIVE:
            return False
        if mode == MatchMode.INSENSITIVE:
            return True
        if mode == MatchMode.NATIVE:
            return sys.platform.startswith("win")
        return None                     # DELEGATED

    def _match(self, name, pattern):
        if self._fold is None:
            return bool(self._core.match_name(name, pattern))
        return _wildcard_match(name, pattern, self._fold)

    def _stress(self, amount):
        """
        Поэтапное списание.

        Цена открытия при 700 живых хэндлах ≈ 1e9 — если списать одной суммой,
        выгорание случится ПОСЛЕ того, как работа сделана. Режем на кванты,
        чтобы Burnout прилетел вовремя.
        """
        amount = int(amount)
        if amount < 1:
            amount = 1
        while amount > STAGE:
            self._org.stress(STAGE)
            amount -= STAGE
        self._org.stress(amount)

    def _n(self, path):
        """Нормализация — единственное, что оболочка делает с путём."""
        return self._core.normalize(path)

    def _opt(self, name):
        fn = getattr(self._core, name, None)
        if not callable(fn):
            raise NotSupportedError(
                "ядро %s не реализует необязательный примитив %s()"
                % (type(self._core).__name__, name)
            )
        return fn

    def _forget_handle(self, fo):
        if self._live.pop(id(fo), None) is not None:
            self._org.release(CORTISOL_PER_HANDLE)
            self._org.stress(COST_CLOSE)

    def close_all(self):
        """Принудительное закрытие всего живого. Вызывается при сносе прогона."""
        for fo in list(self._live.values()):
            try:
                fo.close()
            except BaseException:
                pass

    @property
    def open_handles(self):
        return len(self._live)

    # ══════════════════════════════════════════════════════════════════════
    #  ОТКРЫТИЕ
    # ══════════════════════════════════════════════════════════════════════

    def open(self, path, mode="rb", encoding=None, errors="strict", newline=None):
        """
        Цена: 1 + номер_открытия/1000 + 1.03^живых_хэндлов, поэтапно.
        Кортизол: 1024 на живой хэндл, плоско, парно.

        Смерть на ~335 живых хэндлах (при базе 256M; при множителе ×4 — ~363).
        РАНЬШЕ EMFILE: Linux soft 1024, Windows CRT 512. Умираем на своей цене,
        а не на чужой заслонке.

        Основание 1.05, а не 1.03: с 1.03 смерть наступает на 536 живых, что уже
        пробивает виндовый лимит 512, а с множителем — 583.
        """
        p = self._n(path)
        flags, text = _parse_mode(mode)

        self._open_count += 1
        cost = (COST_OPEN_BASE
                + self._open_count / COST_OPEN_NUM_DIV
                + COST_OPEN_LIVE_BASE ** len(self._live))
        self._stress(cost)

        self._org.charge(CORTISOL_PER_HANDLE)
        try:
            h = self._core.open(p, flags)
        except BaseException:
            self._org.release(CORTISOL_PER_HANDLE)
            raise

        fo = FileObject(self, h, p, mode, encoding, errors, newline, text)
        self._live[id(fo)] = fo
        return fo

    async def open_async(self, path, mode="rb", encoding=None, errors="strict",
                         newline=None):
        p = self._n(path)
        flags, text = _parse_mode(mode)
        self._open_count += 1
        cost = (COST_OPEN_BASE
                + self._open_count / COST_OPEN_NUM_DIV
                + COST_OPEN_LIVE_BASE ** len(self._live))
        self._stress(cost)
        self._org.charge(CORTISOL_PER_HANDLE)
        try:
            h = await self._opt("open_async")(p, flags)
        except BaseException:
            self._org.release(CORTISOL_PER_HANDLE)
            raise
        fo = FileObject(self, h, p, mode, encoding, errors, newline, text)
        self._live[id(fo)] = fo
        return fo

    # ══════════════════════════════════════════════════════════════════════
    #  СОДЕРЖИМОЕ ЦЕЛИКОМ
    # ══════════════════════════════════════════════════════════════════════

    def read_bytes(self, path):
        f = self.open(path, "rb")
        try:
            return f.read()
        finally:
            f.close()

    def read_text(self, path, encoding="utf-8", errors="strict", newline=None):
        f = self.open(path, "r", encoding=encoding, errors=errors, newline=newline)
        try:
            return f.read()
        finally:
            f.close()

    def write_bytes(self, path, data):
        f = self.open(path, "wb")
        try:
            return f.write(data)
        finally:
            f.close()

    def write_text(self, path, data, encoding="utf-8", errors="strict", newline=None):
        f = self.open(path, "w", encoding=encoding, errors=errors, newline=newline)
        try:
            return f.write(data)
        finally:
            f.close()

    def append_bytes(self, path, data):
        """
        Отдельным методом намеренно: в FAT нет append, и эмуляция через
        read-modify-write на большом файле — заряд кортизола на весь файл.
        Пусть ядро решает, как сделать дёшево.
        """
        f = self.open(path, "ab")
        try:
            return f.write(data)
        finally:
            f.close()

    async def read_bytes_async(self, path):
        f = await self.open_async(path, "rb")
        try:
            return await _read_all_async(self, f)
        finally:
            f.close()

    async def write_bytes_async(self, path, data):
        f = await self.open_async(path, "wb")
        try:
            return await _write_async(self, f, data)
        finally:
            f.close()

    # ══════════════════════════════════════════════════════════════════════
    #  МЕТАДАННЫЕ
    # ══════════════════════════════════════════════════════════════════════

    def stat(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        st = self._core.stat(p)
        if st is None:
            raise FileNotFoundError(errno.ENOENT, "нет такого файла", p)
        return st

    def lstat(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        st = self._core.lstat(p)
        if st is None:
            raise FileNotFoundError(errno.ENOENT, "нет такого файла", p)
        return st

    def exists(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        return self._core.stat(p) is not None

    def lexists(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        return self._core.lstat(p) is not None

    def is_file(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        st = self._core.stat(p)
        return st is not None and st["kind"] == "file"

    def is_dir(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        st = self._core.stat(p)
        return st is not None and st["kind"] == "dir"

    def is_link(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        st = self._core.lstat(p)
        return st is not None and st["kind"] == "link"

    def size(self, path):
        return self.stat(path)["size"]

    def mtime(self, path):
        return self.stat(path)["mtime"]

    def atime(self, path):
        return self.stat(path)["atime"]

    def btime(self, path):
        return self.stat(path)["btime"]

    def set_times(self, path, mtime=None, atime=None):
        p = self._n(path)
        self._org.stress(COST_NAMESPACE)
        return self._opt("set_times")(p, mtime, atime)

    def samefile(self, a, b):
        """
        Тождество файлов — НИКОГДА сравнением строк.

        file.txt и file.txt. на Windows — один файл. File.TXT и file.txt — один.
        PROGRA~1 и Program Files — один. Юникод NFC/NFD — на macOS один файл, на
        Linux два разных.
        """
        sa, sb = self.stat(a), self.stat(b)
        return (sa["size"] == sb["size"]
                and sa["mtime"] == sb["mtime"]
                and sa["kind"] == sb["kind"]
                and self._n(a) == self._n(b))

    def disk_usage(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        return self._opt("disk_usage")(p)

    def chmod(self, path, mode):
        raise NotSupportedError(
            "прав доступа в виртуальной ФС нет; эмулировать их — врать. "
            "Если либа на них опирается, это надо решать отдельно"
        )

    chown = chmod

    # ══════════════════════════════════════════════════════════════════════
    #  ПРОСТРАНСТВО ИМЁН
    # ══════════════════════════════════════════════════════════════════════

    def listdir(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        names = self._core.listdir(p)
        self._stress(COST_LISTDIR_BASE + len(names) / COST_LISTDIR_DIV)
        self._org.charge(_names_bytes(names))
        return names

    def scandir(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        fn = getattr(self._core, "scandir", None)
        if callable(fn):
            entries = fn(p)
        else:
            entries = []
            for name in self._core.listdir(p):
                self._org.stress(COST_META)
                st = self._core.lstat(self._child(p, name)) or {}
                entries.append({"name": name,
                                "kind": st.get("kind", "other"),
                                "size": st.get("size", 0)})
        self._stress(COST_LISTDIR_BASE + len(entries) / COST_LISTDIR_DIV)
        self._org.charge(_names_bytes([e["name"] for e in entries]) + 64 * len(entries))
        return entries

    def mkdir(self, path):
        p = self._n(path)
        self._org.stress(COST_NAMESPACE)
        self._core.mkdir(p)

    def makedirs(self, path, exist_ok=False):
        """Составная: создать каталог и недостающих предков. Списание НА КАЖДОМ уровне.

        ⚠ **Идём ОТ ЛИСТА ВВЕРХ, а не от корня вниз.**

        Прежняя версия проверяла каждый уровень начиная с корня файловой системы — и падала
        на первом же: предки рабочей папки под закрытым умолчанием СКРЫТЫ, `stat` на них даёт
        «нет такого файла».

            правила: [[рабочая_папка, "rw"]]
            makedirs(рабочая_папка + "/a/b")  →  FileNotFoundError: '/tmp'

        Скрипт не мог создать вложенную папку даже там, где ему разрешено. В тестах слоя это
        не было видно: каталоги стенда создаются в обход слоя, через `os.makedirs`.

        Подъём заканчивается на существующем каталоге или на границе объявленного пути.
        При закрытом по умолчанию родителе создать корень правила можно обычным `mkdir`.
        Явно скрытого родителя и остальные запреты по-прежнему проверяет слой правил.
        """
        p = self._n(path)
        anchor, comps = self._core.split(p)

        implicitly_hidden = getattr(self._core, 'is_implicitly_hidden', None)
        создать = []
        уровень = len(comps)
        while уровень > 0:
            self._stress(COST_NAMESPACE * _depth_penalty(уровень))
            cur = self._core.join(anchor, comps[:уровень])
            if создать and implicitly_hidden is not None and implicitly_hidden(cur):
                break
            st = self._core.stat(cur)
            if st is not None:
                if st["kind"] != "dir":
                    raise NotADirectoryError(errno.ENOTDIR, "не директория", cur)
                break
            создать.append(cur)
            уровень -= 1

        if not создать:
            # Всё уже есть — поведение прежнее.
            if not exist_ok:
                raise FileExistsError(errno.EEXIST, "уже существует", p)
            return

        # ⚠ Создаём СВЕРХУ ВНИЗ: родитель раньше ребёнка. Каждый `mkdir` идёт через слой
        # правил, как и прежде — мимо правил каталоги не создаются.
        for cur in reversed(создать):
            try:
                self._core.mkdir(cur)
            except FileExistsError:
                # Параллельный вызов уже создал этот уровень. Проверяем тип через те же правила.
                if cur == p and not exist_ok:
                    raise
                st = self._core.stat(cur)
                if st is None or st['kind'] != 'dir':
                    raise

    def rmdir(self, path):
        p = self._n(path)
        self._org.stress(COST_NAMESPACE)
        self._core.rmdir(p)

    def removedirs(self, path):
        p = self._n(path)
        anchor, comps = self._core.split(p)
        for i in range(len(comps), 0, -1):
            self._stress(COST_NAMESPACE * _depth_penalty(i))
            cur = self._core.join(anchor, comps[:i])
            try:
                self._core.rmdir(cur)
            except OSError:
                break

    def remove(self, path):
        p = self._n(path)
        self._org.stress(COST_NAMESPACE)
        self._core.unlink(p)

    unlink = remove

    def rename(self, src, dst):
        s, d = self._n(src), self._n(dst)
        self._org.stress(COST_NAMESPACE)
        self._core.rename(s, d)

    replace = rename

    def renames(self, src, dst):
        d = self._n(dst)
        anchor, comps = self._core.split(d)
        if len(comps) > 1:
            self.makedirs(self._core.join(anchor, comps[:-1]), exist_ok=True)
        self.rename(src, dst)
        try:
            self.removedirs(self._parent(self._n(src)))
        except OSError:
            pass

    def truncate(self, path, size):
        f = self.open(path, "r+b")
        try:
            f.truncate(size)
        finally:
            f.close()

    def touch(self, path, exist_ok=True):
        p = self._n(path)
        if self._core.stat(p) is not None:
            if not exist_ok:
                raise FileExistsError(errno.EEXIST, "уже существует", p)
            self._org.stress(COST_NAMESPACE)
            fn = getattr(self._core, "set_times", None)
            if callable(fn):
                fn(p, time.time(), time.time())
            return
        self.open(path, "xb").close()

    # ─── ссылки ───────────────────────────────────────────────────────────
    def symlink(self, target, path):
        self._org.stress(COST_NAMESPACE)
        self._opt("symlink")(target, self._n(path))

    def readlink(self, path):
        p = self._n(path)
        self._org.stress(COST_META)
        return self._opt("readlink")(p)

    def link(self, target, path):
        self._org.stress(COST_NAMESPACE)
        self._opt("link")(self._n(target), self._n(path))

    def realpath(self, path, max_hops=64):
        """
        Разыменование ссылок покомпонентно.

        ШТРАФ ЗА ГЛУБИНУ ОБЯЗАТЕЛЕН: петля (a/b -> a) закручивает НАШ цикл,
        кортизол её не ловит — итерации транзитные, живое не копится.
        Единственный ограничитель — растущая цена. Гибнет на ней.
        """
        p = self._n(path)
        readlink = getattr(self._core, "readlink", None)
        if not callable(readlink):
            return p
        anchor, comps = self._core.split(p)
        out = []
        hops = 0
        i = 0
        while i < len(comps):
            self._stress(COST_META * _depth_penalty(len(out) + hops + 1))
            out.append(comps[i])
            cur = self._core.join(anchor, out)
            st = self._core.lstat(cur)
            if st is not None and st["kind"] == "link":
                hops += 1
                if hops > max_hops:
                    raise OSError(errno.ELOOP, "слишком много ссылок", p)
                tgt = readlink(cur)
                if self._core.split(tgt)[0]:
                    anchor, out = self._core.split(self._core.normalize(tgt))
                else:
                    out.pop()
                    out.extend(self._core.split(tgt)[1])
            i += 1
        return self._core.join(anchor, out)

    # ══════════════════════════════════════════════════════════════════════
    #  ОБХОД
    # ══════════════════════════════════════════════════════════════════════

    def walk(self, top, topdown=True, onerror=None, followlinks=False):
        """
        Обход дерева. Итеративный, со штрафом за глубину.

        Отдаёт (dirpath, dirnames, filenames) — как os.walk.
        """
        root = self._n(top)
        stack = [(root, 0)]
        while stack:
            cur, depth = stack.pop()
            self._stress(COST_META * _depth_penalty(depth))
            try:
                if not followlinks and self.lstat(cur).get("kind") == "link":
                    continue
                entries = self.scandir(cur)
            except OSError as e:
                if onerror is not None:
                    onerror(e)
                continue
            # entries — ТРАНЗИТ оболочки: заряжен в scandir, освобождаем сами
            try:
                dirs, files = [], []
                for e in entries:
                    if e["kind"] == "dir":
                        dirs.append(e["name"])
                    elif e["kind"] == "link" and followlinks:
                        st = self._core.stat(self._child(cur, e["name"]))
                        (dirs if st and st["kind"] == "dir" else files).append(e["name"])
                    else:
                        files.append(e["name"])
            finally:
                self._org.release(_names_bytes([e["name"] for e in entries])
                                  + 64 * len(entries))
            yield cur, dirs, files
            for d in dirs:
                stack.append((self._child(cur, d), depth + 1))

    def glob(self, pattern, root=None, recursive=False):
        """
        Одноуровневые `*`, `?`, `[...]`. Рекурсивный `**` ВЫКЛЮЧЕН.

        Матчер собственный, двухуказательный — fnmatch.translate строит
        регулярку и отдаёт её `re` с бэктрекингом, то есть поверх обхода дерева
        накладывается ReDoS.

        Шаблон режем сами (в нём звёздочки, нормализовать нельзя — §5.3,
        разделитель в шаблонах только "/"). Но ПУТЕВУЮ часть — всё до первого
        компонента со звёздочкой — отдаём core.normalize: абсолютность и
        платформенные выкрутасы не наше дело.
        """
        if recursive:
            raise NotSupportedError("recursive=True выключен; используйте walk")
        _check_pattern(pattern)

        parts = [c for c in pattern.split("/") if c not in ("", ".")]
        magic = "*?["
        first = next((i for i, c in enumerate(parts)
                      if any(ch in c for ch in magic)), None)

        if first is None:
            # звёздочек нет вовсе — обычная проверка существования
            p = self._n(pattern if root is None else _plain_join(root, pattern))
            self._org.stress(COST_META)
            return [p] if self._core.stat(p) is not None else []

        head = "/".join(parts[:first])
        if root is not None:
            head = _plain_join(root, head) if head else root
        elif pattern.startswith("/") or pattern.startswith("\\"):
            head = "/" + head
        base = self._n(head if head else ".")

        results = [base]
        for depth, part in enumerate(parts[first:], 1):
            self._stress(COST_META * _depth_penalty(depth))
            nxt = []
            has_magic = any(ch in part for ch in magic)
            for d in results:
                if not has_magic:
                    cand = self._child(d, part)
                    self._org.stress(COST_META)
                    if self._core.stat(cand) is not None:
                        nxt.append(cand)
                    continue
                try:
                    names = self.listdir(d)
                except OSError:
                    continue
                try:
                    for name in names:
                        self._stress(1 + (len(name) + len(part)) // 8)  # посимвольно
                        if self._match(name, part):
                            nxt.append(self._child(d, name))
                finally:
                    self._org.release(_names_bytes(names))   # транзит оболочки
            results = nxt
            if not results:
                break
        return results

    def iglob(self, pattern, root=None, recursive=False):
        return iter(self.glob(pattern, root, recursive))

    def rglob(self, *a, **k):
        raise NotSupportedError(
            "рекурсивный glob выключен: комбинаторный взрыв плюс ReDoS. "
            "Используйте walk — он платит штраф за глубину"
        )

    # ══════════════════════════════════════════════════════════════════════
    #  КОПИРОВАНИЕ И УДАЛЕНИЕ ДЕРЕВЬЕВ
    # ══════════════════════════════════════════════════════════════════════

    def copyfileobj(self, fsrc, fdst, length=CHUNK):
        """
        Транзитный буфер — НАША забота: заряжаем и освобождаем сами,
        обязательно через try/finally.
        """
        total = 0
        self._org.charge(length)
        try:
            while True:
                buf = fsrc.read(length)
                if not buf:
                    break
                fdst.write(buf)
                total += len(buf)
                self._org.release(len(buf))   # прочитанное отдали дальше
        finally:
            self._org.release(length)
        return total

    def copyfile(self, src, dst):
        s, d = self._n(src), self._n(dst)
        if s == d:
            raise OSError(errno.EINVAL, "источник и приёмник совпадают", s)
        fs_ = self.open(s, "rb")
        try:
            fd = self.open(d, "wb")
            try:
                return self.copyfileobj(fs_, fd)
            finally:
                fd.close()
        finally:
            fs_.close()

    def copy(self, src, dst):
        d = self._n(dst)
        if self.is_dir(d):
            d = self._child(d, self._basename(self._n(src)))
        self.copyfile(src, d)
        return d

    def copy2(self, src, dst):
        d = self.copy(src, dst)
        try:
            st = self.stat(src)
            self.set_times(d, st["mtime"], st["atime"])
        except NotSupportedError:
            pass
        return d

    def copystat(self, src, dst):
        st = self.stat(src)
        self.set_times(dst, st["mtime"], st["atime"])

    def copymode(self, src, dst):
        raise NotSupportedError("прав доступа в виртуальной ФС нет")

    def copytree(self, src, dst, dirs_exist_ok=False):
        """Составная: рекурсия развёрнута в цикл, списание на каждом шаге."""
        s = self._n(src)
        d = self._n(dst)
        s_anchor, s_comps = self._core.split(s)
        d_anchor, d_comps = self._core.split(d)

        self.makedirs(d, exist_ok=dirs_exist_ok)
        for cur, dirs, files in self.walk(s):
            _, cur_comps = self._core.split(cur)
            rel = cur_comps[len(s_comps):]              # разность СПИСКОВ
            target = self._core.join(d_anchor, d_comps + rel)
            self._stress(COST_NAMESPACE * _depth_penalty(len(rel) + 1))
            if self._core.stat(target) is None:
                self._core.mkdir(target)
            for name in files:
                self.copy2(self._child(cur, name),
                           self._core.join(d_anchor, d_comps + rel + [name]))
        return d

    def rmtree(self, path, ignore_errors=False):
        """Снизу вверх: сначала файлы, потом директории."""
        p = self._n(path)
        order = []
        for cur, dirs, files in self.walk(p):
            order.append((cur, files))
        for cur, files in reversed(order):
            for name in files:
                self._stress(COST_NAMESPACE)
                try:
                    self._core.unlink(self._child(cur, name))
                except OSError:
                    if not ignore_errors:
                        raise
            self._stress(COST_NAMESPACE)
            try:
                self._core.rmdir(cur)
            except OSError:
                if not ignore_errors:
                    raise

    def move(self, src, dst):
        try:
            self.rename(src, dst)
            return self._n(dst)
        except OSError as ошибка:
            # ⚠ Откат на «скопировать и удалить» — ТОЛЬКО при переносе между носителями.
            #
            # Было `except OSError: pass`, а `PermissionError` — частный случай `OSError`.
            # То есть отказ переноса ПО ПРАВИЛАМ проглатывался, и `move` шёл в обход той
            # самой проверки: копировал видимое и удалял исходное.
            #
            # ⚠ Дыра СПАЛА СЛУЧАЙНО: откат начинается с `makedirs`, а тот падал на скрытых
            # предках рабочей папки. Починка `makedirs` в одиночку её бы открыла — поэтому
            # обе правки сделаны в одном заходе.
            #
            # `EXDEV` — единственная причина, ради которой откат и существует: разные
            # носители, `rename` между ними невозможен физически. Всё прочее пробрасывается.
            if ошибка.errno != errno.EXDEV:
                raise
        s = self._n(src)
        if self.is_dir(s):
            d = self.copytree(s, dst)
            self.rmtree(s)
            return d
        d = self.copy2(s, dst)
        self.remove(s)
        return d

    # ══════════════════════════════════════════════════════════════════════
    #  ВРЕМЕННЫЕ ФАЙЛЫ
    # ══════════════════════════════════════════════════════════════════════

    _TMP_CHARS = string.ascii_lowercase + string.digits

    def mkstemp(self, suffix="", prefix="tmp", dir=None):
        d = self._n(dir) if dir is not None else self._n(".")
        for _ in range(1000):
            self._org.stress(COST_NAMESPACE)
            name = prefix + "".join(random.choice(self._TMP_CHARS) for _ in range(8)) + suffix
            p = self._child(d, name)
            try:
                return self.open(p, "x+b"), p
            except FileExistsError:
                continue
        raise FileExistsError(errno.EEXIST, "не удалось подобрать имя", d)

    def mkdtemp(self, suffix="", prefix="tmp", dir=None):
        d = self._n(dir) if dir is not None else self._n(".")
        for _ in range(1000):
            self._org.stress(COST_NAMESPACE)
            name = prefix + "".join(random.choice(self._TMP_CHARS) for _ in range(8)) + suffix
            p = self._child(d, name)
            try:
                self._core.mkdir(p)
                return p
            except FileExistsError:
                continue
        raise FileExistsError(errno.EEXIST, "не удалось подобрать имя", d)

    def mktemp(self, *a, **k):
        raise NotSupportedError("mktemp — гонка by design; используйте mkstemp")

    # ══════════════════════════════════════════════════════════════════════
    #  БЛОКИРОВКИ (необязательные; нужны vbdisk: shared_memory между процессами)
    # ══════════════════════════════════════════════════════════════════════

    def lock(self, fileobj, exclusive=True, blocking=True):
        self._org.stress(COST_META)
        return self._opt("lock")(fileobj._h, exclusive, blocking)

    def unlock(self, fileobj):
        self._org.stress(COST_META)
        return self._opt("unlock")(fileobj._h)

    # ══════════════════════════════════════════════════════════════════════
    #  ЗАПРЕЩЁННОЕ — ГРОМКО
    # ══════════════════════════════════════════════════════════════════════

    def mmap(self, *a, **k):
        raise NotSupportedError("mmap обходит учёт чтения полностью и не виртуализуется")

    def sendfile(self, *a, **k):
        raise NotSupportedError("zero-copy ядра не виртуализуется; копируйте через copyfileobj")

    def getcwd(self):
        return self._opt("run_directory")()

    def chdir(self, path):
        self._org.stress(COST_META)
        self._opt("change_run_directory")(self._n(path))

    def abspath(self, path):
        return self._n(path)

    def expanduser(self, *a, **k):
        raise NotSupportedError("зависит от окружения процесса")

    expandvars = expanduser

    def which(self, *a, **k):
        raise NotSupportedError("поиск исполняемых в PATH — не файловая операция")

    def make_archive(self, *a, **k):
        raise NotSupportedError(
            "сам открывает файлы мимо учёта; работайте с архивами через "
            "файловый объект: zipfile.ZipFile(fs.open(path, 'rb'))"
        )

    unpack_archive = make_archive

    # ─── чистые операции над путями: их в объекте НЕТ ─────────────────────
    # join/split/basename/dirname/splitext — операции над СТРОКАМИ, диска не
    # касаются. Либа делает их сама. Ниже — только внутренние помощники
    # оболочки, работающие через примитивы ядра.

    def _child(self, parent, name):
        anchor, comps = self._core.split(parent)
        return self._core.join(anchor, comps + [name])

    def _parent(self, path):
        anchor, comps = self._core.split(path)
        return self._core.join(anchor, comps[:-1])

    def _basename(self, path):
        comps = self._core.split(path)[1]
        return comps[-1] if comps else ""


# ════════════════════════════════════════════════════════════════════════════
#  10. ПОМОЩНИКИ
# ════════════════════════════════════════════════════════════════════════════

def _parse_mode(mode):
    """Питоновский mode → (флаги ядра, текстовый ли режим)."""
    text = "b" not in mode
    flags = 0
    if "r" in mode:
        flags |= OpenFlags.READ
        if "+" in mode:
            flags |= OpenFlags.WRITE
    elif "w" in mode:
        flags |= OpenFlags.WRITE | OpenFlags.CREATE | OpenFlags.TRUNCATE
        if "+" in mode:
            flags |= OpenFlags.READ
    elif "a" in mode:
        flags |= OpenFlags.WRITE | OpenFlags.CREATE | OpenFlags.APPEND
        if "+" in mode:
            flags |= OpenFlags.READ
    elif "x" in mode:
        flags |= OpenFlags.WRITE | OpenFlags.CREATE | OpenFlags.EXCLUSIVE
        if "+" in mode:
            flags |= OpenFlags.READ
    else:
        raise ValueError("неизвестный режим: %r" % mode)
    return flags, text


def _plain_join(a, b):
    """Склейка ДО нормализации: разделитель в шаблонах только "/" (§5.3)."""
    if not b:
        return a
    return a.rstrip("/") + "/" + b


def _names_bytes(names):
    """Живая память под возвращаемый список имён."""
    return sum(len(n) * 4 + 56 for n in names) + 64


async def _read_all_async(fs, fo):
    core, org = fs._core, fs._org
    readinto = fs._opt("readinto_async")
    parts, total = [], 0
    try:
        while True:
            fo._chunk_no += 1
            org.stress(_chunk_cost(fo._chunk_no))
            buf = bytearray(CHUNK)
            n = await readinto(fo._h, memoryview(buf))
            if n == 0:
                break
            org.charge(n)
            total += n
            parts.append(bytes(buf[:n]))
    except BaseException:
        org.release(total)          # try/finally ОБЯЗАТЕЛЕН: в async про него забывают
        raise
    return b"".join(parts)


async def _write_async(fs, fo, data):
    org = fs._org
    write = fs._opt("write_async")
    mv = memoryview(data).cast("B")
    total, off = len(mv), 0
    while off < total:
        fo._chunk_no += 1
        org.stress(_chunk_cost(fo._chunk_no))
        end = min(off + CHUNK, total)
        while off < end:
            n = await write(fo._h, bytes(mv[off:end]))
            if n <= 0:
                raise OSError(errno.EIO, "запись вернула %d" % n, fo._path)
            off += n
    return total
