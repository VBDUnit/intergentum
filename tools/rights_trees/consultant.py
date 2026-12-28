#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор прав роли консультанта (`modules/roles/.roles/consultant.md`, решение владельца 09.11): консультант
объясняет человеку устройство системы по её документации. Оснастка разработки, не код системы.

Список навыков формируется здесь. Права на общение берутся из роли reviewer. Файловые права принадлежат
самой роли консультанта, включая ограничения docs_* и зависимости аргументов поиска. Генератор сохраняет их
при обновлении. Их поведение проверяет tests/stand/rights/scenario_stock_rights.py.

Триада: веба нет, чужих процессов нет — данные наружу не уходят (`tools/lint/data/triad_tools.toml`).

Запуск (из корня репозитория):
    python tools/rights_trees/consultant.py           — напечатать блок `tools:`;
    python tools/rights_trees/consultant.py --write   — записать его в роль;
    python tools/rights_trees/consultant.py --check   — код выхода 1, если роль разошлась с генератором."""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ROLE = os.path.join(ROOT, 'modules', 'roles', '.roles', 'consultant.md')
SKILLS = ('documents-reading', 'documents-making', 'documents-design', 'color-and-light', 'python-scripting')
#: Лестница — как у `reviewer` (вопрос вверх ближайшему живому агенту-родителю, итог): блоки берутся из его шапки.
REVIEWER = os.path.join(ROOT, 'modules', 'roles', '.roles', 'reviewer.md')
LADDER = ('get_alive_parent_id', 'send_message', 'finish_task')


def _skills():
    spec = importlib.util.spec_from_file_location('rights_trees_skills', os.path.join(HERE, 'skills.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S = _skills()


def _tools_only(section):
    """Секция `tools:` без ключей шапки после неё (`deny:` и др.): до первой строки без отступа."""
    lines = section.split('\n')
    end = next((i for i in range(1, len(lines)) if lines[i] and not lines[i].startswith(' ')), len(lines))
    return '\n'.join(lines[:end]).rstrip('\n') + '\n'


def _role_rights(path):
    with open(path, encoding='utf-8') as stream:
        text = stream.read()
    head = text.split('\n---\n', 1)[0]
    return S._blocks(_tools_only('tools:\n' + head.split('\ntools:\n', 1)[1]))


def section(text):
    """Обновить только управляемые блоки на их местах, включая случай изменения порядка прав."""
    tools = _tools_only('tools:\n' + text.split('\ntools:\n', 1)[1])
    blocks = S._blocks(tools)
    if tools != 'tools:\n' + '\n'.join(blocks.values()) + '\n':
        raise ValueError('Не удалось однозначно выделить права консультанта')
    blocks['load_skill'] = S._render('load_skill', {'skill_name': S.values(SKILLS)})
    ladder = _role_rights(REVIEWER)
    for tool in LADDER:
        blocks[tool] = ladder[tool]
    return 'tools:\n' + '\n'.join(blocks.values()) + '\n'


def render(text):
    """Сохранить прочие поля шапки и прозу роли."""
    head, rest = text.split('\ntools:\n', 1)
    tools = _tools_only('tools:\n' + rest)
    return head + '\n' + section(text) + ('tools:\n' + rest)[len(tools):]


def main(argv):
    with open(ROLE, encoding='utf-8') as stream:
        text = stream.read()
    if '--check' in argv:
        return 0 if render(text) == text else 1
    if '--write' in argv:
        made = render(text)
        with open(ROLE, 'w', encoding='utf-8') as stream:
            stream.write(made)
    else:
        sys.stdout.write(section(text))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
