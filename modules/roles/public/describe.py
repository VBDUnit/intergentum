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
арх модуля)."""
from modules.roles import state

ANNOUNCES = 'role_announces'
ROLE_ARGUMENT = 'role'
NONE_TEXT = 'No roles are available to you.'


def _allowed(entry, tree):
    if tree is None or tree.has_async_nodes:
        return True
    return tree.check(entry.address) is True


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


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    """Пачка ключей → словарь значений (только своих ключей)."""
    return {key: announces(argument_constraints) for key in keys if key == ANNOUNCES}
