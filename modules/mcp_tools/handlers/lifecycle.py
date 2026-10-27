# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл: «все модули загружены» — система собрана, серверы можно поднимать (в `init` нельзя: подъём —
асинхронный ввод-вывод и работа в системе, навык `modules` §5 п.12–13). Подъём — задачей модуля: обработчик не
ждёт серверов."""
from modules.mcp_tools import state

#: Обработчик ничего не порождает сам: задача подъёма регистрирует тулы своими дверями.
EMITS = ()


async def on_all_modules_loaded(payload):
    ctx = state.CTX
    if ctx is None or state.MANAGER is None:
        return None
    ctx.kernel_spawn_task_non_atomic(start_async, name='mcp: подъём серверов')
    return None


async def start_async():
    """Подъём серверов, затем поиск чужих клиентов (новые — выключенными сущностями настроек): поиск не задерживает
    тулы уже включённых серверов."""
    manager = state.MANAGER
    await manager.start_all_async()
    if state.SETTINGS.configs.discover:
        await manager.discover_async()
    return None
