# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аудит прав ролей и навыков: python -m tools.lint.optional_tool_rights."""

import asyncio
import json
import tempfile
import tomllib
from pathlib import Path

from kernel.kernel import Kernel
from kernel.launch_config import LaunchConfiguration
from kernel.lib.strict_yaml import StrictYamlError, loads
from kernel.settings import KernelSettings
from tools.lint import tool_help
from tools.lint.core import LEVEL_HINT, MODULE_AREAS, Rule, Violation
from tools.lint.rules_roles_skills import (
    _GRANT, _grants_blocks, _header_lines, dynamic_grants_line, has_constraint_tree, rights_files, role_files,
)

ROOT = Path(__file__).resolve().parents[2]
DYNAMIC = 'права генерируются поставщиком при загрузке навыка'
SOURCE = ('решение владельца 10.12.2026; concept_module_recognizer § «Права: кто вообще может вызывать тулы»')
RULE = Rule('optional_tool_argument_constraint', SOURCE, MODULE_AREAS,
            'право явно ограничивает каждый необязательный аргумент', lambda unit: [])


def check(root, tools, *, kernel=None):
    """Сверить каждое объявленное право с каталогом. Вернуть нарушения и области без покрытия."""
    tools = tuple(tools)
    catalog = {tool.name.casefold(): tool for tool in tools}
    for tool in tools:
        for alias in tool.aliases:
            catalog.setdefault(alias.casefold(), tool)
    roles = [Path(path) for path in role_files(root)]
    skills = [Path(path) for path in rights_files(root) if Path(path).name == 'SKILL.md'
              and Path(path).parent.parent.name == '.skills']
    violations, unchecked, sources = [], [], []
    for path in sorted([*roles, *skills]):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding='utf-8')
        parts = [_header_lines(text)] if path.parent.name == '.roles' else _grants_blocks(text)
        if not parts and path in skills:
            sources.append((rel, 1, text, {}))
        for part in parts:
            if not part:
                unchecked.append((rel, 1, 'пустая или отсутствующая секция прав'))
                continue
            start = part[0][0]
            if dynamic_grants_line(part) is not None:
                unchecked.append((rel, start, DYNAMIC))
                continue
            try:
                [document] = loads('\n'.join(line for _, line in part))
                if not isinstance(document, dict):
                    raise ValueError('секция прав должна быть YAML-отображением')
                rights = document.get('tools', [])
                if not isinstance(rights, list):
                    raise ValueError('tools должен быть списком прав')
            except (StrictYamlError, ValueError):
                unchecked.append((rel, start, 'не удалось разобрать секцию прав'))
                continue
            sources.append((rel, start, text, document))
            positions = [(len(line) - len(line.lstrip()), number, match.group(1))
                         for number, line in part if (match := _GRANT.match(line))]
            indent = min((depth for depth, _, _ in positions), default=0)
            rows = [(number, name) for depth, number, name in positions if depth == indent]
            for index, right in enumerate(rights):
                name = right.get('tool') if isinstance(right, dict) else None
                if not isinstance(name, str) or not name:
                    unchecked.append((rel, start, f'в праве №{index + 1} отсутствует имя тула'))
                    continue
                line = rows[index][0] if index < len(rows) and rows[index][1] == name else start
                tool = catalog.get(name.casefold())
                if tool is None:
                    unchecked.append((rel, line, f'{name}: тул отсутствует в каталоге'))
                    continue
                arguments = right.get('arguments', {})
                if not isinstance(arguments, dict):
                    unchecked.append((rel, line, f'{name}: arguments должен быть отображением'))
                    continue
                meta = dict(getattr(tool, 'meta', ()))
                marked = {key for key, spec in arguments.items() if isinstance(spec, dict) and 'grant' in spec}
                optional = {arg.name for arg in tool.arguments if arg.optional}
                absent = set(meta.get('roles.conditional_optional_arguments', ())) - {arg.name for arg in tool.arguments}
                for key in sorted(marked):
                    if (arguments[key] != {'grant': 'none'} or key not in optional | absent
                            or key in meta.get('roles.required_grant_constraints', ())):
                        violations.append(Violation(rel, line, 0, RULE, f'{name}.{key}: недопустимая отметка grant'))
                for arg in tool.arguments:
                    if arg.optional and arg.name not in marked and not has_constraint_tree(arguments.get(arg.name)):
                        violations.append(Violation(rel, line, 0, RULE,
                                                    f'{name}: нет дерева в arguments.{arg.name}.constraint'))
    if kernel is not None:
        violations.extend(tool_help.audit(kernel, catalog, sources))
    return violations, unchecked, len(roles), len(skills)


async def _catalog(root, *, audit=False):
    """Снять штатные регистрации сразу после загрузки модулей с чистыми настройками."""
    with tempfile.TemporaryDirectory(prefix='lint-tool-rights-') as folder:
        base = Path(folder)
        swap, work = base / 'swap', base / 'work'
        swap.mkdir()
        work.mkdir()
        overrides = {
            'bootstrap': '[root]\nkind = "tool"\nname = "list_tools"\n',
            'files': f'[working_dir]\noverride = {json.dumps(work.as_posix(), ensure_ascii=False)}\nseed = false\n',
        }
        for module, content in overrides.items():
            path = base / 'modules' / module / 'settings.toml'
            path.parent.mkdir(parents=True)
            path.write_text(content, encoding='utf-8')
        launch = LaunchConfiguration(settings_dir=folder)
        module_table = tomllib.loads((root / 'modules_table.toml').read_text(encoding='utf-8'))
        kernel = Kernel(settings=KernelSettings(block_swap_dir=str(swap)), launch=launch)
        try:
            kernel.modules.kernel_load_modules_non_atomic(str(root / 'modules'), module_table)
            tools = kernel.tools.kernel_get_tools_atomic()
            return (tools, check(root, tools, kernel=kernel)) if audit else tools
        finally:
            kernel.kernel_attach_event_loop_non_atomic()
            await kernel.kernel_shutdown_async()


def check_repository(root, units):
    """Динамические секции уже отмечает dynamic_skill_rights. Прочие пробелы статической проверки — ошибки."""
    base = Path(root)
    _, (issues, unchecked, _, _) = asyncio.run(_catalog(base, audit=True))
    issues.extend(Violation(path, line, 0, RULE, reason) for path, line, reason in unchecked if reason != DYNAMIC)
    return issues


def main():
    tools, (violations, unchecked, roles, skills) = asyncio.run(_catalog(ROOT, audit=True))
    for violation in violations:
        print(violation.format())
    for path, line, reason in unchecked:
        print(f'{path}:{line}: не проверено: {reason}')
    hints = [v for v in violations if v.rule.level == LEVEL_HINT]
    violations = [v for v in violations if v.rule.level != LEVEL_HINT]
    print(f'Ролей: {roles}, навыков: {skills}, тулов: {len(tools)}, нарушений: {len(violations)}, '
          f'непроверенных деклараций: {len(unchecked) + len(hints)}')
    return 1 if violations else 2 if unchecked or hints else 0


if __name__ == '__main__':
    raise SystemExit(main())
