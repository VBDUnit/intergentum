# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замена значений TOML-файла по месту актами `fs.file.*` (ТЗ 1.15ж, пакет 1.12: M-02, M-09, M-11; вердикт 5.4).

Одна процедура на оба файла настроек ядра — `global_settings.toml` (`KernelConfig`) и `settings.toml` модуля (менеджер
модулей): прочитать актом (файла нет — пустой текст), `toml_update.update_values` (комментарии остаются), записать во
временный файл рядом и переименовать поверх исходного (`fs.file.rename` — `os.replace`: смерть процесса посреди записи
не оставляет пустого файла настроек; упавшее переименование — временный файл убран, исходный цел). Записи в один путь
сериализованы `AsyncLock` слоя по пути: чтение-правка-запись двумя вызовами вперемешку затёрло бы одну из них;
`after` — обратный вызов под тем же замком (обновить кеш в том же порядке, в каком легли записи). Акты зовутся под
кадром вызывающего (вердикт 5.4б): события актов называют того, кто тронул файл; модуль без права на файловые акты
настройки не перепишет — свойство скоупа, не дырка; затенение `fs.file.write` видит запись временного файла.
"""
from kernel.acts import names as act_names
from kernel.lib.toml_update import update_values
from sync.async_floor import AsyncLock
from sync.collections_concurrent import ConcurrentDict

__all__ = ('TomlFileUpdater', 'TEMPORARY_SUFFIX')

#: Суффикс временного файла рядом с целевым; остаток после смерти процесса перезаписывается следующей записью.
TEMPORARY_SUFFIX = '.1992.tmp'


class TomlFileUpdater:
    """Записи по месту с замком на путь; один экземпляр у владельца файлов (подсистемы)."""

    __slots__ = ('_kernel', '_name', '_locks')

    def __init__(self, kernel, name):
        self._kernel = kernel
        self._name = name
        self._locks = ConcurrentDict(f'{name}.locks')

    async def update_async(self, path, changes, after=None):
        """Заменить значения `{(секция, ключ): значение}` в файле `path`; `after()` — под замком пути после записи.
        `TomlUpdateError` — изменение не выразить по месту; ошибки актов — как есть (файл не тронут)."""
        lock = self._locks.get_or_add(path, lambda: AsyncLock(f'{self._name}:{path}'))
        async with lock.held(self._kernel.is_alive):
            await self._rewrite_async(path, changes)
            if after is not None:
                after()

    async def _rewrite_async(self, path, changes):
        get = self._kernel.acts.kernel_get_act_atomic
        if get(act_names.FS_FILE_EXISTS_ACT_NAME).run(path).value:
            reader = get(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME))
            text = bytes((await reader.run_async(path)).value).decode('utf-8-sig')
        else:
            text = ''
        updated = update_values(text, changes)
        temporary = path + TEMPORARY_SUFFIX
        try:
            await get(act_names.async_twin(act_names.FS_FILE_WRITE_ACT_NAME)).run_async(temporary, updated.encode('utf-8'), True)
            get(act_names.FS_FILE_RENAME_ACT_NAME).run(temporary, path)
        except BaseException:
            if get(act_names.FS_FILE_EXISTS_ACT_NAME).run(temporary).value:
                get(act_names.FS_FILE_DELETE_ACT_NAME).run(temporary)
            raise
