# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись своих настроек модулем (ТЗ `TZ_kernel_settings_storage_and_timers` §7): копия дверью чтения, изменения в
ней, запись дверью записи — в текущий файл папки настроек пользователя; файл поставки модуль не пишет.

Модуль пишет сам: найденных клиентов MCP (`[imports.<клиент>]`), серверы из конфигов (`[servers.<сервер>]`), их
состояния (поля только для чтения — их пишет только модуль-владелец) и записи входов `${input:…}` (`[inputs.<id>]`).

Два вида изменений. «Завести» (`create`) — новая сущность с начальными полями, только если её ещё нет **в копии,
прочитанной сейчас**: копия модуля в памяти отстаёт от файла до события наблюдателя, и решение «строки нет» по ней
затёрло бы то, что человек успел поменять (выключил сервер, включил клиента, вписал вход). «Записать» (`changes`) —
поля существующих сущностей и прочие ключи. Новую сущность ядро принимает только набором целиком — она ложится в
набор.

Записи модуля — по одной (`state.SETTINGS_WRITES`); встретилась чужая запись (окно настроек, человек в файле) —
штамп копии устарел: копия читается заново и те же изменения ложатся на неё, как в цикле compare-exchange: каждый
повтор значит, что кто-то другой успел записать, — ожидания в нём нет."""
from kernel.modules import SettingsChangedError
from modules.mcp_tools import state

MODULE = 'mcp_tools'


async def write_async(ctx, changes=None, *, create=None):
    """`changes` — `{путь: значение}`, путь — кортеж частей (`('servers', имя, 'status')`); `create` —
    `{(набор, имя): {поле: значение}}`. → `SettingsWriteOutcome`."""
    async with state.SETTINGS_WRITES.held(state.alive):
        while True:
            settings = await ctx.kernel_read_settings_async(MODULE)
            _apply(settings, changes or {}, create or {})
            try:
                return await ctx.kernel_write_settings_async(settings)
            except SettingsChangedError:
                continue


def _apply(settings, changes, create):
    for (root, name), fields in create.items():
        table = settings.get(root, {})
        if name not in table:
            table[name] = dict(fields)
            settings.set(root, table)
    for path, value in changes.items():
        settings.set(path, value)
