# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение снимка ленты для сборки (арх §7.1): мета сообщения — по имени ключа в любой видимой области (писатели ключей
разные: `type` — глобальный, `answer` — полулокальный распознавателя, `inference.field` — полулокальный инференса);
слот — канон 110 §1 в проекции инференса (0 чанков + `answer`); текст чанков — с вложениями видимой формой (010 §6)."""

ANSWER_KEY = 'answer'
TYPE_KEY = 'type'
HIDDEN_KEY = 'inference.hidden'
OVERRIDE_KEY = 'inference.author_override'
FIELD_KEY = 'inference.field'
CALL_ID_KEY = 'inference.call_id'
SIGNATURE_KEY = 'inference.signature'
STAMP_KEY = 'inference.provider_stamp'
RECOGNIZER_TOOL_KEY = 'recognizer.tool'
RECOGNIZER_ARGS_KEY = 'recognizer.args'
RECOGNIZER_CALL_ID_KEY = 'recognizer.call_id'
RECOGNIZER_REFUSED_KEY = 'recognizer.refused'
#: Ответ оборван (М-5) и паспорт ответа — ключи записи ответа (`pipeline/answer.py`); сборщик читает их для
#: `continuation`.
INTERRUPTED_KEY = 'inference.interrupted'
USAGE_KEY = 'inference.usage'
FIELD_CONTENT = 'content'
FIELD_THINKING = 'thinking'
FIELD_TOOL_CALLS = 'tool_calls'


def meta(message):
    """Мета снимка сообщения словарём «имя → значение» (видимые вызывающему пары)."""
    return {key.name: value for key, value in message.meta}


def chunk_value(chunk, name):
    """Значение ключа меты чанка по имени (любая видимая область) либо `None`."""
    found, value = chunk.meta.find_visible(name)
    return value if found else None


def author(message, values=None):
    """Автор сообщения так, как его видит инференс (вердикт Р26 20.10): `inference.author_override` затеняет поле
    автора; пометки нет — поле автора. `values` — мета снимка (`meta`); без неё — живое сообщение."""
    override = message.meta.find_visible(OVERRIDE_KEY)[1] if values is None else values.get(OVERRIDE_KEY)
    return override if isinstance(override, str) and override else message.author


def is_own(message, agent_id, values=None):
    """Автор (затенённый) — сам агент: поле автора либо пометка с id агента текстом."""
    perceived = author(message, values)
    return perceived == agent_id.value if isinstance(perceived, str) else perceived == agent_id


def is_slot(message, values=None):
    values = meta(message) if values is None else values
    return not message.chunks and values.get(ANSWER_KEY) is True


def chunk_text(chunk):
    """Текст чанка для модели: текстовый — сам текст, бинарный и заглушка — видимое имя."""
    text = getattr(chunk, 'text', None)
    return text if text is not None else chunk.visible_name


def plain_text(message):
    """Текст сообщения «мира»: чанки подряд, вложения — видимым именем, разделитель — перевод строки."""
    return '\n'.join(chunk_text(chunk) for chunk in message.chunks)
