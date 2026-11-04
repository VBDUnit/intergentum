# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пачки прав — общий набор прав для многих ролей и навыков (ТЗ `TZ_rights_packs` §1–§4; решения владельца 04.11).

Пачка — файл `.yaml` в `.roles/parts/` папки модуля: фрагмент блочного списка секции `tools:` (права) или `deny:`
(запреты) с отступом два пробела. Подключается строкой `@путь` с первой колонки внутри секции (путь — относительно
файла с директивой); в пачке можно подключить другую по тем же правилам. Разворачивает включения ядро
(`kernel_collect_includes_async` → `kernel_expand_includes_non_atomic`) — своей грамматики включений здесь нет; здесь —
правила пачек поверх него:

- форма: в шапке и в пачке директива — только отдельной строкой с первой колонки; иная директива ядра (`@путь` внутри
  текста, «#Read before») — ошибка. Проверка — ядром: остаток без строк-директив разворачивается из пустого кеша, и
  ядро, найдя в нём директиву, отказывает «нет в кеше»;
- место: директива — только в секции `tools:` или `deny:` (вложенная пачка — в секции своей пачки);
- источник: пачка — из папки модуля, где лежит файл роли или навыка, либо из папки критического модуля (его файлы под
  хешем табеля и всегда на месте); у роли из рабочей папки своего модуля нет — только критические;
- каждая пачка разбирается сама (`<секция>:` + текст пачки — строгий YAML ядра; права — `rolefile.check_right`):
  ошибка называет файл пачки и её строку, а не строку развёрнутой шапки.

Шапка шаблонный рендер не проходит: `{{global.working_dir}}` в ограничениях подставит движок правил при каждом
вызове. Ошибка пачки — `PackError` (вид `RoleFileError`: каталог пропускает такую роль с WARNING, сборка отказывает)."""
import os

from kernel.includes import IncludeCache, IncludeError, IncludeNotCachedError
from modules.roles import rolefile

SECTIONS = ('tools', 'deny')
DIRECTIVE = '@'


class PackError(rolefile.RoleFileError):
    """Пачка прав или директива её подключения не по правилам; причина — словами, с путём пачки."""


def is_directive(line):
    """Строка — директива пачки: `@путь` с первой колонки, без пробелов внутри."""
    stripped = line.rstrip(' \t\r\n')
    return stripped.startswith(DIRECTIVE) and len(stripped) > 1 and not any(char.isspace() for char in stripped)


def _directive_path(line):
    return line.rstrip(' \t\r\n')[len(DIRECTIVE):]


def has_directives(text):
    return any(is_directive(line) for line in text.split('\n'))


def _blank_directives(text):
    """Текст, где строки-директивы заменены пустыми (номера строк сохраняются)."""
    return '\n'.join('' if is_directive(line) else line for line in text.split('\n'))


def _check_form(ctx, text, folder, where):
    """Иных директив ядра, кроме строк-директив, в тексте нет: остаток разворачивается из пустого кеша."""
    try:
        ctx.kernel_expand_includes_non_atomic(_blank_directives(text), folder, None, IncludeCache())
    except IncludeNotCachedError:
        raise PackError(f'{where}: an include goes only on a separate line «@path» from the first column; a «@» in '
                        f'the text goes in backticks') from None


def _sections(text):
    """Строки-директивы шапки с секцией, под которой они стоят: `(путь, секция)`."""
    section = None
    for line in text.split('\n'):
        if is_directive(line):
            yield _directive_path(line), section
        elif line and not line[0].isspace() and not line.startswith('#') and ':' in line:
            section = line.split(':', 1)[0].strip()


def _roots(ctx, path):
    """Папки, откуда можно брать пачки для файла `path`: модуль, где он лежит, и все критические модули."""
    roots = []
    for module in ctx.kernel_get_module_names_atomic():
        info = ctx.kernel_get_module_info_atomic(module)
        root = os.path.normpath(info.path)
        if info.critical or _inside(path, root):
            roots.append(root)
    return roots


def _inside(path, root):
    return os.path.normpath(path).startswith(root + os.sep)


def _check_pack(ctx, pack, text, section):
    """Пачка сама по себе: `<секция>:` + текст — строгий YAML; права — по форме файла роли."""
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(f'{section}:\n' + _blank_directives(text))
    except ValueError as error:
        line = getattr(error, 'line', None)
        reason = getattr(error, 'reason', None) or str(error)
        at = f'line {line - 1}: ' if isinstance(line, int) else ''
        raise PackError(f'the rights pack {pack} is not strict YAML: {at}{reason}') from None
    value = documents[0].get(section) if len(documents) == 1 and isinstance(documents[0], dict) else None
    if value is None:
        return
    if not isinstance(value, list):
        raise PackError(f'the rights pack {pack} is a block list of the section «{section}:» with an indent of two '
                        f'spaces')
    try:
        if section == 'tools':
            for index, right in enumerate(value):
                rolefile.check_right(right, index)
        elif not all(isinstance(item, str) and item for item in value):
            raise rolefile.RoleFileError('«deny» — блочный список строк')
    except rolefile.RoleFileError as error:
        raise PackError(f'the rights pack {pack}: {error}') from None


async def expand_async(ctx, text, path):
    """Текст с секциями `tools:` / `deny:` и директивами пачек (шапка роли, блок `tool-grants` навыка) → он же с
    развёрнутыми пачками; нет директив — как есть, без чтения диска. `path` — абсолютный путь файла, где стоят
    директивы: база путей и правило источника."""
    if not has_directives(text):
        return text
    folder = os.path.dirname(path)
    _check_form(ctx, text, folder, path)
    found = list(_sections(text))
    for directive, section in found:
        if section not in SECTIONS:
            raise PackError(f'{path}: the include «@{directive}» stands under «{section}»: packs go only into the '
                            f'sections tools: and deny:')
    try:
        cache = await ctx.kernel_collect_includes_async(text=_only_directives(text), base_path=folder)
    except IncludeError as error:
        raise PackError(f'{path}: a rights pack is not readable: {error}') from None
    roots = _roots(ctx, path)
    pending = [(folder, directive, section) for directive, section in found]
    seen = set()
    while pending:
        base, directive, section = pending.pop()
        if directive.startswith('~'):
            raise PackError(f'{path}: the pack path «{directive}» is relative to the file with the include or '
                            f'absolute; «~» is not allowed')
        pack = ctx.kernel_sanitize_path_atomic(os.path.join(base, directive))
        if (pack, section) in seen:
            continue
        seen.add((pack, section))
        if not any(_inside(pack, root) for root in roots):
            raise PackError(f'the rights pack {pack} (included by {path}) is outside the folder of the file\'s own '
                            f'module and of every critical module: a pack comes only from its own module or from a '
                            f'critical one (always present, checked by the module table)')
        entry = cache.get(pack)
        if entry is None or not entry.exists:
            raise PackError(f'{path}: there is no rights pack {pack}')
        _check_form(ctx, entry.text, os.path.dirname(pack), pack)
        _check_pack(ctx, pack, entry.text, section)
        pending.extend((os.path.dirname(pack), nested, section)
                       for nested in (_directive_path(line) for line in entry.text.split('\n') if is_directive(line)))
    return ctx.kernel_expand_includes_non_atomic(text, folder, None, cache)


def _only_directives(text):
    """Строки-директивы текста — для сборки кеша ровно файлов пачек (прочий текст включений не несёт: проверено)."""
    return '\n'.join(line for line in text.split('\n') if is_directive(line))


async def expand_role_async(ctx, text, path):
    """Текст файла роли → он же с развёрнутыми пачками в шапке; проза не трогается (её включения — по своим
    правилам, при сборке)."""
    head, prose = rolefile.split(text)
    if not has_directives(head):
        return text
    expanded = await expand_async(ctx, head, path)
    if not expanded.endswith('\n'):
        expanded += '\n'
    return f'{rolefile.FENCE}\n{expanded}{rolefile.FENCE}\n{prose}'
