# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля навыков для модели — по-английски (проза о тулах и ответы тулов — на английском, решение владельца).

Вариативности нет намеренно: ответы `load_skill` редки и несут методичку, повтор формулировки здесь не петля."""

TEXTS = {
    'loaded': 'Skill {name} loaded. Folder: {folder}',
    'no_skill': 'There is no skill named «{name}». The skills you can load are listed in the description of '
                'load_skill.',
    'not_granted': 'Right on {tool} was not granted: {reason}',
    'reason_direct': 'this tool needs a direct right of your role',
    'no_grant_api': 'The rights of this skill were not granted: the system has no role module.',
    'dropped': 'This skill cannot grant rights on: {tools} (they need a direct right of your role).',
    'no_folder_tool': 'The folder of this skill cannot be opened: there is no {tool} tool.',
    'now_unavailable': 'Now unavailable: {skills}.',
    'include_outside': 'An include of this skill was not inserted: {reason}',
    'include_failed': 'The includes of this skill were not expanded: {reason}',
    'none_available': 'No skills are available to you.',
    'mark_defective': ' (some of its rights need a direct right of your role)',
    'footnote': 'Skills marked [*] need a direct right of your role for some of their tools: {skills}.',
    'taught': 'Taught {name} to {target}.',
    'already_knows': '{target} already knows {name}.',
    'refused_target': 'There is no activity {target}.',
    'refused_outside': 'Activity {target} is outside your room.',
    'list_header': '| name | description | module | folder |\n|---|---|---|---|',
    'list_row': '| {name} | {description} | {module} | {folder} |',
    'list_empty': 'No skills are available to you.',
}


def text(key, **values):
    return TEXTS[key].format(**values)
