# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейства протоколов (арх §8.2; ТЗ 2.2 §2.6) — компоненты, не ветки `if`: сериализатор нейтрального запроса в вид
семейства и приведение аргументов нативного вызова к тексту эталона. JSON здесь — чужой протокол (граница линтера
`modules/inference/providers/`).

Нейтральный запрос (результат сборщика §7.1): `{'model', 'system', 'tools'?, 'messages'}`; сообщение —
`{'role', 'content'}` и, где нужно, `tool_calls` (`[{'id', 'name', 'arguments'}]`), `tool_call_id`, `is_error`,
`reasoning`, `reasoning_signature`."""
import json

FAMILY_DUMMY = 'DUMMY'
FAMILY_OPENAI_CHAT = 'OPENAI_CHAT'


def serialize_dummy(request):
    """Дамми принимает нейтральный запрос как есть: значение на границе акта — словарь."""
    return request


SERIALIZERS = {FAMILY_DUMMY: serialize_dummy}


def serializer(family):
    """Сериализатор семейства; семейства ещё нет — `None` (провайдер непригоден, генерация не запускается)."""
    return SERIALIZERS.get(family)


def argument_text(value):
    """Значение аргумента нативного вызова — текстом для эталонной печати: строка как есть, прочее — JSON."""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def call_arguments(arguments):
    """Аргументы нативного вызова — пары «имя → текст»; не словарь — `None` (вызов не разобран)."""
    if not isinstance(arguments, dict):
        return None
    return tuple((str(name), argument_text(value)) for name, value in arguments.items())
