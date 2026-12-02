# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля (арх §8, §8в) — обе неатомарные синхронные, отвечают из готового, исключений не бросают.

- `safe_shell_parse_line(line)` — разобрать строку без исполнения: имена команд, число звеньев, конструкции, ошибка
  разбора с местом. Разбор — тот же, что исполняет (на нём стоят утверждения модуля; он нужен и модулю безопасности).
- `get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints)` — значения ключей
  описания `run_shell_command` для подготовки описаний ролями: `commands`, `command_count`, `syntax_notes`. Перечень
  команд — только прошедшие дерево ограничения аргумента `commands` (порядок — как у TyphonHeavy, арх §7 «Фильтрация
  по правам»): нет дерева — всё; в дереве асинхронные узлы — всё (канонизированное поведение); иначе каждое имя —
  синхронным входом движка правил.

# CANON-QUESTION: арх §4 `init` — «публичные функции не регистрирует», а §8 регистрирует `safe_shell_parse_line`;
# резолвер §8в — механика подстановки, которую канон описывает публичной функцией (письмо №1 ядру/ролям). Сделано по
# §8 и §8в."""
from kernel.rules import CheckContext
from modules.safe_shell import state, texts
from modules.safe_shell.lib.safeshell.parser import inspect

COMMANDS_ARGUMENT = 'commands'
KEY_COMMANDS = 'commands'
KEY_COUNT = 'command_count'
KEY_NOTES = 'syntax_notes'


def safe_shell_parse_line(line):
    found = inspect(line if isinstance(line, str) else '', state.HOST.limits)
    return {'ok': found.ok, 'command_names': list(found.command_names), 'link_count': found.link_count,
            'constructs': list(found.constructs), 'error': dict(found.error) if found.error else None}


def _constraint(argument_constraints):
    if not argument_constraints:
        return None
    getter = getattr(argument_constraints, 'get', None)
    return getter(COMMANDS_ARGUMENT) if getter is not None else None


def _permitted(names, tree):
    if tree is None or state.CTX.kernel_assertion_tree_has_async_nodes_atomic(tree):
        return names
    return tuple(name for name in names if tree.check(name, CheckContext(reason_depth=0)) is True)


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    commands = state.COMMANDS
    names = _permitted(tuple(sorted(commands)), _constraint(argument_constraints))
    values = {}
    for key in keys:
        if key == KEY_COMMANDS:
            values[key] = '\n'.join(texts.text('command_line', name=name, description=commands[name]['description'])
                                    for name in names)
        elif key == 'baseline_commands':
            values[key] = ', '.join(name for name in state.SETTINGS.commands.always_available if name in commands) or '—'
        elif key == KEY_COUNT:
            values[key] = len(names)
        elif key == KEY_NOTES:
            values[key] = texts.text('syntax_notes')
        elif key == "system_font_dir":
            gate = state.FONTS
            values[key] = gate.root if gate and state.SETTINGS.paths.auto_system_fonts else ""
    return values


FUNCTIONS = (
    ('safe_shell_parse_line', safe_shell_parse_line,
     'разобрать строку безопасной оболочки без исполнения: имена команд, число звеньев, конструкции, ошибка разбора'),
    ('get_tool_description_variable_value', get_tool_description_variable_value,
     'значения ключей описания run_shell_command (commands, command_count, syntax_notes) для подготовки описаний '
     'ролями; перечень команд — по дереву ограничения аргумента commands'),
)
