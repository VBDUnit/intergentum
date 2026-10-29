# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Свежесть каталога (ТЗ 2.7 §1.1.8): наблюдатели ядра на полках и сверка по «все модули загружены».

На каждую полку — наблюдатель ядра (`kernel_create_fs_watcher_atomic`, рекурсивно; папки может ещё не быть). Любое
изменение ставит пересканирование асинхронной задачей модуля. В каждый момент идёт не больше одного скана: пришедшее во
время скана изменение даёт ещё один проход после него, а не второй скан параллельно (`state.RESCAN`: 0 — не идёт,
1 — идёт, 2 — идёт и за время скана были изменения). Каталог подменяется целиком готовым снимком — читатели видят
старый или новый, не половину."""
import os

from modules.skills import state
from modules.skills.public import events
from modules.skills.shelf import catalog

IDLE, RUNNING, DIRTY = 0, 1, 2


def watch(ctx, modules):
    """Наблюдатели на полки модулей → кортеж наблюдателей."""
    watchers = []
    for name in modules:
        watcher = ctx.kernel_create_fs_watcher_atomic(os.path.join(ctx.kernel_get_module_info_atomic(name).path,
                                                                   catalog.FOLDER), True)
        watcher.on_change += on_change
        watchers.append(watcher)
    return tuple(watchers)


async def on_change(change):
    request_rescan()


def request_rescan():
    """Поставить пересканирование; идёт — отметить, что нужен ещё проход."""
    if state.RESCAN.compare_exchange(IDLE, RUNNING) == IDLE:
        state.CTX.kernel_spawn_task_non_atomic(_rescan_async, name='skills.rescan')
        return
    state.RESCAN.compare_exchange(RUNNING, DIRTY)


async def _rescan_async():
    while True:
        found = await catalog.scan_async(state.CTX, loaded_only=bool(state.ALL_LOADED.get()))
        before, state.CATALOG = state.CATALOG, found       # задача пересканирования одна (RESCAN): подмены идут по очереди
        events.catalog_replaced(state.CTX, before, found)
        if state.RESCAN.compare_exchange(RUNNING, IDLE) == RUNNING:
            return
        state.RESCAN.set(RUNNING)                       # пока сканировали, что-то поменялось — ещё проход


def on_all_modules_loaded(payload):
    """Синхронный обработчик «все модули загружены»: сверка каталога с составом загруженных модулей."""
    state.ALL_LOADED.set(1)
    request_rescan()
    return None
