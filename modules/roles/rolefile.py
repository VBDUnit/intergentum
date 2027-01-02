# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор файла роли (ТЗ 2.5 §2.3; арх модуля, справочный блок «Файл роли»).

Файл — `.md`: шапка строгим YAML ядра между строками `---` в начале файла, дальше проза роли (по-английски). Ключи
шапки — английские: `name` (по конвенции `names.py`), `titles` и `description` (словари языков с обязательными), `tools`
(права в формате сообщения-права, без `description` — описание берётся у тула при сборке), `deny` (имена тулов под
запретом), `task_in_prose`. Всё прочее — файл не роль: `RoleFileError` с причиной. Здесь только форма шапки: живы ли
тулы и деревья ограничений, решает сборка набора."""
import dataclasses

from kernel.language import REQUIRED_LANGUAGES
from modules.roles import names, trees

FENCE = '---'
KEYS = frozenset(('name', 'titles', 'description', 'task_in_prose', 'standalone', 'tools', 'deny'))
RIGHT_KEYS = frozenset(('tool', 'taboo_kept', 'arguments'))
ARGUMENT_KEYS = frozenset(('constraint', 'uses'))


class RoleFileError(ValueError):
    """Текст — не файл роли; причина — словами."""


@dataclasses.dataclass(frozen=True)
class RoleFile:
    name: str
    titles: dict
    description: dict
    task_in_prose: bool
    tools: tuple
    deny: tuple
    prose: str
    standalone: bool = False


def _split(text):
    """Текст → (шапка, проза)."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip('\r\n') != FENCE:
        raise RoleFileError('нет шапки: первая строка файла роли — «---»')
    for index in range(1, len(lines)):
        if lines[index].rstrip('\r\n') == FENCE:
            return ''.join(lines[1:index]), ''.join(lines[index + 1:])
    raise RoleFileError('шапка не закрыта строкой «---»')


def _languages(header, key):
    value = header.get(key)
    if not isinstance(value, dict) or not all(isinstance(text, str) for text in value.values()):
        raise RoleFileError(f'«{key}» — словарь языков: язык → текст')
    missing = [language for language in REQUIRED_LANGUAGES if not value.get(language)]
    if missing:
        raise RoleFileError(f'в «{key}» нет обязательных языков: {", ".join(missing)}')
    return dict(value)


def _strings(value, what):
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise RoleFileError(f'{what} — блочный список строк')
    return tuple(value)


def check_right(ctx, right, index):
    """Право в формате файла роли (`tool`, `taboo_kept`, `arguments`) → исполняемая декларация без grant: none; иначе `RoleFileError` с причиной."""
    where = f'право №{index + 1} в «tools»'
    if not isinstance(right, dict):
        raise RoleFileError(f'{where} — отображение')
    unknown = sorted(set(right) - RIGHT_KEYS)
    if unknown:
        raise RoleFileError(f'{where}: неизвестные ключи {", ".join(unknown)} (описание тула в роли не пишется — его '
                            f'берут у тула)')
    if not isinstance(right.get('tool'), str) or not right['tool']:
        raise RoleFileError(f'{where}: нет имени тула «tool»')
    if 'taboo_kept' in right:
        _strings(right['taboo_kept'], f'{where}: «taboo_kept»')
    arguments = right.get('arguments', {})
    if not isinstance(arguments, dict):
        raise RoleFileError(f'{where}: «arguments» — отображение «имя аргумента → ограничение»')
    omitted = set()
    for argument, spec in arguments.items():
        if isinstance(spec, dict) and 'grant' in spec:
            if spec != {'grant': 'none'}:
                raise RoleFileError(f'{where}: {argument}: grant: none должно быть единственным полем')
            omitted.add(argument)
            continue
        if not isinstance(spec, dict) or not spec or set(spec) - ARGUMENT_KEYS:
            raise RoleFileError(f'{where}: аргумент «{argument}» — отображение с ключами constraint и uses')
        if 'constraint' in spec and not isinstance(spec['constraint'], str):
            raise RoleFileError(f'{where}: ограничение аргумента «{argument}» — дерево текстом блок-литералом')
        # Разбираем только форму списка. Имена утверждений провайдеров могут быть ещё не зарегистрированы.
        if 'constraint' in spec and (right['tool'].casefold(), str(argument).casefold()) in trees.NAME_LISTS:
            try:
                documents = ctx.kernel_parse_strict_yaml_non_atomic(spec['constraint'])
            except ValueError as error:
                raise RoleFileError(f'{where}: {argument}: {error}') from None
            for document in documents:
                problem = trees.list_problem(document)
                if problem:
                    raise RoleFileError(f'{where}: {argument}: {problem}')
        if 'uses' in spec:
            _strings(spec['uses'], f'{where}: «uses» аргумента «{argument}»')
    if not omitted:
        return right
    found = ctx.kernel_find_tool_atomic(right['tool'], True)
    if found is not None:
        info = found[0]
        meta = dict(info.meta)
        optional = {arg.name for arg in info.arguments if arg.optional}
        absent = set(meta.get('roles.conditional_optional_arguments', ())) - {arg.name for arg in info.arguments}
        invalid = omitted - (optional | absent)
        invalid.update(omitted.intersection(meta.get('roles.required_grant_constraints', ())))
        if invalid:
            raise RoleFileError(f'{where}: {right["tool"]}: grant: none недопустимо для {", ".join(sorted(invalid))}')
    return {**right, 'arguments': {name: spec for name, spec in arguments.items() if name not in omitted}}


def parse(ctx, text):
    """Текст файла роли → `RoleFile`; не роль — `RoleFileError` с причиной."""
    if not isinstance(text, str):
        raise RoleFileError('файл роли — текст')
    head, prose = _split(text)
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(head)
    except ValueError as error:
        raise RoleFileError(f'шапка — не строгий YAML: {error}') from None
    if len(documents) != 1 or not isinstance(documents[0], dict):
        raise RoleFileError('шапка — одно отображение строгого YAML')
    header = documents[0]
    unknown = sorted(set(header) - KEYS)
    if unknown:
        raise RoleFileError(f'неизвестные ключи шапки: {", ".join(unknown)}')
    name = header.get('name')
    if not names.is_valid(name):
        raise RoleFileError(f'имя роли {name!r} не по конвенции: сегменты через точку, сегмент — латиница, цифры и '
                            f'«_», первый символ не цифра')
    task_in_prose = header.get('task_in_prose', False)
    if not isinstance(task_in_prose, bool):
        raise RoleFileError('«task_in_prose» — true или false')
    standalone = header.get('standalone', False)
    if not isinstance(standalone, bool):
        raise RoleFileError('«standalone» — true или false')
    tools = header.get('tools', [])
    if not isinstance(tools, list):
        raise RoleFileError('«tools» — блочный список прав')
    deny = _strings(header['deny'], '«deny»') if 'deny' in header else ()
    return RoleFile(name, _languages(header, 'titles'), _languages(header, 'description'), task_in_prose,
                    tuple(check_right(ctx, right, index) for index, right in enumerate(tools)), deny, prose, standalone)
