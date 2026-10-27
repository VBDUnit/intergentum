# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки модулей-поставщиков — воркеру интерпретатора при старте (арх II.4.7, решение архитектора 27.10, v26.113).

Воркер при подъёме получает настройки каждого модуля, чьи фасады вошли в каталог; фасад читает их там, своего чтения
файла настроек у него нет. Хозяин берёт текст настроек существующей дверью ядра `kernel_read_settings_text_async`
(`060`): секретные поля в нём уже маской — в воркер секреты не едут. Текст разбирается `tomllib` (свой парсер не
пишется), секция ядра `[module]` отбрасывается, итог `{модуль: {секция: {ключ: значение}}}` уходит библиотеке одним
блоком 078 (`kernel_serialize_value_non_atomic`) — `set_provider_settings` (TyphonHeavy 0.8.0). Дальше — библиотека:
блок едет исполнителю в окружении запуска, там он — модуль `provider_settings` (`get(модуль)`, `SETTINGS`).

Смена настроек поставщика (`module_settings_changed_atomic`) — как смена состава фасадов: объявление нового блока
закрывает пул библиотеки — простаивающие исполнители гасятся, новые задачи получают исполнителей с новым блоком.
Поэтому блок объявляется, только когда значения другие."""
import tomllib

from kernel.serialization import kernel_serialize_value_non_atomic
from modules.typhon_heavy import state
from modules.typhon_heavy.lib import typhon_heavy as lib

#: Секция ядра в файле настроек модуля — фасадам не нужна.
MODULE_SECTION = 'module'


def providers():
    """Модули, чьи фасады вошли в каталог (доп-каталоги настроек модуля не имеют), — в порядке имён пакетов."""
    catalog = state.CATALOG
    if catalog is None:
        return ()
    return tuple(dict.fromkeys(package.module for package in catalog.packages if package.module is not None))


async def collect(modules):
    """Настройки модулей `{модуль: {секция: …}}` по их текстам настроек (секреты — маской)."""
    found = {}
    for name in modules:
        values = tomllib.loads((await state.CTX.kernel_read_settings_text_async(name)).text)
        values.pop(MODULE_SECTION, None)
        found[name] = values
    return found


async def refresh():
    """Собрать настройки поставщиков нынешнего каталога и объявить библиотеке, если они другие. Сборы — по одному
    (`state.PROVIDER_JOBS`): прочитанное раньше не ляжет поверх прочитанного позже. Возвращает, объявлен ли блок."""
    async with state.PROVIDER_JOBS.held(state.alive):
        found = await collect(providers())
        if found == state.PROVIDER_SETTINGS and lib.get_provider_settings() is not None:
            return False
        lib.set_provider_settings(kernel_serialize_value_non_atomic(found))
        state.PROVIDER_SETTINGS = found
    return True


async def on_settings_changed(payload):
    """Изменились настройки модуля: поставщик каталога — собрать заново."""
    if payload.module in providers():
        await refresh()
    return None
