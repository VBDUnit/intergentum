# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Слежение за файлами конфигов (ТЗ модуля М6; решение Р12): наблюдатель файловой системы ядра на каждый файл
списка (`kernel_create_fs_watcher_atomic`, путь может пока не существовать). Любое изменение — пересборка набора
серверов менеджером (перечитать, сравнить, поднять новые, снять пропавшие, переподнять изменённые); события подряд
сливаются в одну пересборку, на паузе мира она ждёт снятия. Своего таймер-поллинга нет. Список файлов изменился
(настройки на ходу, импорт включили) — наблюдатели пересоздаются.

Известное окно (решение архитектора по вопросу В7 — оставить и задокументировать): наблюдатель ядра ставит
наблюдение первым своим тактом (`fs_watch_tick_ms`, до секунды), а модуль читает конфиги раньше — в `init`. Правка
файла в этот промежуток после старта не видна до следующей правки файла или перезапуска."""
from modules.mcp_tools import state
from modules.mcp_tools.configs import loading


def rewatch(ctx):
    """Закрыть прежних наблюдателей и поставить новых на текущий список файлов (`[configs].watch` — выключено:
    только закрыть)."""
    for watcher in state.WATCHERS:
        watcher.close()
    watchers = []
    if state.SETTINGS.configs.watch:
        for path in loading.config_files(state.SETTINGS):
            watcher = ctx.kernel_create_fs_watcher_atomic(loading.resolve(path), False)
            watcher.on_change += on_change
            watchers.append(watcher)
    state.WATCHERS = tuple(watchers)


async def on_change(change):
    manager = state.MANAGER
    if manager is not None:
        manager.schedule_reload()
    return None
