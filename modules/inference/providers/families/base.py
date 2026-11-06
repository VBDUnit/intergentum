# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейства протоколов (арх §8.2; ТЗ 2.2 §2.6) — компоненты, не ветки `if`: сериализатор нейтрального запроса в вид
семейства и приведение аргументов нативного вызова к тексту эталона. JSON здесь — чужой протокол (граница линтера
`modules/inference/providers/`).

Нейтральный запрос (результат сборщика §7.1): `{'model', 'system', 'tools'?, 'messages'}`; сообщение —
`{'role', 'content'}` и, где нужно, `tool_calls` (`[{'id', 'name', 'arguments'}]`), `tool_call_id`, `is_error`,
`reasoning`, `reasoning_signature`. `content` — строка либо, с нативными вложениями, список частей (`build/view.py`).

Реестр семейств: имя → экземпляр наследника `Family` (`family.py`); выбор семейства — только здесь (ТЗ 2.2д §1)."""
import json

from modules.inference.providers.families import (anthropic, bedrock, cohere, dummy, gemini, ollama, openai_chat,
                                                openai_responses, scenario)
from modules.inference.providers.families.family import STYLE_USER_INSTRUCTION

FAMILY_DUMMY = dummy.DummyFamily.name
FAMILY_OPENAI_CHAT = openai_chat.OpenAIChatFamily.name
FAMILY_ANTHROPIC = anthropic.AnthropicFamily.name
FAMILY_GEMINI = gemini.GeminiFamily.name
FAMILY_OLLAMA_NATIVE = ollama.OllamaFamily.name
FAMILY_OPENAI_RESPONSES = openai_responses.OpenAIResponsesFamily.name
FAMILY_COHERE = cohere.CohereFamily.name
FAMILY_BEDROCK = bedrock.BedrockFamily.name
FAMILY_SCENARIO = scenario.ScenarioFamily.name
FAMILIES = {item.name: item for item in (dummy.DummyFamily(), openai_chat.OpenAIChatFamily(),
                                         anthropic.AnthropicFamily(), gemini.GeminiFamily(), ollama.OllamaFamily(),
                                         openai_responses.OpenAIResponsesFamily(), cohere.CohereFamily(),
                                         bedrock.BedrockFamily(), scenario.ScenarioFamily())}


def family_of(name):
    """Семейство по имени (`families/family.py::Family`); такого в этой сборке нет — `None` (провайдер непригоден,
    генерация не запускается)."""
    return FAMILIES.get(name)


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
