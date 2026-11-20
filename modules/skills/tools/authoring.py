# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы автора навыка (решение владельца 29.10): `check_skill`, `build_tool_grant`.

Агент пишет навык в обычную папку (рабочую), на полку `.skills` его кладёт человек: навык выдаёт права, и агент,
сам положивший навык на полку, выдал бы права сам себе. Поэтому оба тула ничего не выдают и никуда не кладут — только
отвечают текстом; текст права без метки `type=tool` правом не является. Оба — `only_direct_resolution`: ответ
раскрывает устройство чужих тулов.

`check_skill(path)` — папка навыка или его `SKILL.md`; относительный путь — от рабочей папки (глобальная `working_dir`
модуля файлов), сегменты `.` и `..` — отказ, а не нормализация (ограничение роли проверяет путь, как он написан).
Проверка — та же, что у полки и выдачи: разбор `SKILL.md` (`shelf/skillfile.py`), включения только из папки навыка
(дверь ядра с `IncludeOptions.root`), права — публичной функцией ролей `roles_check_rights` (обязательная процедура
060), невыдаваемое — `[grant].forbidden` и `only_direct_resolution`. Советы по размеру — числа `[authoring]`.

`build_tool_grant(tool_name, constraints)` — `constraints` строгим YAML «аргумент → дерево»; ответ — право в формате секции
`tools:` (текст для блока `tool-grants`) и изъяны той же функцией ролей."""
import os

from kernel.acts import names as act_names
from kernel.includes import IncludeError, IncludeOptions
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.tools import ToolArgument
from modules.skills import grants, state, texts
from modules.skills.shelf import catalog, skillfile

WORKING_DIR_VARIABLE = 'working_dir'
DOT_SEGMENTS = frozenset(('.', '..'))
TIMEOUT = 600
META = (('only_direct_resolution', True),)


class _Refused(ValueError):
    """Путь не принят: ответ агенту — текст причины."""


def _folder(ctx, path):
    """Путь агента → очищенная абсолютная папка навыка; иначе `_Refused`."""
    if not path or not path.strip():
        raise _Refused(texts.text('author_no_path'))
    path = path.strip()
    if DOT_SEGMENTS & set(path.replace('\\', '/').split('/')):
        raise _Refused(texts.text('author_dots', path=path))
    if not ctx.kernel_is_absolute_path_atomic(path):                     # `C:\\…` — тоже абсолютный (дверь ядра)
        found, base = ctx.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
        if not found or not isinstance(base, str) or not ctx.kernel_is_absolute_path_atomic(base):
            raise _Refused(texts.text('author_relative', path=path))
        path = base.rstrip('/') + '/' + path
    try:
        path = ctx.kernel_sanitize_path_atomic(path)
    except ValueError as error:                          # опасный путь — отказ ядра (`PathSanitizeError`)
        raise _Refused(texts.text('author_bad_path', path=path, reason=error)) from None
    if os.path.basename(path) == catalog.SKILL_FILE:
        path = os.path.dirname(path)
    return path.rstrip('/') or '/'


async def _read(ctx, path):
    act = ctx.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME))
    return (await act.run_async(path)).value


def _check_rights(ctx, rights, deny):
    """Изъяны прав функцией ролей; ролей нет — `None` (не проверено)."""
    if grants._functions(ctx, grants.ROLES).get(grants.CHECK_RIGHTS) != FUNCTION_NON_ATOMIC:
        return None
    return list(ctx.kernel_call_module_function_non_atomic(grants.ROLES, grants.CHECK_RIGHTS, list(rights), list(deny)))


def _ungrantable(ctx, names):
    """Тулы, права на которые навык не выдаёт: `[grant].forbidden` и `only_direct_resolution`."""
    banned = {item.casefold() for item in state.SETTINGS.grant.forbidden}
    out = []
    for name in names:
        found = ctx.kernel_find_tool_atomic(name, True)
        direct = found is not None and (grants.ONLY_DIRECT, True) in found[0].meta
        if name.casefold() in banned or direct:
            out.append(name)
    return out


def _answer(head, problems, advice, tail=()):
    lines = [head]
    if problems:
        lines.append(texts.text('author_problems'))
        lines.extend(f'- {problem}' for problem in problems)
    else:
        lines.append(texts.text('author_clean'))
    if advice:
        lines.append(texts.text('author_advice'))
        lines.extend(f'- {item}' for item in advice)
    lines.extend(tail)
    return '\n'.join(lines)


def _size_advice(parsed):
    limits = state.SETTINGS.authoring
    problems, advice = [], []
    length = len(parsed.description)
    if not limits.description_advice_min <= length <= limits.description_advice_max:
        advice.append(texts.text('author_description_size', length=length, low=limits.description_advice_min,
                                 high=limits.description_advice_max))
    lines = parsed.instruction.count('\n') + 1
    if lines > limits.body_max_lines:
        problems.append(texts.text('author_body_too_long', lines=lines, limit=limits.body_max_lines))
    elif lines > limits.body_advice_lines:
        advice.append(texts.text('author_body_long', lines=lines, limit=limits.body_advice_lines))
    return problems, advice


async def check_skill(path):
    ctx = state.CTX
    try:
        folder = _folder(ctx, path)
    except _Refused as refused:
        return str(refused)
    file_path = os.path.join(folder, catalog.SKILL_FILE)
    try:
        data = await _read(ctx, file_path)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return texts.text('author_no_file', folder=folder)
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return _answer(texts.text('author_head', folder=folder), [texts.text('author_not_utf8')], [])
    try:
        parsed = skillfile.parse(ctx, text, os.path.basename(folder), ())
    except skillfile.SkillFileError as error:
        return _answer(texts.text('author_head', folder=folder), [str(error)], [])
    problems, advice = _size_advice(parsed)
    if parsed.grants_error is not None:
        problems.append(texts.text('author_grants_block', reason=parsed.grants_error))
    ungrantable = _ungrantable(ctx, [right['tool'] for right in parsed.tools])
    if ungrantable:
        problems.append(texts.text('author_ungrantable', tools=', '.join(ungrantable)))
    if parsed.dynamic_grants:
        advice.append(texts.text('author_dynamic_rights'))
    else:
        checked = _check_rights(ctx, parsed.tools, parsed.deny)
        if checked is None:
            advice.append(texts.text('author_rights_unchecked'))
        else:
            problems.extend(checked)
    try:
        await ctx.kernel_expand_includes_async(parsed.instruction, folder, IncludeOptions(root=folder))
    except IncludeError as error:
        problems.append(texts.text('author_include', reason=error))
    return _answer(texts.text('author_head', folder=folder), problems, advice, (texts.text('author_shelve'),))


def _constraint(ctx, tree):
    if isinstance(tree, str):
        return tree if tree.endswith('\n') else tree + '\n'
    return ctx.kernel_dump_strict_yaml_non_atomic(tree)


async def build_tool_grant(tool_name, constraints=None):
    ctx = state.CTX
    found = ctx.kernel_find_tool_atomic(tool_name, True)
    if found is None:
        return texts.text('author_no_tool', tool=tool_name)
    info = found[0]
    trees = {}
    if constraints and constraints.strip():
        try:
            documents = ctx.kernel_parse_strict_yaml_non_atomic(constraints)
        except ValueError as error:
            return texts.text('author_constraints_yaml', reason=error)
        if len(documents) != 1 or not isinstance(documents[0], dict):
            return texts.text('author_constraints_yaml', reason=texts.text('author_constraints_shape'))
        trees = documents[0]
    problems = []
    arguments = {}
    for name, tree in trees.items():
        if not isinstance(tree, (str, dict)):
            problems.append(texts.text('author_constraint_shape', argument=name))
            continue
        arguments[str(name)] = {'constraint': _constraint(ctx, tree)}
    right = {'tool': info.name}
    if arguments:
        right['arguments'] = arguments
    checked = _check_rights(ctx, [right], ())
    advice = []
    if checked is None:
        advice.append(texts.text('author_rights_unchecked'))
    else:
        problems.extend(checked)
    if _ungrantable(ctx, [info.name]):
        problems.append(texts.text('author_ungrantable', tools=info.name))
    signature = ', '.join(f'{argument.name}{"" if not argument.optional else "?"}' for argument in info.arguments)
    block = ctx.kernel_dump_strict_yaml_non_atomic({'tools': [right]})
    head = texts.text('author_grant_head', tool=info.name, arguments=signature or '-', block=block.rstrip('\n'))
    return _answer(head, problems, advice, (texts.text('author_grant_tail'),))


def _argument(name, en, ru, optional=False):
    return ToolArgument(name, 'text', {'en': en, 'ru': ru}, optional=optional)


CHECK_SKILL = dict(
    name='check_skill',
    description={'en': 'Check a skill you wrote in an ordinary folder: the file format, the name, the tool-grants '
                       'block (every tool exists, every argument has a working constraint, nothing a skill may not '
                       'grant), includes and size. It grants nothing and does not put the skill on a shelf: a person '
                       'copies the folder into the .skills folder of a module. Direct right only.',
                 'ru': 'Проверить навык, написанный в обычной папке: формат файла, имя, блок tool-grants (каждый тул '
                       'есть, у каждого аргумента рабочее ограничение, нет невыдаваемого), включения и размер. Ничего '
                       'не выдаёт и на полку не кладёт: папку в .skills модуля переносит человек. Только по прямому '
                       'праву.'},
    arguments=(_argument('path', 'the skill folder or its SKILL.md; relative — from the working folder',
                         'папка навыка или его SKILL.md; относительный — от рабочей папки'),),
    external=True, required=False, meta=META, default_timeout=TIMEOUT)

BUILD_TOOL_GRANT = dict(
    name='build_tool_grant',
    description={'en': 'Build the text of a right to a tool for the tool-grants block of a skill: give the tool and '
                       'the constraints of its arguments as YAML «argument: assertion tree». The answer is text only, '
                       'it grants nothing; it lists what is wrong with the right. Direct right only.',
                 'ru': 'Собрать текст права на тул для блока tool-grants навыка: тул и ограничения его аргументов '
                       'YAML «аргумент: дерево утверждений». Ответ — только текст, ничего не выдаёт; говорит, что с '
                       'правом не так. Только по прямому праву.'},
    arguments=(_argument('tool_name', 'the tool name', 'имя тула'),
               _argument('constraints', 'YAML: argument name → assertion tree (assert: … plus parameters)',
                         'YAML: имя аргумента → дерево утверждений (assert: … и параметры)', optional=True)),
    external=False, required=False, meta=META, default_timeout=TIMEOUT)

TOOLS = ((CHECK_SKILL, check_skill), (BUILD_TOOL_GRANT, build_tool_grant))
