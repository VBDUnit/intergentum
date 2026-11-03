# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись своих настроек модулем (ТЗ `TZ_kernel_settings_storage_and_timers` §7): копия дверью чтения, изменения в
ней, запись дверью записи — в текущий файл папки настроек пользователя; файл поставки модуль не пишет.

Модуль пишет сам: найденных клиентов MCP (`[imports.<клиент>]`), серверы из конфигов (`[servers.<сервер>]`), их
состояния (поля только для чтения — их пишет только модуль-владелец) и записи входов `${input:…}` (`[inputs.<id>]`).

Два вида изменений. «Завести» (`create`) — новая сущность с начальными полями, только если её ещё нет **в копии,
прочитанной сейчас**: копия модуля в памяти обновляется обработчиком события и может отстать от файла (человек
правит его и руками), и решение «строки нет» по ней затёрло бы то, что человек успел поменять (выключил сервер, включил клиента, вписал вход). «Записать» (`changes`) —
поля существующих сущностей и прочие ключи. Новую сущность ядро принимает только набором целиком — она ложится в
набор.

Записи модуля — по одной (`state.SETTINGS_WRITES`); встречная запись (окно настроек, человек в файле) — флагом двери
`rebase=True`: ядро перечитывает копию и кладёт на неё изменения, набор сущностей — только разницей с прочитанным
(ТЗ §10 п.3)."""
from kernel.modules import ModuleSettingsError
from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools import state

MODULE = 'mcp_tools'


async def write_async(ctx, changes=None, *, create=None):
    """`changes` — `{путь: значение}`, путь — кортеж частей (`('servers', имя, 'status')`); `create` —
    `{(набор, имя): {поле: значение}}`. → `SettingsWriteOutcome` или `None` — записать не вышло.

    Отказ записи — папки настроек пользователя нет у ядра (встроенное ядро) или в неё нельзя писать (песочница,
    права) — WARNING `mcp_tools.settings_write_failed`, модуль работает дальше: записывает он только своё состояние и
    найденное (найденные клиенты, состояния серверов), без них серверы поднимаются как прежде. Модуль критический:
    исключение отсюда уронило бы систему из-за подсказки в окне настроек (найдено 03.11 в песочнице с закрытой
    `~/.config/Intergentum`)."""
    async with state.SETTINGS_WRITES.held(state.alive):
        try:
            settings = await ctx.kernel_read_settings_async(MODULE)
            _apply(settings, changes or {}, create or {})
            return await ctx.kernel_write_settings_async(settings, rebase=True)
        except (OSError, ModuleSettingsError) as error:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.settings_write_failed',
                                     {'reason': f'{type(error).__name__}: {error}',
                                      'settings_dir': ctx.kernel_get_settings_dir_atomic()})
            return None


def _apply(settings, changes, create):
    for (root, name), fields in create.items():
        table = settings.get(root, {})
        if name not in table:
            table[name] = dict(fields)
            settings.set(root, table)
    for path, value in changes.items():
        settings.set(path, value)
