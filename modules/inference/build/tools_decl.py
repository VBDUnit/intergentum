# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объявления тулов из сообщений-прав (арх §7.1 п.2, канон v26.55; ТЗ 2.5 §5). Право читает распознаватель —
формат права его приложение (решение 22.10): публичная функция `recognizer_parse_right` по обязательной процедуре 060
отдаёт имя тула, запрет, `description` тула и описания аргументов — готовые тексты (их отрисовал модуль ролей). Чего в
праве нет — английское описание из реестра; аргументы, их виды (`text`/`chunks` — строка) и обязательность — из
реестра. Ограничения — только прозой права; в схему провайдера не переводятся. Имена не переименовываются.

Распознавателя или функции нет — тулы модели не объявляются (вызвать их всё равно некому), WARNING один раз на жизнь
модуля. Признаёт ли право машина прав (запрет по родословной, слабое без сильного) — тоже вопрос распознавателю."""
from kernel.modules.model import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.inference import state

RECOGNIZER = 'recognizer'
PARSE_FUNCTION = 'recognizer_parse_right'
ALLOWED_FUNCTION = 'recognizer_is_tool_allowed'
LANGUAGE = 'en'


def reader(ctx):
    """Функции распознавателя для прав по процедуре 060 → `(разбор есть, проверка есть)`; разбора нет — разовый
    WARNING, тулы не объявляются."""
    functions = ({item.name: item.function_class for item in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)}
                 if ctx.kernel_module_exists_atomic(RECOGNIZER) else {})
    parse = functions.get(PARSE_FUNCTION) == FUNCTION_NON_ATOMIC
    if not parse and state.RIGHTS_BLIND.compare_exchange(0, 1) == 0:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.recognizer_unavailable',
                                 f'нет распознавателя или его функции {PARSE_FUNCTION}: права не читаются — тулы модели '
                                 f'не объявляются')
    return parse, functions.get(ALLOWED_FUNCTION) == FUNCTION_ATOMIC


def parse_right(ctx, message):
    """Разбор права распознавателем: словарь `tool`, `deny`, `extended`, `description`, `arguments` либо `None` — не
    право или битый текст."""
    return ctx.kernel_call_module_function_non_atomic(RECOGNIZER, PARSE_FUNCTION, message)


def declaration(ctx, right):
    """Объявление тула провайдеру по разобранному праву либо `None` — тула нет в реестре."""
    found = ctx.kernel_find_tool_atomic(right['tool'], True)
    if found is None:
        return None
    info, _by_alias = found
    texts = right['arguments']
    properties = {}
    required = []
    for argument in info.arguments:
        if argument.optional and argument.name.startswith('hidden_'):
            continue
        properties[argument.name] = {'type': 'string',
                                     'description': texts.get(argument.name) or info.describe_argument(argument.name,
                                                                                                        LANGUAGE)}
        if not argument.optional:
            required.append(argument.name)
    return {'name': info.name, 'description': right['description'] or info.describe(LANGUAGE),
            'parameters': {'type': 'object', 'properties': properties, 'required': required}}


def allowed(ctx, agent_id, name):
    """Признаёт ли машина прав распознавателя тул агенту (запрет по родословной, слабое без сильного)."""
    return ctx.kernel_call_module_function_atomic(RECOGNIZER, ALLOWED_FUNCTION, agent_id, name)['allowed'] is True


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
