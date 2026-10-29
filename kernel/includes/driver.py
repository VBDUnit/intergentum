# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Драйверы разворота включений — за дверями `Kernel` (арх 040 §6.3; ТЗ 1.12 §2.3; записка §7).

Синхронный отвечает на запросы файлов только из кеша вызывающего; асинхронный — из кеша или актами `fs.file.info`
и `fs.file.read` (близнецы `_async`) от идентичности вызывающего, и кладёт прочитанное в кеш. Текст файла —
строгий UTF-8, иначе — распознавание кодировки ядра.
"""

import os

from kernel.acts import names as act_names
from kernel.acts.results import LINK_KIND_SYMLINK
from kernel.includes import expand as engine
from kernel.includes.cache import IncludeCache, IncludeEntry
from kernel.includes.errors import IncludeNotCachedError
from kernel.includes.options import DEFAULT, IncludeOptions
from kernel.lib.encoding import detect_text_encoding
from kernel.lib.paths import is_absolute_path, sanitize_path


def _decode(data):
    try:
        return data.decode('utf-8'), 'utf-8'
    except UnicodeDecodeError:
        encoding, _ = detect_text_encoding(data)
        return data.decode(encoding), encoding


class Includes:
    def __init__(self, kernel):
        self._kernel = kernel

    # --- общее ---

    @staticmethod
    def _options(options):
        if options is None:
            return DEFAULT
        if not isinstance(options, IncludeOptions):
            raise TypeError(f'опции включений — IncludeOptions, получено {type(options).__name__}')
        return options

    @staticmethod
    def _cache(cache, required):
        if cache is None and not required:
            return IncludeCache()
        if not isinstance(cache, IncludeCache):
            raise TypeError(f'кеш включений — IncludeCache, получено {type(cache).__name__}')
        return cache

    @staticmethod
    def _base(base_path):
        if not isinstance(base_path, str):
            raise TypeError(f'base_path — строка, получено {type(base_path).__name__}')
        if not is_absolute_path(base_path):
            raise ValueError(f'base_path {base_path!r} должен быть абсолютным: акты fs.* относительных путей не '
                             f'принимают, рабочий каталог приводит к абсолютному этаж выше')
        return sanitize_path(base_path)

    def _home(self):
        get = self._kernel.acts.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME)
        for name in ('HOME', 'USERPROFILE'):
            value = get.run(name).value
            if value:
                return value
        return None

    def _state(self, options):
        return engine.new_state(options, self._home, None if options.root is None else self._base(options.root))

    # --- асинхронно ---

    async def _crosses_link_async(self, path, root):
        """Есть ли символическая ссылка на пути от корня (не включая его) до файла — актом `fs.file.link_info` по
        каждому звену; куда ведёт ссылка, ядро не разыменовывает: ссылка внутри корня — уже выход (ТЗ 2.7 §4 К)."""
        act = self._kernel.acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_LINK_INFO_ACT_NAME))
        base = root.rstrip('/\\')
        current = base
        for part in path[len(base):].replace('\\', '/').strip('/').split('/'):
            current = os.path.join(current, part)
            info = (await act.run_async(current)).value
            if info is not None and info.kind == LINK_KIND_SYMLINK:
                return True
        return False

    async def _read(self, request):
        path = request.path
        if request.root is not None and await self._crosses_link_async(path, request.root):
            return IncludeEntry(path, None, None, None, None, outside=True)
        acts = self._kernel.acts
        try:
            info = (await acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME)).run_async(path)).value
        except FileNotFoundError:
            return IncludeEntry(path, None, None, None, None)
        if not info.is_file:
            return IncludeEntry(path, None, None, None, None)
        data = (await acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)).run_async(path)).value
        text, encoding = _decode(data)
        return IncludeEntry(path, text, encoding, len(data), info.modified)

    async def _drive_async(self, walk, cache, options):
        try:
            request = next(walk)
            while True:
                entry = cache.get(request.path)
                fresh = entry is None
                if fresh:
                    entry = await self._read(request)
                # Правило размера — одно, у развёртки (ТЗ 1.15ж, пакет 4.14: R-03): она проверяет и записи из кеша.
                # Прочитанное кладётся в кеш только принятым развёрткой — отвергнутый толстый файл кеш не держит.
                try:
                    following = walk.send(entry)
                except StopIteration:            # развёртка приняла запись и закончилась на ней
                    if fresh:
                        cache.put(entry)
                    raise
                if fresh:
                    cache.put(entry)
                request = following
        except StopIteration as stop:
            return stop.value

    async def collect_async(self, text=None, *, path=None, base_path=None, options=None):
        if (text is None) == (path is None):
            raise TypeError('сборка включений: ровно одно из text (с base_path) или path')
        options = self._options(options)
        cache = IncludeCache()
        state = self._state(options)
        if path is not None:
            walk = engine.expand_file(state, self._base(path))
        else:
            if not isinstance(text, str):
                raise TypeError(f'текст — строка, получено {type(text).__name__}')
            walk = engine.expand(state, text, self._base(base_path))
        await self._drive_async(walk, cache, options)
        return cache

    async def expand_async(self, text, base_path, options=None, cache=None):
        options = self._options(options)
        if not isinstance(text, str):
            raise TypeError(f'текст — строка, получено {type(text).__name__}')
        walk = engine.expand(self._state(options), text, self._base(base_path))
        return await self._drive_async(walk, self._cache(cache, False), options)

    # --- синхронно, только из кеша ---

    def expand_sync(self, text, base_path, options, cache):
        options = self._options(options)
        cache = self._cache(cache, True)
        if not isinstance(text, str):
            raise TypeError(f'текст — строка, получено {type(text).__name__}')
        walk = engine.expand(self._state(options), text, self._base(base_path))
        try:
            request = next(walk)
            while True:
                entry = cache.get(request.path)
                if entry is None:
                    raise IncludeNotCachedError(f'содержимое включения не найдено в кеше: {request.path} — '
                                                f'синхронная подстановка на диск не ходит; собери кеш '
                                                f'асинхронно (kernel_collect_includes_async)')
                request = walk.send(entry)
        except StopIteration as stop:
            return stop.value
