# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объявления тулов из сообщений-прав (арх §7.1 п.2, канон v26.55): имя — из YAML права (ключ `tool`, как в эталонном
вызове; схема ключей прав ролями ещё не финализирована — арх ролей §18), описание — `description` права либо
английское описание тула из реестра, аргументы и их виды — из реестра (`text`/`chunks` — строка; вложения — имена по
одному на строку). Ограничения — только прозой права; в схему провайдера не переводятся. Имена не переименовываются.

Запреты по родословной — публичной функцией распознавателя по обязательной процедуре 060 (вердикт И7): распознавателя
или функции нет — без фильтра."""
from kernel.modules.model import FUNCTION_ATOMIC

RECOGNIZER = 'recognizer'
ALLOWED_FUNCTION = 'recognizer_is_tool_allowed'
NAME_KEY = 'tool'
DESCRIPTION_KEY = 'description'
CONSTRAINTS_KEY = 'constraints'
LANGUAGE = 'en'


def parse_right(ctx, text):
    """`(имя, проза)` права либо `(None, None)` — текст не строгий YAML или в нём нет имени тула."""
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(text)
    except ValueError:
        return None, None
    first = documents[0] if documents else None
    if not isinstance(first, dict) or not isinstance(first.get(NAME_KEY), str) or not first[NAME_KEY].strip():
        return None, None
    prose = [str(first[key]) for key in (DESCRIPTION_KEY, CONSTRAINTS_KEY) if first.get(key)]
    return first[NAME_KEY].strip(), '\n'.join(prose)


def declaration(ctx, name, prose):
    """Объявление тула провайдеру либо `None` — тула нет в реестре."""
    found = ctx.kernel_find_tool_atomic(name, True)
    if found is None:
        return None
    info, _by_alias = found
    properties = {}
    required = []
    for argument in info.arguments:
        properties[argument.name] = {'type': 'string', 'description': info.describe_argument(argument.name, LANGUAGE)}
        if not argument.optional:
            required.append(argument.name)
    return {'name': info.name, 'description': prose or info.describe(LANGUAGE),
            'parameters': {'type': 'object', 'properties': properties, 'required': required}}


def allowed(ctx, agent_id, name):
    """Запрет по родословной — вопросом распознавателю по процедуре 060; ответа нет — разрешено."""
    if not ctx.kernel_module_exists_atomic(RECOGNIZER):
        return True
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)}
    function = functions.get(ALLOWED_FUNCTION)
    if function is None or function.function_class != FUNCTION_ATOMIC:
        return True
    return bool(ctx.kernel_call_module_function_atomic(RECOGNIZER, ALLOWED_FUNCTION, agent_id, name))


def as_text(declarations, heading):
    """Тулы блоком в `system` (`tools_placement = system_text`): имя, описание, аргументы."""
    lines = [heading]
    for item in declarations:
        lines.append(f'- {item["name"]}: {item["description"]}')
        for argument, spec in item['parameters']['properties'].items():
            mark = '' if argument in item['parameters']['required'] else ' (optional)'
            lines.append(f'  - {argument}{mark}: {spec["description"]}')
    return '\n'.join(lines)
