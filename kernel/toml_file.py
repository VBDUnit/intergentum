# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замена значений TOML-файла по месту актами `fs.file.*` (ТЗ 1.15ж, пакет 1.12: M-02, M-09, M-11; вердикт 5.4).

Одна процедура на оба файла настроек ядра — `global_settings.toml` (`KernelConfig`) и `settings.toml` модуля (менеджер
модулей): прочитать актом (файла нет — пустой текст), `toml_update.update_values` (комментарии остаются), записать во
временный файл рядом и переименовать поверх исходного (`fs.file.rename` — `os.replace`: смерть процесса посреди записи
не оставляет пустого файла настроек; упавшее переименование — временный файл убран, исходный цел). Записи в один путь
сериализованы `AsyncLock` слоя по пути: чтение-правка-запись двумя вызовами вперемешку затёрло бы одну из них;
`after` — обратный вызов под тем же замком (обновить кеш в том же порядке, в каком легли записи).

Чужая правка не теряется (решение архитектора 27.10, вариант (а)): замок пути сериализует только наши записи, а
человек в редакторе его не берёт. Поэтому перед переименованием `update_async` сверяет файл с прочитанным — содержимое
и отпечаток `fs.file.info` (размер, момент изменения); изменился — временный файл убран, файл перечитан, правка
повторена поверх нового. Сверка и переименование идут подряд без `await`: остаток окна — между двумя синхронными
актами, не между чтением и записью. Файл меняется снаружи на каждой из `REWRITE_ATTEMPTS` попыток — `TomlUpdateError`,
файл не тронут. Акты зовутся под
кадром вызывающего (вердикт 5.4б): события актов называют того, кто тронул файл; модуль без права на файловые акты
настройки не перепишет — свойство скоупа, не дырка; затенение `fs.file.write` видит запись временного файла.
"""
from kernel.acts import names as act_names
from kernel.lib.toml_update import TomlUpdateError, update_values
from sync.async_floor import AsyncLock
from sync.collections_concurrent import ConcurrentDict

__all__ = ('TomlFileUpdater', 'TEMPORARY_SUFFIX')

#: Суффикс временного файла рядом с целевым; остаток после смерти процесса перезаписывается следующей записью.
TEMPORARY_SUFFIX = '.1992.tmp'
#: Сколько раз `update_async` перечитывает файл, который меняют снаружи посреди записи, прежде чем отказать.
REWRITE_ATTEMPTS = 8


class TomlFileUpdater:
    """Записи по месту с замком на путь; один экземпляр у владельца файлов (подсистемы)."""

    __slots__ = ('_kernel', '_name', '_locks', '_written')

    def __init__(self, kernel, name):
        self._kernel = kernel
        self._name = name
        self._locks = ConcurrentDict(f'{name}.locks')
        #: Пути, записанные с момента старта: ответ чтения несёт «изменён после старта, ждёт перезапуска» (К-1).
        self._written = ConcurrentDict(f'{name}.written')

    def was_written(self, path):
        """Писался ли файл этим писателем после старта системы."""
        return self._written.contains(path)

    def _lock_for(self, path):
        return self._locks.get_or_add(path, lambda: AsyncLock(f'{self._name}:{path}'))

    async def update_async(self, path, changes, after=None):
        """Заменить значения `{(секция, ключ): значение}` в файле `path`; `after()` — под замком пути после записи.
        `TomlUpdateError` — изменение не выразить по месту; ошибки актов — как есть (файл не тронут)."""
        async with self._lock_for(path).held(self._kernel.is_alive):
            await self._rewrite_async(path, changes)
            if after is not None:
                after()

    async def read_bytes_async(self, path):
        """Байты файла целиком актами; файла нет — `None`."""
        get = self._kernel.acts.kernel_get_act_atomic
        if not get(act_names.FS_FILE_EXISTS_ACT_NAME).run(path).value:
            return None
        reader = get(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME))
        return bytes((await reader.run_async(path)).value)

    def file_info(self, path):
        """`FileInfo` файла актом `fs.file.info` (размер, момент изменения); файла нет — `None`."""
        get = self._kernel.acts.kernel_get_act_atomic
        if not get(act_names.FS_FILE_EXISTS_ACT_NAME).run(path).value:
            return None
        return get(act_names.FS_FILE_INFO_ACT_NAME).run(path).value

    async def write_bytes_async(self, path, data, *, check=None, after=None):
        """Записать байты целиком той же процедурой (временный файл и переименование) под замком пути (заход К-1):
        `check()` — под замком до записи (сверка штампа `expect`: исключение — файл не тронут), `after()` — под замком
        после (обновить кеш). Вернуть `FileInfo` записанного файла."""
        async with self._lock_for(path).held(self._kernel.is_alive):
            if check is not None:
                check()
            await self._replace_async(path, data)
            info = self.file_info(path)
            if after is not None:
                after()
            return info

    def replace_bytes_at_load(self, path, data):
        """Записать байты той же процедурой синхронно и без замка пути — только при загрузке модулей, до `init`: у
        файла ещё нет писателей (секреты, вписанные руками, ядро забирает и затирает в файле — ТЗ
        `TZ_kernel_protected_settings` §2.8)."""
        get = self._kernel.acts.kernel_get_act_atomic
        temporary = path + TEMPORARY_SUFFIX
        try:
            get(act_names.FS_FILE_WRITE_ACT_NAME).run(temporary, data, True)
            get(act_names.FS_FILE_RENAME_ACT_NAME).run(temporary, path)
        except BaseException:
            if get(act_names.FS_FILE_EXISTS_ACT_NAME).run(temporary).value:
                get(act_names.FS_FILE_DELETE_ACT_NAME).run(temporary)
            raise

    async def _rewrite_async(self, path, changes):
        for _attempt in range(REWRITE_ATTEMPTS):
            before = self.file_info(path)
            data = await self.read_bytes_async(path)
            text = data.decode('utf-8-sig') if data is not None else ''
            updated = update_values(text, changes)
            if await self._replace_async(path, updated.encode('utf-8'), expected=(data, before)):
                return
        raise TomlUpdateError(f'{path}: файл меняется снаружи на каждой из {REWRITE_ATTEMPTS} попыток записи — значения '
                              f'не записаны, файл не тронут; повторите позже')

    def _unchanged(self, path, data, before):
        """Файл тот же, что был прочитан: содержимое и отпечаток (синхронными актами — без `await` до переименования)."""
        now = self.file_info(path)
        if now is None or before is None:
            return now is None and before is None and data is None
        if (now.size, now.modified) != (before.size, before.modified):
            return False
        current = self._kernel.acts.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
        return bytes(current) == data

    async def _replace_async(self, path, data, *, expected=None):
        """Временный файл и переименование поверх; `expected=(прочитанное, отпечаток)` — переименовать, только если
        файл с тех пор не менялся: иначе временный файл убран, `False`."""
        get = self._kernel.acts.kernel_get_act_atomic
        temporary = path + TEMPORARY_SUFFIX
        try:
            await get(act_names.async_twin(act_names.FS_FILE_WRITE_ACT_NAME)).run_async(temporary, data, True)
            if expected is not None and not self._unchanged(path, *expected):
                get(act_names.FS_FILE_DELETE_ACT_NAME).run(temporary)
                return False
            get(act_names.FS_FILE_RENAME_ACT_NAME).run(temporary, path)
        except BaseException:
            if get(act_names.FS_FILE_EXISTS_ACT_NAME).run(temporary).value:
                get(act_names.FS_FILE_DELETE_ACT_NAME).run(temporary)
            raise
        self._written.set(path, True)
        return True
