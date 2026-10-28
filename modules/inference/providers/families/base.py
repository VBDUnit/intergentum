# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейства протоколов (арх §8.2; ТЗ 2.2 §2.6) — компоненты, не ветки `if`: сериализатор нейтрального запроса в вид
семейства и приведение аргументов нативного вызова к тексту эталона. JSON здесь — чужой протокол (граница линтера
`modules/inference/providers/`).

Нейтральный запрос (результат сборщика §7.1): `{'model', 'system', 'tools'?, 'messages'}`; сообщение —
`{'role', 'content'}` и, где нужно, `tool_calls` (`[{'id', 'name', 'arguments'}]`), `tool_call_id`, `is_error`,
`reasoning`, `reasoning_signature`. `content` — строка либо, с нативными вложениями, список частей (`build/view.py`).

Политика трансляции (арх §7.3), минимум этого захода: какие типы семейство доставляет нативно — base64-инлайном в
запросе; прочее политика конвертации отдаёт заглушкой."""
import json

from modules.inference.providers.families import openai_chat

FAMILY_DUMMY = 'DUMMY'
FAMILY_OPENAI_CHAT = 'OPENAI_CHAT'


#: Нативно доставляемые типы по семействам (дамми — как Chat Completions: стенд проверяет тот же путь).
NATIVE_TYPES = {FAMILY_DUMMY: openai_chat.IMAGE_TYPES, FAMILY_OPENAI_CHAT: openai_chat.IMAGE_TYPES}
TEXT_PLAIN = 'text/plain'


def delivers(family, media_type):
    """Доставит ли семейство вложение этого типа нативно."""
    return media_type in NATIVE_TYPES.get(family, ())


def accepted_types(family, modalities):
    """Типы, которые модель ест: текст всегда и нативные типы семейства по её модальностям (семейство типа —
    модальность: `image/png` — `image`)."""
    native = sorted(kind for kind in NATIVE_TYPES.get(family, ()) if kind.split('/', 1)[0] in modalities)
    return (TEXT_PLAIN,) + tuple(native)


def serialize_dummy(request, quirks):
    """Дамми принимает нейтральный запрос как есть: значение на границе акта — словарь."""
    return request


def serializer(family):
    """Сериализатор семейства `(запрос, квирки диалекта) → тело`; семейства ещё нет — `None` (провайдер непригоден,
    генерация не запускается)."""
    return {FAMILY_DUMMY: serialize_dummy, FAMILY_OPENAI_CHAT: openai_chat.serialize}.get(family)


#: Способы `continuation` (арх §17а; `continuation_style` слитой карточки): `user_instruction` собирает сборщик —
#: он есть у любого семейства; остальные — сериализатор семейства. Дамми принимает любой (запрос виден тесту как есть).
STYLE_USER_INSTRUCTION = 'user_instruction'
CONTINUATION_STYLES = {
    FAMILY_DUMMY: frozenset(('autoprefill', 'prefix_flag', 'continue_final_message', 'prefill',
                             STYLE_USER_INSTRUCTION)),
    FAMILY_OPENAI_CHAT: frozenset(openai_chat.CONTINUATION_STYLES + (STYLE_USER_INSTRUCTION,)),
}


def continues(family, style):
    """Умеет ли семейство доделать ответ этим способом (`none` и незнакомый — нет)."""
    return style in CONTINUATION_STYLES.get(family, ())


def parser_flags(family, quirks):
    """Что парсеру семейства нужно знать о диалекте — опции `begin` (тело акта конфигурации не видит)."""
    if family == FAMILY_OPENAI_CHAT:
        return openai_chat.parser_flags(quirks)
    return {}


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
