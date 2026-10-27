# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки модулей-поставщиков — воркеру оболочки при старте (арх §0.5, решение архитектора 27.10, v26.113).

Воркер при подъёме получает настройки каждого модуля, чьи файлы команд вошли в состав; код команд читает их там,
своего чтения файла настроек у него нет. Хозяин берёт текст настроек существующей дверью ядра
`kernel_read_settings_text_async` (`060`): секретные поля в нём уже маской — в воркер секреты не едут. Текст разбирается
`tomllib` (свой парсер не пишется), секция ядра `[module]` отбрасывается, итог `{модуль: {секция: {ключ: значение}}}`
уходит через границу процесса одним блоком 078 (`kernel_serialize_value_non_atomic`); воркер читает его копией 078 в
библиотеке (`safeshell.serial`).

В воркере значения — модуль `provider_settings`: `provider_settings.get('images')` → словарь секций модуля (нет такого
поставщика — пустой словарь), `provider_settings.SETTINGS` — всё целиком. Ставит его строка запуска воркера
(`host.ActsHost.worker_launch`) до запуска библиотеки.

Смена настроек поставщика (`module_settings_changed_atomic`) — как смена состава: новое поколение воркеров
(`Host.renew` библиотеки, SafeShell 0.4.1) — простаивающие прежнего гасятся при следующем взятии, занятые доживают
свой прогон."""
import tomllib

from kernel.serialization import kernel_serialize_value_non_atomic
from modules.safe_shell import state

#: Секция ядра в файле настроек модуля — модулю-поставщику и его командам не нужна.
MODULE_SECTION = 'module'


async def collect(modules):
    """Настройки модулей `{модуль: {секция: …}}` по их текстам настроек (секреты — маской)."""
    found = {}
    for name in modules:
        values = tomllib.loads((await state.CTX.kernel_read_settings_text_async(name)).text)
        values.pop(MODULE_SECTION, None)
        found[name] = values
    return found


async def refresh():
    """Собрать настройки поставщиков нынешнего состава и отдать двери хоста — для воркеров, поднятых после этого.
    Возвращает, изменились ли они. Сборы — по одному (`state.PROVIDER_JOBS`): прочитанное раньше не ляжет поверх
    прочитанного позже."""
    async with state.PROVIDER_JOBS.held(state.alive):
        found = await collect(state.COMMAND_PROVIDERS)
        changed = found != state.PROVIDER_SETTINGS
        state.PROVIDER_SETTINGS = found
        state.DOOR.set_provider_settings(kernel_serialize_value_non_atomic(found))
    return changed


async def on_settings_changed(payload):
    """Изменились настройки модуля: поставщик состава — собрать заново; значения другие — новое поколение воркеров."""
    if payload.module in state.COMMAND_PROVIDERS and await refresh() and state.HOST is not None:
        state.HOST.renew()
    return None
