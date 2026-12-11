# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Резолвер подстановок в описаниях тулов модуля ролей (конвенция арх 060 «Функция-резолвер»; ТЗ 2.5 §2.10).

Ключ `role_announces` — анонсы ролей в описании `create_agent` (и `create_agent_extended`, `create_agent_room`): роли
поиска, прогнанные деревом ограничения аргумента `role` того права, для которого готовится описание. Анонс ⇔ право по
построению: роль, которую создавать нельзя, агент не видит (приём `load_skill`, 110 §7.3). Дерево с асинхронными
узлами синхронно не проверить — честный фолбэк канона 060 «не смогли отфильтровать — отдаём всё». Ограничения нет —
отдаём всё.

Класс — неатомарная синхронная; **за данными не ходит** (060): список ролей перечитывает асинхронная сборка набора
перед описаниями (`state.CATALOG`, решение архитектора 22.10), резолвер берёт его готовым. Чужие ключи — не наш ответ.
Описание отрисовано один раз при установке роли: роль, появившаяся позже, видна после переустановки («цена заморозки»
арх модуля).

Ключи `inference.provider_count` / `inference.provider_list` — провайдеры, которых можно назвать субагенту (каркас
описания `create_agent` арх модуля; решение архитектора 23.10 «всегда владелец тула»): их собирает у инференса та же
сборка (`build.providers`). Не по праву: список — карта, не разрешение (оговорка каркаса про ограничения аргумента
`provider`). Число — числом: оно идёт в условие `{{#iif}}` (060). Данных нет — «провайдер один»: блок методологии под
условием «больше одного» не рисуется."""
from kernel.rules import AssertionContextError
from modules.roles import state

ANNOUNCES = 'role_announces'
ROLE_ARGUMENT = 'role'
NONE_TEXT = 'No roles are available to you.'
PROVIDER_COUNT = 'inference.provider_count'
PROVIDER_LIST = 'inference.provider_list'
#: Умолчание без данных: провайдер один — тот, что у системы по умолчанию (выбирать не из чего).
UNKNOWN_COUNT = 1
UNKNOWN_LIST = 'Only the default provider is available.'
NO_PROVIDERS_TEXT = 'No providers are available to name.'


def _allowed(entry, tree):
    if tree is None or tree.has_async_nodes:
        return True
    try:
        return tree.check(entry.address) is True
    except AssertionContextError:
        # Role messages are built before their recipient exists. Check again on the actual call.
        return True


def announces(constraints):
    """Строки анонсов: `- адрес: описание` на языке описаний; ни одной — честное «ролей нет»."""
    found = state.CATALOG
    if found is None:
        return NONE_TEXT
    tree = (constraints or {}).get(ROLE_ARGUMENT)
    language = state.SETTINGS.descriptions.inference_language
    lines = [f'- {entry.address}: {entry.description.get(language) or entry.description["en"]}'
             for entry in found.roles if _allowed(entry, tree)]
    return '\n'.join(lines) if lines else NONE_TEXT


def provider_count():
    found = state.PROVIDERS
    return UNKNOWN_COUNT if found is None else found.count


def _provider_line(item):
    parts = [f'{item["placement"]}, {item["family"]}']
    if item.get('default_model'):
        parts.append(f'default model {item["default_model"]}')
    if item.get('models'):
        parts.append(f'models: {", ".join(item["models"])}')
    line = f'- {item["name"]}: {"; ".join(parts)}'
    return f'{line} (system default)' if item.get('default') else line


def provider_list():
    """Строки `- имя: размещение, семейство; модель по умолчанию; модели` и пометка умолчания системы."""
    found = state.PROVIDERS
    if found is None:
        return UNKNOWN_LIST
    return '\n'.join(_provider_line(item) for item in found.items) or NO_PROVIDERS_TEXT


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    """Пачка ключей → словарь значений (только своих ключей)."""
    answers = {ANNOUNCES: lambda: announces(argument_constraints), PROVIDER_COUNT: provider_count,
               PROVIDER_LIST: provider_list}
    return {key: answers[key]() for key in keys if key in answers}
