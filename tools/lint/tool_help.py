# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвенция ролей. Проверка маршрута к справке на том же каталоге, что и у необязательных аргументов."""
import re

from kernel.lib.strict_yaml import StrictYamlError, loads
from kernel.rules import RulesEngineError
from tools.lint.core import LEVEL_HINT, MODULE_AREAS, Rule, Violation
from tools.lint.rules_python_packages import Unchecked, _allows, _tree
from tools.lint.rules_roles_skills import RULE_CONVENTION, read_convention

PENDING = Rule('tool_help_pending', RULE_CONVENTION.source, MODULE_AREAS,
               'доступ к справке требует стендовой проверки', lambda unit: [], level=LEVEL_HINT)

# Проверяем полные буквальные примеры. Упоминание имени в прозе не предписывает вызывать тул.
_EXAMPLE = re.compile(r'^(?P<fence>`{3,}|~{3,})yaml[ \t]*\n(.*?)^(?P=fence)[ \t]*$', re.M | re.S)


def _examples(text):
    for match in _EXAMPLE.finditer(text):
        try:
            docs = loads(match[2])
        except StrictYamlError:
            continue
        for data in docs:
            if isinstance(data, dict) and data.get('tool') in ('describe_tool', 'load_skill'):
                yield text.count('\n', 0, match.start()) + 2, data


def _accepts(kernel, right, args):
    pending = None
    for key, value in args.items():
        spec = (right.get('arguments') or {}).get(key)
        if not isinstance(spec, dict) or spec.get('grant') == 'none' or not spec.get('constraint'):
            return False
        try:
            if not _allows(kernel, spec, value, args):
                return False
        except Unchecked as error:
            pending = error
    if pending is not None:
        raise pending
    return True


def _grants(doc):
    denied = set(doc.get('deny') or ())
    return {entry['tool']: entry for entry in doc.get('tools', ()) if isinstance(entry, dict)
            and isinstance(entry.get('tool'), str) and entry['tool'] not in denied and '*' not in denied}


def _paths(node):
    for child in node.children.values():
        yield child.address
        yield from _paths(child)


def _required(kernel, catalog, rights, help_right, example, skills):
    if example['tool'] == 'load_skill':
        name = example.get('skill_name')
        if not isinstance(name, str) or '{{' in name:
            raise Unchecked('имя методики зависит от подстановки')
        if name not in skills:
            raise Unchecked(f'методики {name} нет среди статических деклараций')
        if not _accepts(kernel, rights.get('load_skill', {}), {'skill_name': name}):
            return f'недоступна обязательная методика {name}'
        return None
    name = example.get('name')
    section = example.get('section')
    if (not isinstance(name, str) or '{{' in name
            or section is not None and (not isinstance(section, str) or '{{' in section)):
        raise Unchecked('пример обращения зависит от подстановки')
    target = catalog.get(name.casefold())
    if not target or target.name not in rights or not target.visible or not target.enabled:
        return f'нет целевого тула {name}, раздел {section!r}'
    args = {'name': name}
    if section is not None:
        chain, exact = target.help.trace(section)
        if not exact:
            return f'{name}: нет раздела {section!r}'
        args['section'] = section
    if not _accepts(kernel, help_right, args):
        return f'закрыта справка {name}, раздел {section!r}'
    canonical = dict(args, name=target.name)
    if section is not None:
        canonical['section'] = chain[-1].address
    if canonical != args and not _accepts(kernel, help_right, canonical):
        return f'закрыта справка по полному имени {canonical!r}'
    return None


def _requests(catalog, rights, tool, seen, row, prose):
    """Корень и каждая глава проверяются отдельно. Неизвестный ответ не скрывает следующую ошибку."""
    for name in rights:
        target = catalog.get(name)
        if name in seen or not target or not target.visible or not target.enabled:
            continue
        seen.add(name)
        yield row, dict(tool=tool, name=name)
        for section in _paths(target.help.root):
            yield row, dict(tool=tool, name=name, section=section)
    yield from _examples(prose)


def audit(kernel, catalog, sources):
    """Проверить роли и первую выдачу навыка. Сложные применения проверяет стенд распознавателя."""
    issues = []
    tools = read_convention()['help_tools']
    skills = {path.split('/')[-2]: (path, line, text, doc) for path, line, text, doc in sources
              if '/.skills/' in path}
    for path, line, text, doc in sources:
        if '/.roles/' not in path:
            continue
        role = doc.get('name')
        original = _grants(doc)

        def report(reason, where=path, number=line, step='назначение', *, pending=False):
            rule = PENDING if pending else RULE_CONVENTION
            issues.append(Violation(where, number, 0, rule, f'роль {role}, {step}: {reason}'))

        for tool in tools:
            right = original.get(tool)
            if not right:
                report(f'нет действующего права {tool}')
                continue
            if tool not in catalog:
                report(f'{tool} отсутствует в каталоге')
                continue
            arguments = right.get('arguments')
            if not isinstance(arguments, dict):
                report(f'нет ограничений {tool}.name и section')
                continue
            for key in ('name', 'section'):
                field = arguments.get(key)
                if not isinstance(field, dict) or not field.get('constraint') or field.get('grant') == 'none':
                    report(f'нет рабочего ограничения {tool}.{key}')
                    continue
                try:
                    # Даже у роли с одними плоскими описаниями заведомый отказ не заменяет право на главу.
                    if _tree(kernel, field).root.assertion.name == 'const.false':
                        report(f'безусловный отказ {tool}.{key}')
                except Unchecked as error:
                    report(f'{tool}.{key}: {error}', pending=True)
                except (RulesEngineError, StrictYamlError) as error:
                    report(f'ошибка ограничения {tool}.{key}: {error}')
            routes = [(path, line, text, original, 'назначение')]
            unknown = {}
            for skill, (source, row, prose, grant) in skills.items():
                try:
                    if not _accepts(kernel, original.get('load_skill', {}), {'skill_name': skill}):
                        continue
                except (Unchecked, RulesEngineError, StrictYamlError) as error:
                    unknown.setdefault(str(error), []).append(skill)
                    continue
                denied = set(doc.get('deny') or ()) | set(grant.get('deny') or ())
                if tool in denied or '*' in denied:
                    report(f'закрывается {tool}', source, row, skill)
                    continue
                extra = _grants(grant)
                if tool in extra:
                    report(f'навык повторно выдаёт {tool}, сверить итоговые права', source, row, skill, pending=True)
                effective = {n: r for n, r in {**original, **extra}.items() if n not in denied}
                routes.append((source, row, prose, effective, 'загрузка ' + skill))
            for reason, names in unknown.items():
                report(f'загрузка навыков ({len(names)}): {reason}', pending=True)
            seen = set()
            for source, row, prose, rights, step in routes:
                for number, call in _requests(catalog, rights, tool, seen, row, prose):
                    try:
                        reason = _required(kernel, catalog, rights, right, call, skills)
                        if reason:
                            report(reason, source, number, step)
                    except Unchecked as error:
                        report(f'не проверено {call!r}: {error}', source, number, step, pending=True)
                    except (RulesEngineError, StrictYamlError, ValueError, TypeError) as error:
                        report(f'ошибка проверки {tool}: {error}', source, number, step)
    return issues
