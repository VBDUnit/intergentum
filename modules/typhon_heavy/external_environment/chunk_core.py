# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Ядро файловой системы песочницы TyphonHeavy (арх II.6.3, II.6.7) — исполняется В ВОРКЕРЕ, где ядра системы нет.

Семнадцать примитивов ядра (`milieu_fs.Core`). Своих данных у ядра нет, и само оно никуда не ходит — ни на диск, ни
в сеть: `normalize` / `split` / `join` считаются на месте, остальное — запросами по каналу к хозяину (обработчик
`modules/typhon_heavy/channel.py` в процессе системы; за ним файловые акты, а лентовые точки `/mnt/*` — затенения
модуля работы с файлами). Правила доступа и ссылки проверяет слой правил библиотеки над этим ядром, гормоны —
фронтенд над слоем; ядро о них не знает.

**Тянуть крупно, а не по кускам** (арх II.6.6: обмен стоит серотонина, и тем дороже, чем чаще). Файл не больше порога
(`[mounts].inline_threshold_bytes`) едет одним обменом целиком, дальше чтение — по памяти. Больший, открытый только на
чтение, — окном (`[mounts].read_window_bytes`): перемещение двигает позицию, промах мимо окна — один диапазонный запрос.
Открытый на запись держится в памяти целиком и уезжает при закрытии или сбросе — окнами: первое записью, остальные
дозаписью. Пороги ядро спрашивает у хозяина первым обменом.

**Формат запросов и ответов — бинарная сериализация системы (078), её базовый слой** (`kernel.serialization`: он
не поднимает ядро и годится стороне без ядра). Запрос — кортеж `(операция, аргументы…)`, ответ — `('ok', значение)`
либо `('error', номер ошибки ОС, текст)`; ошибка поднимается питоновским `OSError` с тем же номером (`FileNotFoundError`
и родня), чтобы код пакетов, написанный под обычную ФС, работал как есть."""
import os
import sys

_HERE = os.path.dirname(os.path.realpath(__file__))
#: Файловый интерфейс семейства (`milieu_fs`, `fs_layer`, `fs_rules`) — копия либы в модуле; загрузчик библиотеки
#: ищет его рядом с ядром по пути импорта, поэтому каталог встаёт в начало пути до первого импорта.
_MILIEU = os.path.join(os.path.dirname(_HERE), 'lib', 'milieu_fs')
if _MILIEU not in sys.path:
    sys.path.insert(0, _MILIEU)

# Базовый слой сериализации системы — из пакетов системы: их каталог воркеру кладёт в путь хозяин (адаптер запуска
# модуля, `host.py`), следом за пакетом библиотеки.
from kernel.serialization import kernel_deserialize_value_non_atomic, kernel_serialize_value_non_atomic  # noqa: E402

#: Флаги открытия `milieu_fs.OpenFlags` (повторены числами: ядро не импортирует фронтенд, которому служит).
READ, WRITE, CREATE, EXCLUSIVE, TRUNCATE, APPEND = 1, 2, 4, 8, 16, 32
SEEK_SET, SEEK_CUR, SEEK_END = 0, 1, 2


def _anchor(text):
    """Корень абсолютного пути (разделители уже `/`) и остаток; относительный путь → `(None, text)`. Корни: `/`,
    диск `X:/` (буква — латинская), сетевой `//сервер/ресурс/` (без ресурса — как у `DefaultCore`: корень `//`)."""
    if text.startswith('//'):
        pieces = text[2:].split('/', 2)
        if len(pieces) >= 2 and pieces[0] and pieces[1]:
            return '//' + pieces[0] + '/' + pieces[1] + '/', pieces[2] if len(pieces) > 2 else ''
        return '//', text[2:]
    if text.startswith('/'):
        return '/', text[1:]
    if len(text) >= 3 and text[1] == ':' and text[2] == '/' and 'a' <= text[0].lower() <= 'z':
        return text[0].upper() + ':/', text[3:]
    return None, text


FEED_PREFIX = '/mnt/attachments_in_feed_as_files/'


def _publishes(path):
    return path.startswith(FEED_PREFIX) and '/' not in path[len(FEED_PREFIX):].rpartition('/')[0]


class _Open:
    """Открытый файл: путь, буфер (целиком) либо окно (крупный файл на чтение), позиция, признаки записи."""

    __slots__ = ('path', 'data', 'size', 'pos', 'dirty', 'append', 'window_start', 'window')

    def __init__(self, path, data, size, append):
        self.path = path
        self.data = data            # bytearray — файл целиком в памяти; None — окнами
        self.size = size
        self.pos = 0
        self.dirty = False
        self.append = append
        self.window_start = 0
        self.window = b''


class ChunkCore:
    """Ядро над каналом к хозяину (контракт `milieu_fs.Core`)."""

    named_output_files = True

    def __init__(self, base=None, channel=None):
        self._base = base or '/'
        self._channel = channel
        self._open = {}
        self._next = 1
        self._window = None
        self._inline = None

    # --- канал ---

    def _ask(self, *request):
        if self._channel is None:
            raise PermissionError(13, 'file access is restricted here')
        answer = kernel_deserialize_value_non_atomic(self._channel.ask(kernel_serialize_value_non_atomic(request)))
        if answer[0] == 'ok':
            return answer[1]
        _status, number, text = answer
        raise OSError(number, text, request[1] if len(request) > 1 else None)

    def _thresholds(self):
        if self._window is None:
            config = self._ask('config')
            self._window = config['window']
            self._inline = config['inline']
        return self._window, self._inline

    def output_part(self, action, *args):
        """One acknowledged output request, sharing the run's ordinary core channel."""
        return self._ask('output', action, *args)

    # --- пути ---

    def normalize(self, path):
        """Путь скрипта → абсолютный нормализованный: разделители `/`, без `.`/`..`; корень — `/`, диск Windows
        (`C:/`) или сетевой путь (`//сервер/ресурс/`), как у `milieu_fs.DefaultCore` (TyphonHeavy 0.8.1: слой правил
        принимает все три). Относительный — от базы (рабочей папки), у которой корень свой."""
        text = str(path).replace('\\', '/')
        anchor, rest = _anchor(text)
        if anchor is None:
            anchor, base = _anchor(self._base.replace('\\', '/'))
            anchor = anchor or '/'
            rest = base.rstrip('/') + '/' + text
        parts = []
        for piece in rest.split('/'):
            if not piece or piece == '.':
                continue
            if piece == '..':
                if parts:
                    parts.pop()
                continue
            parts.append(piece)
        return anchor + '/'.join(parts)

    def split(self, path):
        """→ `(корень, [звенья])`: `"C:/a/b"` → `("C:/", ["a", "b"])`, `"/a"` → `("/", ["a"])`."""
        anchor, rest = _anchor(self.normalize(path))
        return anchor, [piece for piece in rest.split('/') if piece]

    def join(self, anchor, components):
        """Обратное `split`: `join("C:/", [])` → `"C:/"`."""
        return (anchor or '/') + '/'.join(components)

    # --- содержимое ---

    def open(self, path, flags):
        window, inline = self._thresholds()
        writes = bool(flags & (WRITE | APPEND | TRUNCATE | CREATE))
        info = self.stat(path)
        if info is None:
            if not flags & CREATE:
                raise FileNotFoundError(2, 'No such file or directory', path)
            state = _Open(path, bytearray(), 0, bool(flags & APPEND))
            state.dirty = True                              # создать файл, даже если в него ничего не напишут
        elif info['kind'] == 'dir':
            raise IsADirectoryError(21, 'Is a directory', path)
        elif writes and _publishes(path):
            raise FileExistsError(17, 'File exists', path)
        elif flags & CREATE and flags & EXCLUSIVE:
            raise FileExistsError(17, 'File exists', path)
        elif flags & TRUNCATE:
            state = _Open(path, bytearray(), 0, bool(flags & APPEND))
            state.dirty = True
        elif writes or info['size'] <= inline:
            data = self._ask('read', path, 0, None)
            state = _Open(path, bytearray(data), len(data), bool(flags & APPEND))
        else:
            state = _Open(path, None, info['size'], False)
        handle = self._next
        self._next += 1
        self._open[handle] = state
        return handle

    def _state(self, handle):
        state = self._open.get(handle)
        if state is None:
            raise OSError(9, 'Bad file descriptor')
        return state

    def _push(self, state):
        window, _inline = self._thresholds()
        data = bytes(state.data)
        if _publishes(state.path):
            talon = self._ask('publish_begin', state.path)
            for start in range(0, len(data), window):
                self._ask('publish_next', talon, data[start:start + window])
            self._ask('publish_finish', talon)
        else:
            self._ask('write', state.path, data[:window])
            for start in range(window, len(data), window):
                self._ask('append', state.path, data[start:start + window])
        state.dirty = False

    def close(self, handle):
        state = self._open.pop(handle, None)
        if state is not None and state.dirty:
            self._push(state)

    def readinto(self, handle, mv):
        state = self._state(handle)
        if state.pos >= state.size:
            return 0
        if state.data is not None:
            piece = state.data[state.pos:state.pos + len(mv)]
        else:
            offset = state.pos - state.window_start
            if not (0 <= offset < len(state.window)):
                window, _inline = self._thresholds()
                state.window = self._ask('read', state.path, state.pos, window)
                state.window_start = state.pos
                offset = 0
            piece = state.window[offset:offset + len(mv)]
        mv[:len(piece)] = piece
        state.pos += len(piece)
        return len(piece)

    def write(self, handle, data):
        state = self._state(handle)
        if state.data is None:
            raise OSError(9, 'Bad file descriptor', state.path)
        if state.append:
            state.pos = len(state.data)
        if state.pos > len(state.data):
            state.data.extend(b'\x00' * (state.pos - len(state.data)))
        state.data[state.pos:state.pos + len(data)] = bytes(data)
        state.pos += len(data)
        state.size = len(state.data)
        state.dirty = True
        return len(data)

    def seek(self, handle, offset, whence):
        state = self._state(handle)
        origin = 0 if whence == SEEK_SET else (state.pos if whence == SEEK_CUR else state.size)
        state.pos = max(0, origin + offset)
        return state.pos

    def truncate(self, handle, size):
        state = self._state(handle)
        if state.data is None:
            raise OSError(9, 'Bad file descriptor', state.path)
        if size < len(state.data):
            del state.data[size:]
        else:
            state.data.extend(b'\x00' * (size - len(state.data)))
        state.size = len(state.data)
        state.dirty = True

    def flush(self, handle):
        state = self._state(handle)
        if state.dirty and not _publishes(state.path):
            self._push(state)

    # --- метаданные ---

    def stat(self, path):
        return self._ask('stat', path)

    def lstat(self, path):
        return self._ask('lstat', path)

    def readlink(self, path):
        """Цель символической ссылки — у хозяина (слой правил идёт по ссылке в папке-исключении, режим `deny_except`)."""
        return self._ask('readlink', path)

    # --- пространство имён ---

    def listdir(self, path):
        return list(self._ask('list', path))

    def mkdir(self, path):
        self._ask('mkdir', path)

    def rmdir(self, path):
        self._ask('rmdir', path)

    def unlink(self, path):
        self._ask('unlink', path)

    def rename(self, src, dst):
        self._ask('rename', src, dst)


def build_core(base=None, channel=None):
    """Точка входа загрузчика ядер библиотеки: ядро создаётся этой функцией, канал передаёт библиотека."""
    return ChunkCore(base=base, channel=channel)
