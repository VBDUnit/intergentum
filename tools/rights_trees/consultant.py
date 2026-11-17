#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор прав роли консультанта (`modules/roles/.roles/consultant.md`, решение владельца 09.11): консультант
объясняет человеку устройство системы по её документации. Оснастка разработки, не код системы.

Права:
- чтение (`list_dir`, `get_file_info`, `read_file`, `read_binary_file`, `search_files`) — рабочая папка, носители и
  документация установки: `{{global.kernel_local_launch_dir}}/docs_ru`, `{{global.kernel_local_launch_dir}}/docs_eng`; деревья — из блока навыка
  `files-read`, заменена только граница пути;
- запись (`write_file`) — только рабочая папка и носители (дерево навыка `files`);
- двери: `run_python` (TyphonHeavy, фасады документов) и `run_shell_command` (safe_shell, только читающие команды):
  строка `paths` — документация только на чтение (`r`), рабочая папка — `r`, `w`, `rw`;
- `load_skill` — навыки документов (прочитать вложение человека, оформить ответ документом);
- лестница — блоки шапки `reviewer`: `get_alive_parent_id`, `send_message` ближайшему живому агенту-родителю,
  `finish_task`.

Триада: веба нет, чужих процессов нет — данные наружу не уходят (`tools/lint/data/triad_tools.toml`).

Запуск (из корня репозитория):
    python tools/rights_trees/consultant.py           — напечатать блок `tools:`;
    python tools/rights_trees/consultant.py --write   — записать его в роль;
    python tools/rights_trees/consultant.py --check   — код выхода 1, если роль разошлась с генератором."""
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ROLE = os.path.join(ROOT, 'modules', 'roles', '.roles', 'consultant.md')
FILES_READ = os.path.join(ROOT, 'modules', 'files', '.skills', 'files-read', 'SKILL.md')
FILES = os.path.join(ROOT, 'modules', 'files', '.skills', 'files', 'SKILL.md')

#: Документация установки — только чтение.
DOCS = ('{{global.kernel_local_launch_dir}}/docs_ru', '{{global.kernel_local_launch_dir}}/docs_eng')
READ_TOOLS = ('list_dir', 'get_file_info', 'read_file', 'read_binary_file', 'search_files')
WRITE_TOOLS = ('write_file',)
#: Читающие команды safe_shell (`modules/safe_shell/lib/safeshell/commands/`): пишущих (`sed -i`, `mv`, `cp`, `rm`,
#: `mkdir`) нет — консультант документацию не меняет, а своё пишет тулом `write_file`.
COMMANDS = ('grep', 'find', 'cat', 'head', 'tail', 'wc', 'ls', 'sort', 'uniq', 'cut', 'echo')
FACADES = ('Documents',)
SKILLS = ('documents-reading', 'documents-making')
#: Лестница — как у `reviewer` (вопрос вверх ближайшему живому агенту-родителю, итог): блоки берутся из его шапки.
REVIEWER = os.path.join(ROOT, 'modules', 'roles', '.roles', 'reviewer.md')
LADDER = ('get_alive_parent_id', 'send_message', 'finish_task')


def _skills():
    spec = importlib.util.spec_from_file_location('rights_trees_skills', os.path.join(HERE, 'skills.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S = _skills()
WORK = 'assert: path.inside\ndir: "{{global.working_dir}}"'
VIRTUAL = 'assert: path.on_virtual'


def docs_inside():
    return S.any_(*(f'assert: path.inside\ndir: "{folder}"' for folder in DOCS))


def read_inside():
    """Граница пути у тулов чтения: рабочая папка, носители, документация."""
    return S.any_(WORK, VIRTUAL, *(f'assert: path.inside\ndir: "{folder}"' for folder in DOCS))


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


def _grants(path):
    with open(path, encoding='utf-8') as stream:
        text = stream.read()
    block = re.search(r'```tool-grants\n(.*?)\n```', text, re.S).group(1)
    return S._blocks(_tools_only(block))


#: Граница пути в блоке навыка — ровно такая (её и заменяем): «рабочая папка или носитель».
_INSIDE = re.compile(r'(?P<indent> +)- assert: bool\.at_least_n\n(?P=indent)  n: 1\n(?P=indent)  inners:\n'
                     r'(?P=indent)    - assert: path\.inside\n(?P=indent)      dir: "\{\{global\.working_dir\}\}"\n'
                     r'(?P=indent)    - assert: path\.on_virtual\n')


def widened(chunk):
    """Блок тула навыка с границей «рабочая папка, носители, документация» вместо «рабочая папка, носители»."""
    def replace(match):
        indent = match.group('indent')
        body = S.ind(read_inside(), 0)
        lines = body.splitlines()
        return indent + '- ' + lines[0] + '\n' + ''.join(f'{indent}  {line}\n' for line in lines[1:])
    new, count = _INSIDE.subn(replace, chunk)
    if not count:
        raise ValueError('в блоке навыка не нашлась граница пути «рабочая папка или носитель»')
    return new


def paths_lines():
    """`paths` дверей: строка «путь режим»; документация — только `r`, рабочая папка и носители — `r`, `w`, `rw`."""
    def mode(modes):
        quoted = ', '.join(f'"{item}"' for item in modes)
        return f'assert: str.suffix_from_last_in\nmarker: " "\nvalues: [{quoted}]'

    def where(tree):
        return 'assert: str.split_nth_asserts\nseparators: [" "]\nn: 1\nfrom_end: false\ninner:\n' + S.ind(tree, 2)

    line = S.all_(S.length(3, S.PATH_CHARS + 3), S.no_ctrl(),
                  S.not_('assert: str.split_at_least_n\nseparators: [" "]\nn: 3\ninner:\n  assert: any.is_provided'),
                  S.any_(S.all_(mode(('r',)), where(docs_inside())),
                         S.all_(mode(('r', 'w', 'rw')), where(S.any_(WORK, VIRTUAL)))))
    return 'assert: str.split_each\nseparators: ["\\n"]\ninner:\n' + S.ind(line, 2)


def doors():
    python_tool, python = S.door_python(FACADES, ('r',))
    python['paths'] = paths_lines()
    shell_tool, shell = S.door_shell(COMMANDS, ('r',))
    shell['paths'] = paths_lines()
    return S._render(python_tool, python), S._render(*S.door_package_docs(FACADES)), S._render(shell_tool, shell)


def section():
    read = _grants(FILES_READ)
    write = _grants(FILES)
    parts = [widened(read[tool]) for tool in READ_TOOLS]
    parts += [write[tool] for tool in WRITE_TOOLS]
    parts += list(doors())
    parts.append(S._render('load_skill', {'skill_name': S.values(SKILLS)}))
    ladder = _role_rights(REVIEWER)
    parts += [ladder[tool] for tool in LADDER]
    return 'tools:\n' + '\n'.join(parts) + '\n'


def render(text):
    """Роль с новым блоком `tools:` — последним в шапке (шапка до него и проза после `---` — как были)."""
    head, rest = text.split('\ntools:\n', 1)
    _old, tail = ('', rest[len('---\n'):]) if rest.startswith('---\n') else rest.split('\n---\n', 1)
    return head + '\n' + section() + '---\n' + tail


def main(argv):
    if '--write' in argv or '--check' in argv:
        with open(ROLE, encoding='utf-8') as stream:
            text = stream.read()
        made = render(text)
        if '--check' in argv:
            return 0 if made == text else 1
        with open(ROLE, 'w', encoding='utf-8') as stream:
            stream.write(made)
        return 0
    sys.stdout.write(section())
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
