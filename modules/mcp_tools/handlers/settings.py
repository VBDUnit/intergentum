# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки на ходу (арх 060 «Настройки на ходу»): файл настроек модуля изменился — новые значения проверяются схемой
и принимаются. Что применяется сразу: обязательность, таймауты и прочие сведения аватаров (пересинхронизация живых
серверов), корневые папки (серверам — `notifications/roots/list_changed`), лимиты и сроки новых соединений. Что
после перезапуска: список файлов конфигов (слежение за ними — своё), свои имена и префиксы аватаров. Невалидные
значения не принимаются: прежние остаются, оператору — WARNING."""
from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools import schema, state

MODULE = 'mcp_tools'
#: Обработчик сам событий не порождает: пересинхронизация и уведомления — задачей модуля.
EMITS = ()


async def on_settings_changed(payload):
    ctx = state.CTX
    if ctx is None or payload.module != MODULE:
        return None
    try:
        settings = schema.check(payload.validated(schema.McpToolsSettings))
    except (TypeError, ValueError) as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.settings_rejected',
                                 f'новые настройки mcp_tools не приняты, действуют прежние: {error}')
        return None
    ctx.kernel_accept_module_settings_atomic(payload.values)
    previous, state.SETTINGS = state.SETTINGS, settings
    manager = state.MANAGER
    if manager is None:
        return None
    manager.settings = settings
    for record in manager.enabled():
        connection = record.connection
        if connection is not None and connection.alive():
            manager.resync(record, connection)
    if previous is None or previous.roots.paths != settings.roots.paths:
        await manager.roots_changed_async()
    return None
