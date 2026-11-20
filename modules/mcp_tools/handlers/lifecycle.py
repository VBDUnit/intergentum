# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл серверов, регистраций аватаров и вызовов."""
from kernel.entities.activity import TOOL, ToolActivity, ToolLaunchParams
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


def on_avatar_registered(payload):
    if payload.owner == 'mcp_tools':
        state.MANAGER.publish_avatar(payload.tool)


def on_tool_created(payload):
    """Удержать схему, действовавшую при создании обычного вызова или корневого тула."""
    if payload.restored or not isinstance(payload.params, ToolLaunchParams):
        return
    manager = state.MANAGER
    binding = manager.call_binding(payload.params.tool_name)
    if binding is None:
        return
    avatar, _record = binding
    activity_id = payload.root_activity_id or payload.activity_id
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    if isinstance(activity, ToolActivity) and activity.tool_owner == avatar.info.owner:
        manager.call_avatars.set(activity_id, binding)


def on_tool_deleted(payload):
    """Освободить схему, если активность завершилась до входа в тело."""
    if payload.kind == TOOL:
        state.MANAGER.call_avatars.try_remove(payload.activity_id)
