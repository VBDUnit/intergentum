# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки на ходу (арх 060 «Настройки на ходу»): файл настроек модуля изменился — новые значения проверяются схемой
и принимаются. Что применяется сразу: список файлов конфигов, импорты чужих клиентов и тумблеры серверов
`[servers.<сервер>].enabled` (пересборка набора серверов и наблюдателей), обязательность, таймауты и прочие сведения аватаров (пересинхронизация живых серверов), корневые
папки (серверам — `notifications/roots/list_changed`), лимиты и сроки новых соединений. Что после перезапуска:
свои имена и префиксы уже зарегистрированных аватаров. Невалидные
значения не принимаются: прежние остаются, оператору — WARNING."""
from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools import schema, state

MODULE = 'mcp_tools'
#: Обработчик сам событий не порождает: пересинхронизация и уведомления — задачей модуля.
EMITS = ()
#: Служебные поля, которые пишет сам модуль (состояние серверов и импортов, откуда сервер, название клиента): их
#: правка — отражение, не воля человека; реакций на неё нет (иначе запись состояния будила бы пересинхронизацию).
BOOKKEEPING = ('status', 'source', 'title')


def _bookkeeping_only(changed):
    return bool(changed) and all(key.rpartition('.')[2] in BOOKKEEPING and
                                 key.split('.', 1)[0] in ('servers', 'imports') for key in changed)


def _switches(settings):
    return {name: entry.enabled for name, entry in settings.servers.items()}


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
    if previous is not None and _bookkeeping_only(payload.changed):
        return None
    from modules.mcp_tools.configs import loading
    from modules.mcp_tools.handlers import watch
    if previous is None or loading.config_files(previous) != loading.config_files(settings) or \
            previous.configs.watch != settings.configs.watch:
        watch.rewatch(ctx)
        manager.schedule_reload()
    elif _switches(previous) != _switches(settings):
        manager.schedule_reload()           # тумблер сервера: выключенный снимается с аватарами, включённый поднимается
    manager.retry_inputs()
    for record in manager.enabled():
        connection = record.connection
        if connection is not None and connection.alive():
            manager.resync(record)
    if previous is None or previous.roots.paths != settings.roots.paths:
        await manager.roots_changed_async()
    return None
