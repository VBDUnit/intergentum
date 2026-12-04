# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подготовить коммит с версией программы и проверить версию перед отправкой в main."""

import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MAIN = 'refs/heads/main'
ORIGIN_MAIN = 'refs/remotes/origin/main'
VERSION_FILE = 'kernel/__init__.py'
CITATION_FILE = 'CITATION.cff'
TABLES = ('kernel_table.toml', 'modules_table.toml')
GENERATED = (VERSION_FILE, CITATION_FILE, *TABLES)
PROGRAM_PATHS = ('kernel/', 'sync/', 'modules/', 'launch/', 'launch.sh', 'launch.bat', 'launch.command',
                 'modules_table.toml', 'pyproject.toml', 'tools/intergentum_build.py')
FIRST_VERSION = '0.1.0'
VERSION_FORMAT = re.compile(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}')
# Предел штатного запуска в отдельном процессе. Включает загрузку модулей и завершение после закрытия stdin.
STARTUP_TIMEOUT = 60


class VersionError(RuntimeError):
    """Версию или подготовленный коммит нельзя проверить."""


def git(*args, env=None, ok=(0,)):
    result = subprocess.run(('git', *args), cwd=ROOT, env=env, capture_output=True)
    if result.returncode not in ok:
        detail = result.stderr.decode(errors='replace').strip() or f'код выхода {result.returncode}'
        raise VersionError(f'git {args[0]}: {detail}')
    return result


def git_id(*args):
    return git(*args).stdout.decode('ascii').strip()


def version_literal(source):
    """Найти единственное присваивание версии, читая файл как данные."""
    literal = None
    for node in ast.parse(source, filename=VERSION_FILE).body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = (node.target,)
        else:
            continue
        if not any(isinstance(target, ast.Name) and target.id == '__version__' for target in targets):
            continue
        value = node.value
        if (literal is not None or len(targets) != 1 or not isinstance(value, ast.Constant)
                or not isinstance(value.value, str) or not VERSION_FORMAT.fullmatch(value.value)):
            raise VersionError(f'{VERSION_FILE}: ожидается одно присваивание __version__ строкой вида «0.1.0»')
        literal = value
    return literal


def version_at(revision):
    literal = version_literal(git('show', f'{revision}:{VERSION_FILE}').stdout)
    return None if literal is None else literal.value


def expected_version(base, candidate):
    """Правило одно для подготовки коммита и для pre-push."""
    if base is None:
        return FIRST_VERSION
    old = version_at(base)
    changed = git('diff', '--quiet', '--no-renames', base, candidate, '--', *PROGRAM_PATHS, ok=(0, 1)).returncode
    if not changed:
        return old
    if old is None:
        return FIRST_VERSION
    prefix, patch = old.rsplit('.', 1)
    return f'{prefix}.{int(patch) + 1}'


def set_version(path, version):
    source = path.read_bytes()
    literal = version_literal(source)
    if literal is None:
        path.write_bytes(source.rstrip() + f"\n\n__version__ = '{version}'\n".encode('ascii'))
    elif literal.value != version:
        lines = source.splitlines(keepends=True)
        first = literal.lineno - 1
        last = literal.end_lineno - 1
        lines[first:last + 1] = [lines[first][:literal.col_offset] + repr(version).encode('ascii')
                                 + lines[last][literal.end_col_offset:]]
        path.write_bytes(b''.join(lines))


def set_citation_version(path, version):
    """Обновить верхнеуровневое поле version, сохранив остальной текст CFF."""
    source = path.read_bytes()
    fields = list(re.finditer(rb'^version[ \t]*:[^\r\n]*', source, re.MULTILINE))
    if len(fields) != 1:
        raise VersionError(f'{CITATION_FILE}: ожидается одно верхнеуровневое поле version')
    field = fields[0]
    value = re.fullmatch(rb"""(version[ \t]*:[ \t]+)(['"]?)[\w.+-]+\2([ \t]*(?:\#[^\r\n]*)?)""",
                         field[0])
    if value is None:
        raise VersionError(f'{CITATION_FILE}: ожидается однострочное значение поля version')
    prefix, quote, suffix = value.groups()
    updated = prefix + quote + version.encode('ascii') + quote + suffix
    if updated != field[0]:
        path.write_bytes(source[:field.start()] + updated + source[field.end():])


def check_push(lines):
    for line in lines:
        _, candidate, destination, base = line.split()
        if destination != MAIN or set(candidate) == {'0'}:
            continue
        if set(base) == {'0'}:
            base = None
        elif git('cat-file', '-e', f'{base}^{{commit}}', ok=(0, 1, 128)).returncode:
            raise VersionError('Локально нет текущего коммита удалённой main. Выполните git fetch и повторите push.')
        check_version(base, candidate)


def check_version(base, candidate):
    expected = expected_version(base, candidate)
    actual = version_at(candidate)
    if actual != expected:
        raise VersionError(f'main: версия {actual or "отсутствует"}, ожидается {expected or "отсутствие версии"}. '
                           'Для исправления последнего локального коммита используйте '
                           'git fetch origin main, затем git commit --amend --no-edit с подключёнными хуками.')


def check_generated_paths():
    if git('diff', '--quiet', '--', *GENERATED, ok=(0, 1)).returncode:
        raise VersionError('В файле версии, CITATION.cff или таблицах есть неподготовленные изменения. '
                           'Добавьте нужные изменения в индекс перед запуском.')


def checkout_tree(tree, folder, index):
    env = os.environ.copy()
    env['GIT_INDEX_FILE'] = str(index)
    git('read-tree', tree, env=env)
    git('checkout-index', '--all', f'--prefix={folder.as_posix()}/', env=env)


def check_startup(candidate, settings):
    overrides = {
        'bootstrap': '[root]\nkind = "tool"\nname = "list_tools"\n',
        'files': f'[working_dir]\noverride = {json.dumps(str(settings), ensure_ascii=False)}\nseed = false\n',
    }
    for module, content in overrides.items():
        path = settings / 'modules' / module / 'settings.toml'
        path.parent.mkdir(parents=True)
        path.write_text(content, encoding='utf-8')
    argv = (sys.executable, '-B', '-m', 'launch.main', f'--settings_dir={settings}',
            '--kernel_table=kernel_table.toml', '--modules_table=modules_table.toml')
    subprocess.run(argv, cwd=candidate, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   timeout=STARTUP_TIMEOUT, check=True)


def prepare_index():
    check_generated_paths()
    tree = git_id('write-tree')
    head = git_id('rev-parse', 'HEAD')
    base = git_id('rev-parse', ORIGIN_MAIN)
    if git('merge-base', '--is-ancestor', base, head, ok=(0, 1)).returncode:
        raise VersionError('Обновите рабочую ветку от origin/main перед подготовкой коммита.')
    version = expected_version(base, tree)

    with tempfile.TemporaryDirectory(prefix='intergentum-commit-') as tmp:
        folder = Path(tmp)
        candidate = folder / 'candidate'
        checkout_tree(tree, candidate, folder / 'index')
        if version is not None:
            set_version(candidate / VERSION_FILE, version)
            set_citation_version(candidate / CITATION_FILE, version)
        for table in TABLES:
            subprocess.run((sys.executable, '-B', f'tools/{Path(table).stem}.py'), cwd=candidate, check=True)
        check_startup(candidate, folder / 'settings')
        if git_id('write-tree') != tree or git_id('rev-parse', 'HEAD') != head:
            raise VersionError('Индекс или HEAD изменился во время проверки. Повторите команду.')
        check_generated_paths()
        # Из проверенной копии берутся только файлы, которые могла записать оснастка.
        updates = {}
        for name in GENERATED:
            contents = (candidate / name).read_bytes()
            path = ROOT / name
            if not path.exists() or path.read_bytes() != contents:
                updates[name] = contents
        # При commit --only Git перенесёт в основной индекс только названные пути.
        # Добавленные хуком файлы иначе окажутся в следующем индексе со старым содержимым.
        index = Path(os.environ.get('GIT_INDEX_FILE', ''))
        if updates and index.match('next-index-*.lock'):
            raise VersionError('Для обновления версии и таблиц выполните git add нужных файлов '
                               'и git commit без списка путей.')
        for name, contents in updates.items():
            (ROOT / name).write_bytes(contents)
        if updates:
            git('add', '--', *updates)
    check_version(base, git_id('write-tree'))
    if version is not None:
        print(f'Версия {version}', file=sys.stderr)


def prepare_commit(message, amend):
    if amend and git_id('rev-parse', 'HEAD') == git_id('rev-parse', ORIGIN_MAIN):
        raise VersionError('Последний коммит уже в origin/main. Подготовьте новый коммит.')
    hook = ROOT / os.fsdecode(git('rev-parse', '--git-path', 'hooks/pre-commit').stdout.rstrip(b'\n'))
    if not (hook.resolve() == ROOT / '.githooks/pre-commit' and os.access(hook, os.X_OK)):
        prepare_index()
    options = ('--amend',) if amend else ()
    result = git('commit', *options, '-m', message)
    sys.stdout.write(result.stdout.decode(errors='replace'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     epilog='Подключить проверку в клоне: git config --local core.hooksPath .githooks')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('-m', '--message', help='сообщение коммита')
    mode.add_argument('--prepare-index', action='store_true', help=argparse.SUPPRESS)
    mode.add_argument('--check-push', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--amend', action='store_true', help='исправить последний коммит до отправки в main')
    args = parser.parse_args(argv)
    if args.message is None and args.amend:
        parser.error('--amend используется вместе с -m')
    try:
        if args.check_push:
            check_push(sys.stdin)
        elif args.prepare_index:
            prepare_index()
        else:
            prepare_commit(args.message, args.amend)
    except (VersionError, OSError, SyntaxError, ValueError, subprocess.SubprocessError) as error:
        print(f'commit_version: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
