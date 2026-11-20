# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семантика пути — одна на весь пакет.

⚠ ЗАЧЕМ ОТДЕЛЬНО. До 0.5.0 «абсолютный путь» означал «начинается с `/`» в пяти
местах (правила, обёртка доступа, база хоста, место прогона, достраивание имени
в движке), и каждое решало это само. На Windows ни одно не принимало `C:/…`, и
песочница не собиралась вовсе. Теперь все пять спрашивают здесь.

## Форма — как у TyphonHeavy (`milieu_fs.Core.normalize`)

Нормализованный путь — прямые косые черты, корень одного из трёх видов:

    /a/b                 корень `/`             POSIX; на Windows — виртуальные
                                                точки вызывающего (каталог вложений)
    C:/a/b               корень `C:/`           только Windows; буква — заглавная
    //сервер/ресурс/a    корень `//сервер/ресурс/`   только Windows (UNC)

Корень пишется с хвостовой чертой (`/`, `C:/`, `//с/р/`), прочие пути — без.

⚠ Стиль выбирает ВЫЗЫВАЮЩИЙ (`windows=`), модуль ОС не спрашивает: всё, что
узнаётся о машине, узнаётся через дверь хоста (`HostMethods.path_style`), а не
через `os` здесь — правило системы, где живёт копия. На POSIX `C:/x` —
обычный относительный путь, а обратная черта — обычный символ имени, как в
любой POSIX-системе.

## Windows: что отвергается

Путь, который ОС поняла бы иначе, чем строка, — дыра в правилах доступа:
правило написано на одно имя, а ОС откроет другое. Такие пути ОТВЕРГАЮТСЯ
(`normalize` даёт None — «нет такого»), а не чинятся: своя починка разошлась бы
с тем, что сделает ОС.

    C:x, C:              путь от текущей папки ДИСКА — глобальное состояние
                         процесса, которого у нас нет
    \\\\?\\…, \\\\.\\…     пути устройств и «как есть» — мимо всей нормализации ОС
    //сервер             UNC без ресурса
    CON, NUL, COM1, …    устройства — с любым расширением: `CON.txt` — консоль
    имя:поток            альтернативный поток NTFS — спрятанный файл в имени
    «имя.» «имя »        хвостовые точки и пробелы ОС молча срезает: `тайна.`
                         открыл бы `тайна` мимо правила на `тайна.`
    СЕКРЕ~1              короткое имя 8.3 — второе имя того же каталога
    < > " | ? *          запрещены в именах; `?` и `*` — шаблоны ОС
    управляющие символы  запрещены в именах

Регистр на Windows не различается: сравнение — по `key()`.

⚠ ПРАВКА TyphonHeavy. Его `fs_rules` (копия у нас — `fs_rules.py`) требует, чтобы
нормализованный путь начинался с `/`, а его же `Core.normalize` на Windows отдаёт
`C:/…`: у TyphonHeavy тот же дефект. Правка `fs_rules` — вторая локальная правка
копии, и она должна уйти туда.
"""

from __future__ import annotations

import re

#: Пределы — как у TyphonHeavy (`milieu_fs.Core`).
MAX_PATH_LEN = 32000
MAX_COMPONENT_LEN = 255

_ЗАРЕЗЕРВИРОВАННЫЕ = frozenset(
    ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
    + [f"COM{i}" for i in range(1, 10)] + [f"LPT{i}" for i in range(1, 10)]
    # Надстрочные цифры Windows тоже считает номерами портов.
    + [f"COM{c}" for c in "¹²³"] + [f"LPT{c}" for c in "¹²³"]
)
_ЗАПРЕЩЁННЫЕ = frozenset('<>:"|?*') | frozenset(chr(i) for i in range(32))
#: Короткое имя 8.3: до шести знаков, тильда, номер, расширение до трёх.
_КОРОТКОЕ = re.compile(r"^[^.~]{1,6}~[0-9]{1,6}(\.[^.]{0,3})?$")
_ДИСК = re.compile(r"^[A-Za-z]:")


class Style:
    """Стиль путей. Неизменяемый; сравнивается по значению."""

    __slots__ = ("windows",)

    def __init__(self, windows: bool) -> None:
        if not isinstance(windows, bool):
            # ⚠ Без умолчания «по ОС»: стиль знает вызывающий (дверь хоста).
            raise TypeError(f"стиль путей задаётся явно: windows=True/False, а не {windows!r}")
        object.__setattr__(self, "windows", windows)

    def __setattr__(self, *_):
        raise AttributeError("Style неизменяем")

    def __eq__(self, other):
        return isinstance(other, Style) and other.windows == self.windows

    def __hash__(self):
        return hash(self.windows)

    def __repr__(self):
        return f"Style(windows={self.windows})"

    # -- разбор ------------------------------------------------------------

    def _черты(self, путь: str) -> str:
        return путь.replace("\\", "/") if self.windows else путь

    def split(self, путь: str) -> tuple[str, list[str]] | None:
        """Путь → (корень, звенья). Корень `""` — путь относительный.

        None — путь Windows, который ОС поняла бы не так, как строка
        (`C:x`, `\\\\?\\…`, UNC без ресурса).
        """
        p = self._черты(путь)
        if self.windows:
            if p.startswith("//"):
                if p.startswith(("//?/", "//./")):
                    return None
                части = p[2:].split("/")
                if len(части) < 2 or not части[0] or not части[1]:
                    return None
                корень = f"//{части[0]}/{части[1]}/"
                return корень, [з for з in части[2:] if з]
            if _ДИСК.match(p):
                if len(p) == 2 or p[2] != "/":
                    return None                     # C: и C:x — от текущей папки диска
                return p[0].upper() + ":/", [з for з in p[3:].split("/") if з]
        if p.startswith("/"):
            return "/", [з for з in p.split("/") if з]
        return "", [з for з in p.split("/") if з]

    def is_absolute(self, путь: str) -> bool:
        разбор = self.split(путь) if isinstance(путь, str) else None
        return разбор is not None and разбор[0] != ""

    def join(self, каталог: str, имя: str) -> str:
        """Склеить каталог и имя. Корни уже кончаются чертой."""
        if not каталог:
            return имя
        return каталог + имя if каталог.endswith("/") else f"{каталог}/{имя}"

    # -- нормализация --------------------------------------------------------

    def normalize(self, путь: str, место: str, *, trusted: bool = False) -> str | None:
        """Путь агента → абсолютный нормализованный. None — путь заведомо мусор.

        ⚠ ЕДИНСТВЕННАЯ нормализация во всей цепочке. Слой правил сам её не
        делает и отвергает сырой путь громкой ошибкой.

        Выше корня подняться нельзя: `/../etc` — это `/etc`, `C:/../x` — `C:/x`,
        как в обычной системе. Через `..` с одного диска на другой не попасть:
        корень у пути один.

        `trusted=True` - путь ХОСТА (база, место прогона), не агента: короткие
        имена 8.3 в нём законны (`C:/Users/RUNNER~1/…` из `tempfile`). Правило
        против коротких имён - защита от агента, обходящего правило на длинное
        имя; хост сам задаёт правила. Звенья `место` не проверяются вовсе: оно
        уже нормализовано хостом.
        """
        if not isinstance(путь, str) or "\x00" in путь or len(путь) > MAX_PATH_LEN:
            return None
        разбор = self.split(путь)
        if разбор is None:
            return None
        корень, звенья = разбор
        итог: list[str] = []
        if not корень:
            основа = self.split(место) if isinstance(место, str) else None
            if основа is None or not основа[0]:
                return None
            корень, итог = основа[0], list(основа[1])
        for звено in звенья:
            if звено == ".":
                continue
            if звено == "..":
                if итог:
                    итог.pop()
                continue
            if not self.valid_component(звено, короткие=not trusted):
                return None
            итог.append(звено)
        return корень + "/".join(итог)

    def valid_component(self, звено: str, *, короткие: bool = True) -> bool:
        """Годится ли звено в имя. На Windows — всё из списка в шапке модуля.

        `короткие=False` - не отвергать короткие имена 8.3 (пути хоста)."""
        if not звено or len(звено) > MAX_COMPONENT_LEN:
            return False
        if not self.windows:
            return "/" not in звено
        if _ЗАПРЕЩЁННЫЕ & set(звено):
            return False
        if звено != звено.rstrip(". "):
            return False
        основа = звено.split(".", 1)[0].rstrip(" ").upper()
        if основа in _ЗАРЕЗЕРВИРОВАННЫЕ:
            return False
        if короткие and _КОРОТКОЕ.match(звено):
            return False
        return True

    # -- части нормализованного пути ------------------------------------------

    def parent(self, полный: str) -> str:
        корень, звенья = self.split(полный)
        return корень + "/".join(звенья[:-1])

    def name(self, полный: str) -> str:
        корень, звенья = self.split(полный)
        return звенья[-1] if звенья else корень

    def prefixes(self, полный: str) -> list[str]:
        """Все пути от корня до самого пути: `C:/a/b` → `C:/`, `C:/a`, `C:/a/b`."""
        корень, звенья = self.split(полный)
        итог = [корень]
        for номер in range(1, len(звенья) + 1):
            итог.append(корень + "/".join(звенья[:номер]))
        return итог

    def key(self, путь: str) -> str:
        """Ключ сравнения: на Windows регистр не различается."""
        return путь.casefold() if self.windows else путь

    def inside(self, путь: str, корень_области: str) -> bool:
        """Лежит ли нормализованный путь в области (или совпадает с ней).

        Граница — по разделителю: `C:/data` не накрывает `C:/data_x`.
        """
        п, к = self.key(путь), self.key(корень_области)
        if п == к:
            return True
        return п.startswith(к if к.endswith("/") else к + "/")


POSIX = Style(False)
WINDOWS = Style(True)
