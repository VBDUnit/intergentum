# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пакеты run_python покрыты справкой describe_package (решение владельца 17.11).

Оснастка разработки, не модуль системы. YAML и проверки — штатные, из ядра; фасады исполняются только
воркером TyphonHeavy. Структурный вывод конечной ВЕРХНЕЙ границы пакетов — доказательство покрытия, а не
второй интерпретатор утверждений: неизвестные сужающие ветки AND допустимы, неизвестная ветка OR — отказ.
Не проверяем произвольное включение программ и не выдаём отсутствие доказательства за успех.
"""
import os
import re
import tempfile

from kernel.kernel import Kernel
from kernel.lib.strict_yaml import StrictYamlError, loads
from kernel.rules import AssertionCheckError, CheckContext, RulesEngineError
from kernel.settings import KernelSettings
from tools.lint.core import MODULE_AREAS, Rule, Violation
from tools.lint.rules_roles_skills import _rights_parts, dynamic_grants_line, rights_files

SOURCE = ('решение владельца 17.11.2026: docs_ru/dev/TZ/TZ_python_package_docs_17_11.md; '
          'architecture_module_typhon_heavy §7, II.4.6: разрешённым пакетам доступна полная справка')


RUNNERS = ('run_python', 'run_python_file')


class Unchecked(ValueError):
    """Покрытие не доказано: неизвестная форма, контекст, ошибка дерева или каталога."""


def package_bound(node):
    """Верхняя граница имён пакетов (casefold) либо None, если конечная граница не доказана.

Элементы перечисления могут быть целыми `packages`-строками или частями `str.split_each`: разложение по запятым и точкам с запятой
и strip соответствуют телу run_python. Избыточные имена допустимы: они делают проверку строже, не слабее.
"""
    if not isinstance(node, dict):
        return None
    kind = node.get('assert', '').casefold()
    if kind == 'const.false':
        return set()
    if kind == 'str.value_in':
        if node.get('yo_equals_ye'):
            return None  # нормализация ё/е может разрешить другое имя пакета
        values = node.get('values')
        if isinstance(values, list) and all(isinstance(value, str) for value in values):
            return {part.strip().casefold() for value in values for part in re.split(r'[,;]', value) if part.strip()}
    if kind == 'str.length_in_range' and node.get('max') == 0:
        return set()
    if kind == 'str.norm.trimmed' and 'chars' not in node:
        # Стандартные пробелы по краям отбрасываются и при чтении packages.
        return package_bound(node.get('inner'))
    if kind == 'str.split_each' and node.get('separators') in ([';'], [','], [',', ';'], [';', ',']):
        return package_bound(node.get('inner'))
    if kind in ('bool.all', 'bool.at_least_n'):
        inners = node.get('inners')
        if not isinstance(inners, list):
            return None
        bounds = [package_bound(inner) for inner in inners]
        if kind == 'bool.all' or (node.get('n') == len(inners) and inners):
            finite = [bound for bound in bounds if bound is not None]
            return set.intersection(*finite) if finite else None
        if isinstance(node.get('n'), int) and node['n'] > 0 and all(bound is not None for bound in bounds):
            return set().union(*bounds)
    return None


def read_sources(root):
    """Все настоящие секции прав ролей/навыков, включая вложенные папки навыков; проза не считается."""
    found, errors = [], []
    for path in rights_files(root):
        if not path.endswith('.md'):
            continue
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        for part in _rights_parts(path, text):
            if os.path.basename(path) == 'SKILL.md' and dynamic_grants_line(part) is not None:
                continue
            source = '\n'.join(line for _number, line in part)
            # Разбираем даже без буквального имени в тексте: YAML-кавычки допускают escape-последовательности.
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            line = next((number for number, text_line in part if 'run_python' in text_line.casefold()), part[0][0])
            try:
                documents = loads(source)
                if len(documents) != 1 or not isinstance(documents[0], dict):
                    raise Unchecked('секция прав — одно YAML-отображение')
                document = documents[0]
                tools = document.get('tools') or []
                if not isinstance(tools, list) or any(not isinstance(right, dict) for right in tools):
                    raise Unchecked('tools — список прав')
                if any(str(right.get('tool', '')).casefold() in RUNNERS for right in tools):
                    found.append((rel, line, document))
            except (StrictYamlError, Unchecked) as error:
                errors.append(Violation(rel, line, 0, RULE, f'покрытие не проверено: {error}'))
    return found, errors


def facade_catalog(root):
    """Каталог всех модулей проверяемого репозитория, штатно в отдельном процессе, без импорта фасадов здесь."""
    from modules.typhon_heavy.lib import typhon_heavy as lib
    paths = []
    modules = os.path.join(root, 'modules')
    for module in sorted(os.listdir(modules)):
        folder = os.path.join(modules, module, '.facades')
        if os.path.isdir(folder):
            lib.allow_facade_directory(folder)
            paths.extend(os.path.abspath(os.path.join(folder, name)) for name in sorted(os.listdir(folder))
                         if name.endswith('.py') and not name.startswith('_'))
    records = lib.catalog(paths) if paths else {}
    catalog = {}
    for path in paths:
        record = records.get(path, {})
        if record.get('error') or not record.get('name'):
            raise Unchecked(f'каталог фасада {path}: {record.get("error", "нет записи")}')
        name = record['name'].casefold()
        if re.search(r'[,;]', name):
            raise Unchecked(f'имя фасада {name!r} содержит разделитель списка packages')
        if name in catalog:
            raise Unchecked(f'два фасада с именем {name}')
        catalog[name] = (record['name'], tuple((record.get('groups') or {}).keys()))
    return catalog


def _tree(kernel, spec):
    if not isinstance(spec, dict) or not spec.get('constraint'):
        raise Unchecked('нет ограничения аргумента')
    return kernel.rules.kernel_parse_assertion_tree_non_atomic(spec['constraint'], 'yaml', strict=True)


def _allows(kernel, spec, value, arguments):
    tree = _tree(kernel, spec)
    uses = spec.get('uses') or ()
    if any(name not in arguments for name in uses):
        raise Unchecked('ограничение зависит от неизвестного контекста uses')
    root = {'value': value, **{name: arguments[name] for name in uses}} if uses else value
    try:
        return tree.check(root, CheckContext(reason_depth=0, prospective=True)) is True
    except AssertionCheckError as error:
        raise Unchecked(f'для проверки недостаточно данных: {error}') from error


def coverage(kernel, document, catalog):
    """Изъяны одной секции прав; отсутствие пакетов не отменяет обязательного парного права."""
    return [reason for name in RUNNERS for reason in _runner_coverage(kernel, document, catalog, name)]


def _runner_coverage(kernel, document, catalog, name):
    tools = document['tools']
    run = [right for right in tools if str(right.get('tool', '')).casefold() == name]
    if not run:
        return []
    describe = [right for right in tools if str(right.get('tool', '')).casefold() == 'describe_package']
    denied = {str(name).casefold() for name in document.get('deny') or ()}
    if name in denied or '*' in denied:
        return []
    if not describe or 'describe_package' in denied or any(right.get('deny') is True for right in describe):
        return [f'{name} требует действующее право на describe_package']
    if any(right.get('deny') is True for right in run):
        return []
    bounds = []
    for right in run:
        spec = (right.get('arguments') or {}).get('packages')
        if spec is None or spec == {'grant': 'none'}:
            continue
        if spec.get('uses'):
            raise Unchecked(f'{name}.packages зависит от uses')
        _tree(kernel, spec)  # строгая загрузка до структурного доказательства
        [node] = loads(spec['constraint'])
        bound = package_bound(node)
        if bound is None:
            raise Unchecked(f'не доказана конечная верхняя граница {name}.packages')
        bounds.append(bound)
    packages = set.intersection(*bounds) if bounds else set()
    errors = []
    for package in sorted(packages):
        if package not in catalog:
            errors.append(f'{name}.packages: пакета {package} нет в каталоге фасадов')
            continue
        canonical, sections = catalog[package]
        for section in (None, *sections):
            arguments = {'package': canonical}
            if section is not None:
                arguments['section'] = section
            for arg, value in arguments.items():
                fields = [(right.get('arguments') or {}).get(arg) for right in describe]
                rules = [spec for spec in fields if spec is not None and spec != {'grant': 'none'}]
                if not rules:
                    raise Unchecked(f'нет ограничения describe_package.{arg}')
                if not all(_allows(kernel, spec, value, arguments) for spec in rules):
                    subject = f'пакет {canonical}' if arg == 'package' else f'{canonical}/{section}'
                    errors.append(f'describe_package.{arg} не покрывает {subject}')
                    break
    return list(dict.fromkeys(errors))


def check(root, units, *, catalog=None, kernel=None):
    sources, out = read_sources(root)
    if not sources:
        return out
    if catalog is None:
        try:
            catalog = facade_catalog(root)
        except (Unchecked, RuntimeError, OSError, ValueError) as error:
            return out + [Violation(rel, line, 0, RULE, f'покрытие не проверено: {error}')
                          for rel, line, _document in sources]
    if kernel is None:
        with tempfile.TemporaryDirectory(prefix='lint-python-packages-') as folder:
            instance = Kernel(settings=KernelSettings(block_swap_dir=folder))
            try:
                return out + _check_sources(instance, sources, catalog)
            finally:
                instance.shutdown()
    return out + _check_sources(kernel, sources, catalog)


def _check_sources(kernel, sources, catalog):
    out = []
    for rel, line, document in sources:
        try:
            errors = coverage(kernel, document, catalog)
        except (Unchecked, RulesEngineError, StrictYamlError, TypeError, ValueError) as error:
            errors = [f'покрытие не проверено: {error}']
        out.extend(Violation(rel, line, 0, RULE, error) for error in errors)
    return out


RULE = Rule('python_package_documentation', SOURCE, MODULE_AREAS,
            'run_python или run_python_file без describe_package, покрывающего разрешённые пакеты и все разделы их справки',
            lambda unit: [])
RULES = []
REPO_RULES = [(RULE, check)]
