# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатель файлов настроек (ТЗ `TZ_kernel_settings_live` К3; решение архитектора 21.10).

Зачем. Оператор поднял таймаут тула или поменял настройку модуля — без перезапуска. Ядро следит за `settings.toml`
загруженных модулей и своим `global_settings.toml` и на изменение только сообщает: событие
`module_settings_changed_atomic` с новыми значениями; что применять — решает модуль (дверь «принял»). Секцию
`[tool_timeouts]` и файл ядра ядро применяет само — они его.

Как. Механизм ОС — тот же наблюдатель, что у менеджера блоков (приватные акты `watch.*`: inotify / kqueue /
ReadDirectoryChangesW, иначе опрос отпечатков; своего наблюдателя нет). Такт — `AsyncPeriodicTimer` с периодом грубых
часов ядра (`kernel_clock_period_ms`): забрать накопленные события актом, по каждому изменённому пути — заново
поставить наблюдение (файл заменяют переименованием: временный файл → прежнее имя, и наблюдение за старым inode
пропадает), прочитать файл актом, разобрать TOML, сравнить с прошлым прочитанным. Такты не накладываются (таймер), поэтому
сравнение «прошлое → новое» последовательно по построению; прошлое хранится в RW-словаре слоя.
"""
from kernel import system_acts
from kernel.acts import names as act_names
from kernel.lib.settings_text import parse_toml, split_text
from kernel.notifications import SEVERITY_WARNING
from kernel.tasks import spawn_detached_kernel_task
from sync.collections_rw import ReadWriteDict
from sync.timers import AsyncPeriodicTimer

#: Миллисекунд в секунде — перевод периода грубых часов в секунды таймера.
MS_PER_SECOND = 1000
#: Событие наблюдателя «пересканировать всё» (очередь ОС переполнилась) — `kernel/acts/builtin/watch/watchers`.
RESCAN = '*'


class SettingsWatcher:
    """Наблюдение за файлами настроек одного ядра: пути → цель (имя модуля либо `None` — файл ядра) и прошлые значения.
    `on_change(target, values)` — асинхронная реакция владельца (менеджера модулей) на изменённый разобранный файл;
    `clock` — монотонные часы остановки (по умолчанию — акт ядра; тест без ядра даёт часы поставщика мира)."""

    def __init__(self, kernel, files, on_change, notify, *, clock=None):
        self._kernel = kernel
        self._files = files                       # `TomlFileUpdater` менеджера: чтение байтов файла актами
        self._on_change = on_change
        self._notify = notify
        self._clock = clock if clock is not None else system_acts.monotonic
        self._watched = ReadWriteDict('modules.settings_watch')   # путь → [цель, прошлые значения]
        self._talon = None
        #: Объекты приватных актов наблюдения — берутся один раз при старте менеджера под идентичностью ядра (как у
        #: менеджера блоков): приватный акт виден только ядру, а завершение ядра бывает начато из кадра модуля.
        self._acts = None
        self._timer = AsyncPeriodicTimer(kernel.settings.kernel_clock_period_ms / MS_PER_SECOND, self._tick_async,
                                         name='modules.settings_watch', sanity=kernel.is_alive, on_error=self._failed)

    def bind_acts(self):
        """Взять объекты актов `watch.*` (зовёт `_start` менеджера модулей: акты ядра уже зарегистрированы)."""
        get = self._kernel.acts.kernel_get_act_atomic
        self._acts = {name: get(name) for name in act_names.WATCH_ACT_NAMES}

    def watch(self, path, target, values):
        """Следить за `path` (цель — имя модуля или `None`); `values` — с чем сравнивать (прочитанное при загрузке)."""
        self._watched.set(path, [target, values])

    def start(self, loop):
        self._timer.start(loop, spawn=spawn_detached_kernel_task)

    async def stop_async(self):
        """Штатная остановка: такт в полёте отменяется и дожидается (не дольше периода), и только потом закрывается
        наблюдение — иначе такт, начатый до остановки, доходил до закрытого наблюдения и реагировал на изменения уже
        после остановки (ТЗ `TZ_kernel_settings_storage_and_timers` §5)."""
        await self._timer.stop_async(within=self._timer.period, clock=self._clock, alive=self._kernel.is_alive)
        self._close()

    def stop(self):
        """Синхронная остановка (ядро без цикла, `Kernel.shutdown()`): такт не ждётся — его ждать негде."""
        if self._timer.is_running():
            self._timer.stop()
        self._close()

    def _close(self):
        talon, self._talon = self._talon, None
        if talon is not None and self._acts is not None:
            self._act(act_names.WATCH_FINISH_ACT_NAME).run(talon)
        self._acts = None

    # --- такт ---

    async def _tick_async(self, woken):
        paths = self._watched.keys_snapshot()
        if not paths or self._acts is None:
            return
        if self._talon is None:
            # Первый такт: наблюдение ставится сейчас — правку между загрузкой и этим тактом ловит сверка всех файлов.
            self._talon = self._act(act_names.WATCH_BEGIN_ACT_NAME).run(tuple(paths)).value
            changed = paths
        else:
            changed = self._act(act_names.WATCH_NEXT_ACT_NAME).run(self._talon).value
        if RESCAN in changed:
            changed = paths
        for path in changed:
            if path in paths:
                await self._check_async(path)

    async def _check_async(self, path):
        self._act(act_names.WATCH_REMOVE_ACT_NAME).run(self._talon, path)
        self._act(act_names.WATCH_ADD_ACT_NAME).run(self._talon, path)
        found, entry = self._watched.try_get(path)
        if not found:
            return
        target, previous = entry
        data = await self._files.read_bytes_async(path)
        if data is None:
            return                                        # файла нет (переименование на ходу) — дождёмся появления
        try:
            text = split_text(data)[0]
        except UnicodeDecodeError as error:
            self._unreadable(path, f'не UTF-8: {error}')
            return
        values, failure = parse_toml(text)
        if failure is not None:
            self._unreadable(path, f'строка {failure[1]}: {failure[0]}')
            return
        if values == previous:
            return
        self._watched.set(path, [target, values])
        await self._on_change(target, values, previous)

    def _unreadable(self, path, detail):
        self._notify(SEVERITY_WARNING, 'modules.settings_unreadable',
                     f'файл настроек «{path}» изменён, но не разбирается ({detail}) — прежние значения остаются')

    def _act(self, name):
        return self._acts[name]

    def _failed(self, error):
        self._notify(SEVERITY_WARNING, 'modules.settings_watch_failed', f'такт наблюдателя настроек упал: {error!r}')
