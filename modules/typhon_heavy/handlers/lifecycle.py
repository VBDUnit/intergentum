# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик «все модули загружены» (арх §4 `init`, §16): мир собран — собрать каталог пакетов по
подпапкам `.facades` загруженных модулей и объявить библиотеке настройки модулей-поставщиков каталога (арх II.4.7,
v26.113). В `init` фасады не сканируются: часть модулей ещё не загружена.

Горячей загрузки и выгрузки модулей в системе нет (смена состава модулей — рестарт), поэтому подписки на
загрузку/выгрузку отдельного модуля (арх §16) не заводятся: каталог собирается один раз, когда мир собран. Пауза —
забота обвязки исполнения тулов ядра (вердикт 19.10), подписки на `kernel_pause` тоже нет."""
from modules.typhon_heavy import catalog, providers, state


async def on_all_loaded(payload):
    """Запомнить задачу до начала выгрузки. Сканирование и работа с процессом остаются асинхронными."""
    if state.CTX.kernel_module_exists_atomic(state.CTX.module_name):
        state.CATALOG_TASK = state.CTX.kernel_spawn_task_non_atomic(_start, name='сборка каталога пакетов')


async def _start():
    if not state.CTX.kernel_module_exists_atomic(state.CTX.module_name):
        return
    await catalog.rebuild()
    await providers.refresh()
