# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки на ходу (арх 060 «Настройки на ходу»): файл настроек модуля изменился — новые значения проверяются схемой
и принимаются. Что применяется сразу: список файлов конфигов, импорты чужих клиентов и тумблеры серверов
`[servers.<сервер>].enabled` (пересборка набора серверов и наблюдателей), обязательность, таймауты и прочие сведения аватаров (пересинхронизация живых серверов), корневые
папки (серверам — `notifications/roots/list_changed`), лимиты и сроки новых соединений. Что после перезапуска:
свои имена и префиксы уже зарегистрированных аватаров. Невалидные
значения не принимаются: прежние остаются, оператору — WARNING."""
import dataclasses

from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools import schema, state
from modules.mcp_tools.public.events import catalog_changed

MODULE = 'mcp_tools'
#: Ключи записей входов `${input:…}` в `changed` события (набор сущностей `[inputs]`).
INPUTS_PREFIX = 'inputs.'
#: Обработчик сам событий не порождает: пересинхронизация и уведомления — задачей модуля.
EMITS = ()


def _without_bookkeeping(settings):
    """Настройки без того, что модуль пишет сам (состояние серверов и импортов, откуда сервер, название клиента, строки,
    которые он заводит): их правка — отражение, не воля человека, и реакций на неё нет (иначе запись состояния будила бы
    пересинхронизацию). Строка сервера с начальными значениями (включён, подъём и префикс — общие) действует так же,
    как её отсутствие, — в сравнение не входит; так же строка выключенного клиента. Сравнение — с тем, что модуль уже
    принял, а не по ключам события: событие от записи состояния может нести и чужую правку, сделанную в файле в ту же
    минуту, — по ключам она потерялась бы."""
    servers = {name: dataclasses.replace(entry, status='', source='', include_in_skill=True)
               for name, entry in settings.servers.items()}
    servers = {name: entry for name, entry in servers.items() if entry != schema.ServerEntry()}
    imports = {name: dataclasses.replace(entry, status='', title='') for name, entry in settings.imports.items()
               if entry.enabled}
    tools = {key: dataclasses.replace(entry, included=True) for key, entry in settings.skill_tools.items()}
    tools = {key: entry for key, entry in tools.items() if entry != schema.SkillToolEntry()}
    return dataclasses.replace(settings, servers=servers, imports=imports, skill_tools=tools, skill_arguments={})


def _switches(settings):
    """Выключенные серверы: нет строки — включён (умолчание строки)."""
    return {name for name, entry in settings.servers.items() if not entry.enabled}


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
    if previous is not None and _without_bookkeeping(previous) == _without_bookkeeping(settings):
        if previous.skill_tools != settings.skill_tools or previous.skill_arguments != settings.skill_arguments:
            catalog_changed(ctx)
        # Значение входа `${input:…}` — секрет: в значениях его нет, смену называет только `changed` события.
        if any(key.startswith(INPUTS_PREFIX) for key in payload.changed):
            manager.retry_inputs()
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
    catalog_changed(ctx)
    return None
