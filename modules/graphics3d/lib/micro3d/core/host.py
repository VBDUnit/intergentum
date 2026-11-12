# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.host — дверь хоста (АРХ_ШРИФТЫ §2.1–§2.2): ЕДИНСТВЕННЫЙ путь библиотеки к миру за её
аргументами ради шрифтов — папки, файлы, настройки, платформа. Перенос устройства `host.py` /
`host_default.py` microimg (код Дмитрия).

Хост вставляет свою дверь `set_host(door)`; без неё — `DefaultHost` на stdlib (`core.host_default` —
файл внешней среды, грузится лениво при первом `get_host()`; здесь мира нет). Контракт — утиный:
методы зовутся по имени, необязательные могут отсутствовать (тогда внешних шрифтов просто нет —
явные байты работают). Дверь — модульное состояние, заменяемое ЦЕЛИКОМ (ARCHITECTURE п.9 —
единственное записанное исключение); кэшей поверх двери нет.

Контракт (подмножество microimg):
  setting(name) → str | None       настройка по имени (MICRO3D_SYSTEM_FONTS, MICRO3D_FONT_DIRS)
  platform() → "win" | "darwin" | "linux"
  font_dirs() → [путь]             папки шрифтов по приоритету
  scan_dir(путь) → [(имя, "dir" | "file" | "other", размер, mtime_ns)]  — ссылка на ПАПКУ не "dir"
  dir_mtime(путь) → int | None     время изменения папки; None — папки нет
  open_file(путь) → handle         ТОЛЬКО обычный файл, суждение по ОТКРЫТОМУ дескриптору, без
                                   блокировки на FIFO/устройстве; handle: size, mtime_ns,
                                   read_at(off, n), close(), контекст
  real_path(путь) → str            канонический путь
  write_file(путь, bytes)          записать файл целиком (IO: `save`); нет метода — записи нет
  gpu_allowed() → bool             слою «GPU ОС» можно открывать видеокарту (нет метода — можно)
  gpu_limits() → {"max_bytes": n}  потолок памяти GPU (нет метода — умолчание слоя, `gpu.device`)
  gpu_isolated() → bool            вызывающий уже в песочнице — GPU в этом же процессе (нет — свой процесс)
Подробный спецдок дверей — у Дмитрия, пересмотр — после обкатки 3D-либы [Д].
"""
import ntpath as _ntpath
import posixpath as _posixpath

from .errors import MalformedError, UnsupportedError


_HOST = [None]              # одна дверь на процесс; заменяется целиком (set_host); None — по умолчанию


def set_host(door):
    """Вставить дверь хоста на весь процесс; возвращает прежнюю (None — была дверь по умолчанию,
    ещё не загруженная). `set_host(None)` — назад к двери по умолчанию (лениво): `prev = set_host(d)
    … set_host(prev)` восстанавливает любую."""
    prev = _HOST[0]
    _HOST[0] = door
    return prev


def get_host():
    """Дверь в работе: вставленная `set_host` или `DefaultHost` (файл внешней среды — при первом
    вызове без вставленной двери)."""
    door = _HOST[0]
    if door is None:
        from . import host_default            # ленивая дверь по умолчанию (ТЗ_ЛИНТЕР п.1)
        door = _HOST[0] = host_default.DEFAULT_HOST
    return door


def __getattr__(name):
    """`host.DefaultHost` — класс двери по умолчанию (для наследников двери хоста и тестов), лениво."""
    if name == "DefaultHost":
        from . import host_default
        return host_default.DefaultHost
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def path_module():
    """Модуль строк путей платформы двери: `ntpath` у "win", иначе `posixpath` (только строки — мир
    не трогает; пути склеивает либа, открывает дверь)."""
    return _ntpath if host_call("platform", default="linux") == "win" else _posixpath


def host_has(method):
    return callable(getattr(get_host(), method, None))


def host_call(method, *args, default=None):
    """Вызвать НЕОБЯЗАТЕЛЬНЫЙ метод двери; `default`, если его нет."""
    fn = getattr(get_host(), method, None)
    if fn is None:
        return default
    return fn(*args)


def open_regular(path):
    """Открыть файл через дверь → handle. Только обычный файл (FIFO, устройство, папка под именем
    шрифта отвергаются дверью по открытому дескриптору); дверь без файлов — UnsupportedError."""
    if not host_has("open_file"):
        raise UnsupportedError("file %r: the host door gives no file access" % (path,))
    try:
        return get_host().open_file(path)
    except OSError as e:
        raise MalformedError("file %r cannot be opened: %s" % (path, e.strerror or e)) from None


def read_file(path, h):
    """Прочитать файл целиком ЧЕРЕЗ ДВЕРЬ (`open_regular`): размер — гейтом разрядности и кортизолом
    ДО чтения. Одно место для `decode_image(путь)`, `LUT(path=)` (письмо канона К12)."""
    fh = open_regular(path)
    try:
        size = int(fh.size)
        h.bits_cost(size, 32)
        h.charge(size)
        h.stress_amount(size / 65536.0)
        return bytes(fh.read_at(0, size))
    finally:
        fh.close()


def write_file(path, data):
    """Записать байты в файл ЧЕРЕЗ ДВЕРЬ (`write_file` двери; дверь без записи — UnsupportedError).
    Одно место для `write_png(путь)`, `sketch_svg(path=)` (письмо канона К12)."""
    if not host_has("write_file"):
        raise UnsupportedError("file %r: the host door gives no file writing" % (path,))
    try:
        get_host().write_file(path, bytes(data))
    except OSError as e:
        raise MalformedError("file %r cannot be written: %s" % (path, e.strerror or e)) from None
    return path


def monotonic():
    """Часы двери (`monotonic`); дверь без часов — `UnsupportedError` (часы — только дверью)."""
    fn = getattr(get_host(), "monotonic", None)
    if fn is None:
        raise UnsupportedError("clock: the host door gives no monotonic()")
    return fn()

