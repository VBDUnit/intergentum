# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение прав распознавателем и единое представление объявлений для обоих режимов провайдера."""
from kernel.modules.model import FUNCTION_NON_ATOMIC
from kernel.modules.errors import ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError
from kernel.notifications import SEVERITY_WARNING
from modules.inference import state

RECOGNIZER = 'recognizer'
PARSE_FUNCTION = 'recognizer_parse_right'
PRESENTATIONS = 'recognizer_tool_presentations'
_UNAVAILABLE = (ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError)


def reader(ctx):
    functions = ({item.name: item.function_class for item in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)}
                 if ctx.kernel_module_exists_atomic(RECOGNIZER) else {})
    ready = all(functions.get(name) == FUNCTION_NON_ATOMIC for name in (PARSE_FUNCTION, PRESENTATIONS))
    if not ready and state.RIGHTS_BLIND.compare_exchange(0, 1) == 0:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.recognizer_unavailable',
                                 'распознаватель не может подготовить объявления тулов')
    return ready


def parse_right(ctx, message):
    try:
        return ctx.kernel_call_module_function_non_atomic(RECOGNIZER, PARSE_FUNCTION, message)
    except _UNAVAILABLE:
        return None


def declarations(ctx, agent_id, names):
    if not names:
        return []
    try:
        items = ctx.kernel_call_module_function_non_atomic(RECOGNIZER, PRESENTATIONS, agent_id, tuple(names))
    except _UNAVAILABLE:
        return []
    result = []
    for item in items.values():
        properties = {name: {'type': 'string', 'description': text} for name, text in item['arguments'].items()}
        result.append({'name': item['name'], 'description': item['description'],
                       'parameters': {'type': 'object', 'properties': properties, 'required': item['required']}})
    return result


def as_text(declarations, heading):
    """Тулы блоком в `system` (`tools_placement = system_text`): имя, описание, аргументы."""
    lines = [heading]
    for item in declarations:
        lines.append(f'- {item["name"]}: {item["description"]}')
        for argument, spec in item['parameters']['properties'].items():
            mark = '' if argument in item['parameters']['required'] else ' (optional)'
            lines.append(f'  - {argument}{mark}: {spec["description"]}')
    return '\n'.join(lines)


#: Значения-заглушки примера вызова: однострочное и многострочное — чтобы пример показал обе формы записи значения.
EXAMPLE_VALUES = ('<value>', '<line 1>\n<line 2>')


def call_example(ctx, declaration):
    """Пример вызова для инструкции формата (`tools_placement = system_text`, решение владельца 03.11): первый тул
    модели, до двух его аргументов с заглушками — ЭТАЛОННОЙ ПЕЧАТЬЮ ЯДРА (`kernel_generate_tool_call_text_atomic`):
    тот же формат, что пишут в ленту тулы и читает распознаватель с полной надёжностью; своего формата здесь нет."""
    names = list(declaration['parameters']['properties'])[:len(EXAMPLE_VALUES)]
    return ctx.kernel_generate_tool_call_text_atomic(declaration['name'], tuple(zip(names, EXAMPLE_VALUES)))
