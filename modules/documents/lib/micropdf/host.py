# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core_host — дверь хоста: контракт и подстановка.

Либа сама во внешний мир не ходит (файлы, окружение, соседние библиотеки,
замки потоков) — она просит у двери. Хозяин подставляет свою дверь
`set_host(дверь)`; без этого работает дверь по умолчанию на stdlib
(`host_default`), которая грузится лениво — при первом обращении, не при
импорте либы. Дверь одна на процесс (на либу); её методы обязаны быть
потокобезопасными, в том числе без GIL.

Контракт — `HostMethods`: утиный, наследовать не обязательно, либа зовёт
методы по именам. Необязательные помечены «(опц.)»: либа проверяет их
наличие и без них работает (без соседних библиотек — без их умений, без
замков — в одном потоке).
"""


class HostMethods(object):
    """Описание двери: какие методы зовёт либа.

    Ошибки внешнего мира — не падение либы: list_dir отдаёт [], stat —
    None, read_bytes бросает OSError (вызывающий понимает «нет файла»).
    """

    def platform(self):
        """-> "linux" | "windows" | "darwin" | иное. Выбор системных папок
        шрифтов."""
        raise NotImplementedError

    def env(self, name):
        """Переменная окружения -> str | None (MICRODOC_FONTS)."""
        raise NotImplementedError

    def home(self):
        """Домашняя папка пользователя -> str ("" — нет). Папки шрифтов
        пользователя."""
        raise NotImplementedError

    def list_dir(self, path):
        """Папка -> [(имя, это_папка, это_файл)]; нет или нет прав — []."""
        raise NotImplementedError

    def real_path(self, path):
        """Канонический путь (раскрытые ссылки) — для дедупликации обхода."""
        raise NotImplementedError

    def stat(self, path):
        """-> (размер в байтах, время изменения, int) | None — нет файла."""
        raise NotImplementedError

    def read_bytes(self, path, offset=0, length=None):
        """Байты файла (кусок с offset длиной length; None — до конца);
        нет файла или нет прав — OSError."""
        raise NotImplementedError

    def font_registry(self):
        """(опц.) Windows: шрифты из реестра -> [(имя, путь)]; иначе []."""
        raise NotImplementedError

    def font_dirs(self):
        """(опц.) Папки шрифтов ОС -> [путь, …] по порядку поиска. Есть —
        либа ищет только в них (и в папках вызывающего font_sources(dirs=)),
        нет — в папках ОС по документации (Linux: XDG и ~/.fonts; Windows:
        %WINDIR%\\Fonts и папка пользователя; macOS: Library/Fonts)."""
        raise NotImplementedError

    def font_exts(self):
        """(опц.) Расширения файлов-шрифтов -> (".ttf", …). Нет — .ttf,
        .otf, .ttc, .otc, .woff."""
        raise NotImplementedError

    def library(self, name):
        """(опц.) Соседняя библиотека семейства по имени -> модуль | None.
        Нужны (все необязательны — без них либа работает, теряя умение):
        microimg — раскодирование картинок (JPEG, EMF/WMF, SVG, GIF…) и
        растр векторных вставок; microplotlib — набор формул (OMML, LaTeX);
        microdocx — профили оформления ГОСТ при создании DOCX."""
        raise NotImplementedError

    def warn(self, warning):
        """(опц.) Нефатальное предупреждение либы (экземпляр Warning, текст
        по-английски) — например, SVG положен в pptx без растра. Дверь
        решает, куда его деть; нет метода — предупреждение не выводится."""
        raise NotImplementedError

    def regex(self, pattern, flags=0):
        """(опц.) Шаблон-строка ОТ ВЫЗЫВАЮЩЕГО (правило автоформата) ->
        скомпилированный объект с методами search / finditer / sub, как у
        re. Хозяин даёт движок без катастрофического возврата; сама либа
        чужие шаблоны не компилирует. Нет метода — строку не принять:
        передайте уже скомпилированный объект."""
        raise NotImplementedError

    def lock(self, name):
        """(опц.) Именованный ПОВТОРНО ВХОДИМЫЙ замок -> объект менеджера
        контекста; одно имя — один и тот же замок. Им защищены общие кеши
        либы (шрифты, ленивые таблицы). Нет метода — либа считает, что
        зовут из одного потока."""
        raise NotImplementedError


#: Подставленная дверь (одна на процесс); None — по умолчанию.
_HOST_SLOT = [None]


def set_host(host):
    """Подставить дверь хоста (None — вернуть дверь по умолчанию)."""
    _HOST_SLOT[0] = host


def get_host():
    """Текущая дверь; по умолчанию — host_default (грузится лениво; импорт
    модуля Python выполняет один раз и под своим замком, поэтому дверь по
    умолчанию одна и та же во всех потоках)."""
    host = _HOST_SLOT[0]
    if host is None:
        from .host_default import DEFAULT_HOST as host
    return host


def host_or_default(host):
    return host if host is not None else get_host()


def host_library(name):
    """Соседняя библиотека через дверь (метод library необязателен)."""
    fn = getattr(get_host(), "library", None)
    return fn(name) if fn is not None else None


def host_warn(warning):
    """Предупреждение через дверь (метод warn необязателен)."""
    fn = getattr(get_host(), "warn", None)
    if fn is not None:
        fn(warning)


def locked(lock):
    """Декоратор: функция исполняется под замком `lock` (HostLock)."""
    def wrap(fn):
        def run(*args, **kwargs):
            with lock:
                return fn(*args, **kwargs)
        run.__name__ = fn.__name__
        run.__qualname__ = getattr(fn, "__qualname__", fn.__name__)
        run.__doc__ = fn.__doc__
        run.__wrapped__ = fn
        return run
    return wrap


class _NoLock(object):
    """Замок двери без метода lock: один поток."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_NO_LOCK = _NoLock()


class HostLock(object):
    """Именованный замок двери, взятый лениво: `with FONTS_LOCK: …`.
    Дверь сменили — замок берётся у новой."""

    __slots__ = ("name", "_host", "_lock")

    def __init__(self, name):
        self.name = name
        self._host = None
        self._lock = None

    def _get(self):
        host = get_host()
        if host is not self._host:
            fn = getattr(host, "lock", None)
            self._lock = fn(self.name) if fn is not None else _NO_LOCK
            self._host = host
        return self._lock

    def __enter__(self):
        lock = self._get()
        lock.__enter__()
        return lock

    def __exit__(self, *exc):
        return self._lock.__exit__(*exc)


#: Замок шрифтовой подсистемы (повторно входимый): индекс, грани, кеши
#: глифов и штампов, ширины. Один на подсистему — входы зовут друг друга.
FONTS_LOCK = HostLock("microdoc.fonts")
fonts_locked = locked(FONTS_LOCK)
