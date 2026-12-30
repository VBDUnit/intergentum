# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля навыков для модели — по-английски (проза о тулах и ответы тулов — на английском, решение владельца).

Вариативности нет намеренно: ответы `load_skill` редки и несут методичку, повтор формулировки здесь не петля."""

TEXTS = {
    'loaded': 'Skill {name} loaded.\nSkill materials folder: {folder}',
    'no_skill': 'There is no skill named «{name}». The skills you can load are listed in the description of '
                'load_skill.',
    'not_granted': 'Right on {tool} was not granted: {reason}',
    'reason_direct': 'this tool needs a direct right of your role',
    'no_grant_api': 'The rights of this skill were not granted: the system has no role module.',
    'dropped': 'This skill cannot grant rights on: {tools} (they need a direct right of your role).',
    'no_folder_tool': 'The folder of this skill cannot be opened: there is no {tool} tool.',
    'restricted_recipient': 'The recipient is not allowed to load skill «{name}».',
    'now_unavailable': 'Now unavailable: {skills}.',
    'include_outside': 'An include of this skill was not inserted: {reason}',
    'include_failed': 'The includes of this skill were not expanded: {reason}',
    'none_available': 'No skill list confirmed here. Check the skill_name constraints before calling.',
    'mark_defective': ' (some of its rights need a direct right of your role)',
    'footnote': 'Skills marked [*] need a direct right of your role for some of their tools: {skills}.',
    'taught': 'Taught {name} to {target}.',
    'already_knows': '{target} already knows {name}.',
    'refused_target': 'There is no activity {target}.',
    'refused_outside': 'Activity {target} is outside your room.',
    'refused_not_agent': '{target} is not an agent: only agents learn skills.',
    'already_loaded': 'Skill {name} is already loaded: its instructions are in your feed and its tools are yours.',
    'rights_reapplied': 'Processed the current rights declaration of {name} for {target}. Its instructions are already in the feed.',
    'provider_failed': 'Skill {name} could not be loaded: {reason}',
    'refused_request': 'The other worlds could not be asked: {reason}',
    'refused_far': 'Activity {target} was not taught: {reason}',
    'refused_silent': 'Activity {target} was not found; worlds that did not answer within {seconds} s: {silent}.',
    'list_header': '| name | description | module | folder |\n|---|---|---|---|',
    'list_row': '| {name} | {description} | {module} | {folder} |',
    'list_empty': 'No skills are available to you.',
    'author_no_path': 'Give the path of the skill folder or of its SKILL.md.',
    'author_dots': 'The path {path} has «.» or «..» segments: write the path without them.',
    'author_relative': 'The path {path} is relative, and there is no working folder to resolve it: give an absolute '
                       'path.',
    'author_bad_path': 'The path {path} is not accepted: {reason}',
    'author_no_file': 'There is no SKILL.md in {folder}.',
    'author_not_utf8': 'SKILL.md is not UTF-8 text.',
    'author_head': 'Skill in {folder}:',
    'author_problems': 'Problems (the skill will not work as written until they are fixed):',
    'author_clean': 'No problems found.',
    'author_advice': 'Advice:',
    'author_description_size': 'the description has {length} characters; {low}–{high} works best: the first sentence '
                               'says what the skill does, then «Use when…» and «Not for…».',
    'author_body_long': 'the body has {lines} lines; aim for {limit} or less and move details to references/.',
    'author_body_too_long': 'the body has {lines} lines, more than {limit}: move details to references/.',
    'author_grants_block': 'the tool-grants block: {reason}',
    'author_ungrantable': 'a skill cannot grant rights on: {tools} (they need a direct right of a role)',
    'author_rights_unchecked': 'the rights were not checked: the system has no role module.',
    'author_dynamic_rights': 'Rights are determined at load time. The full set of tools cannot be checked statically.',
    'author_include': 'an include is not inserted: {reason}',
    'author_shelve': 'The skill works only after a person copies its folder into the .skills folder of a module; do '
                     'not do it yourself — ask the person.',
    'author_no_tool': 'There is no tool {tool}.',
    'author_constraints_yaml': 'The constraints are not YAML «argument: assertion tree»: {reason}',
    'author_constraints_shape': 'expected one mapping',
    'author_constraint_shape': 'the constraint of {argument} is not an assertion tree (a mapping with assert:)',
    'author_grant_head': 'Right to {tool} (arguments: {arguments}; «?» — optional) for the tool-grants block; with '
                         'several rights keep one tools: list:\n'
                         '```yaml\n{block}\n```',
    'author_grant_tail': 'This is text, not a right: it grants nothing.',
}


def text(key, **values):
    return TEXTS[key].format(**values)
