#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Копии либ в модулях из репозиториев либ: `python tools/sync_libs.py`.

Правило копий (`docs_ru/dev/registries/LIBS.md`): источник истины — репозиторий либы; в модулях лежат КОПИИ, каждая —
одинаковый код одной версии; правится только репозиторий либы, копии обновляются механически этим инструментом.
Копия — папка `modules/<модуль>/lib/<либа>/` с паспортом `LIB.toml` (name, version, source_repo, source_commit, status,
mirrors, binary_paths) и деревом пакета либы.

Режимы:
  --lib <имя> --source <путь к клону репо либы>   разложить пакет либы во все копии с этим именем (dry-run: --dry-run);
  --check [--lib <имя>] [--source <путь>]          сверить копии между собой (и с источником, если дан); без записи.

Сеть инструмент не трогает: клон репозитория либы готовит человек (или сессия) заранее.
Из репозитория либы в копию едет только пакет (`<репо>/<имя>/`); тесты, документы, служебные файлы репо — нет.
Паспорт копии: name/mirrors/binary_paths не трогаются, version/status берутся из `<репо>/LIB.toml`,
source_repo — оттуда же, source_commit — текущий коммит клона (читается из `.git` без запуска git).
Пока у либы нет репозитория, источник — распакованная поставка (папка без `.git` и без `LIB.toml`): версия берётся из
`__version__` пакета (разбором текста, без импорта), источник в паспорте — из `--source-label` (например «поставка 19.10»)."""
import argparse
import ast
import hashlib
import os
import shutil
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES_DIR = 'modules'
LIB_DIR = 'lib'
PASSPORT = 'LIB.toml'
SKIP_DIRS = {'__pycache__', '.git'}
SKIP_SUFFIXES = ('.pyc', '.pyo')
PASSPORT_ORDER = ('name', 'version', 'source_repo', 'source_commit', 'status', 'mirrors', 'binary_paths')
HEADER = ('# SPDX-License-Identifier: Apache-2.0', '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)')


class SyncError(Exception):
    """Отказ инструмента: что не так и где."""


def read_passport(folder):
    path = os.path.join(folder, PASSPORT)
    if not os.path.isfile(path):
        raise SyncError(f'нет паспорта {PASSPORT}: {folder}')
    with open(path, 'rb') as f:
        return tomllib.load(f)


def copies_of(lib, root=ROOT):
    """Все копии либы `lib`: папки `modules/*/lib/<lib>/` с паспортом, где name == lib."""
    found = []
    modules = os.path.join(root, MODULES_DIR)
    for module in sorted(os.listdir(modules)) if os.path.isdir(modules) else ():
        folder = os.path.join(modules, module, LIB_DIR, lib)
        if os.path.isdir(folder):
            passport = read_passport(folder)
            if passport.get('name') != lib:
                raise SyncError(f'паспорт {folder}/{PASSPORT}: name = {passport.get("name")!r}, ожидалось {lib!r}')
            found.append(folder)
    return found


def all_libs(root=ROOT):
    """Имена всех либ, у которых есть хотя бы одна копия в модулях."""
    names = set()
    modules = os.path.join(root, MODULES_DIR)
    for module in os.listdir(modules) if os.path.isdir(modules) else ():
        libs = os.path.join(modules, module, LIB_DIR)
        if os.path.isdir(libs):
            names.update(n for n in os.listdir(libs) if not n.startswith(('_', '.')) and os.path.isdir(os.path.join(libs, n)))
    return sorted(names)


def _files(folder, skip_passport):
    """Относительные пути файлов дерева в устойчивом порядке; ссылки не идут — отказ."""
    out = []
    for base, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            path = os.path.join(base, name)
            if os.path.islink(path):
                raise SyncError(f'символьная ссылка в дереве либы: {path}')
            rel = os.path.relpath(path, folder).replace(os.sep, '/')
            if rel.endswith(SKIP_SUFFIXES) or (skip_passport and rel == PASSPORT):
                continue
            out.append(rel)
    return out


def tree_digest(folder, skip_passport=True):
    """Отпечаток дерева: sha256 по путям и содержимому (паспорт копии не входит — он у копий разный)."""
    h = hashlib.sha256()
    for rel in _files(folder, skip_passport):
        h.update(rel.encode('utf-8') + b'\0')
        with open(os.path.join(folder, rel), 'rb') as f:
            h.update(hashlib.sha256(f.read()).digest())
    return h.hexdigest()


def source_package(source, lib):
    package = os.path.join(source, lib)
    if not os.path.isdir(package):
        raise SyncError(f'в репозитории либы нет пакета «{lib}/»: {source}')
    return package


def source_commit(source):
    """Текущий коммит клона по файлам `.git` (HEAD → ссылка → refs/ или packed-refs); не нашли — пустая строка."""
    git = os.path.join(source, '.git')
    head_path = os.path.join(git, 'HEAD')
    if not os.path.isfile(head_path):
        return ''
    with open(head_path, encoding='utf-8') as f:
        head = f.read().strip()
    if not head.startswith('ref: '):
        return head
    ref = head[5:]
    loose = os.path.join(git, *ref.split('/'))
    if os.path.isfile(loose):
        with open(loose, encoding='utf-8') as f:
            return f.read().strip()
    packed = os.path.join(git, 'packed-refs')
    if os.path.isfile(packed):
        with open(packed, encoding='utf-8') as f:
            for line in f:
                parts = line.strip().split(' ')
                if len(parts) == 2 and parts[1] == ref:
                    return parts[0]
    return ''


def source_meta(source, lib, label=None):
    """Паспорт источника: `LIB.toml` репозитория либы, а без него (распакованная поставка) — версия из `__version__`
    пакета (по тексту `__init__.py`, без импорта чужого кода) и метка источника из аргумента."""
    if os.path.isfile(os.path.join(source, PASSPORT)):
        meta = read_passport(source)
        if label:
            meta['source_repo'] = label
        return meta
    init = os.path.join(source_package(source, lib), '__init__.py')
    version = ''
    if os.path.isfile(init):
        with open(init, encoding='utf-8') as f:
            tree = ast.parse(f.read(), filename=init)
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == '__version__' for t in node.targets):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    version = node.value.value
    if not label:
        raise SyncError(f'в источнике нет {PASSPORT}: укажите --source-label (что это за поставка)')
    return {'name': lib, 'version': version, 'status': 'ready', 'source_repo': label}


def _toml_value(value):
    if isinstance(value, list):
        return '[' + ', '.join(_toml_value(v) for v in value) + ']'
    text = str(value).replace('\\', '\\\\').replace('"', '\\"')
    return f'"{text}"'


def render_passport(passport):
    lines = list(HEADER)
    keys = [k for k in PASSPORT_ORDER if k in passport] + sorted(k for k in passport if k not in PASSPORT_ORDER)
    lines += [f'{key} = {_toml_value(passport[key])}' for key in keys]
    return '\n'.join(lines) + '\n'


def sync(lib, source, dry_run=False, root=ROOT, label=None):
    """Разложить пакет либы во все её копии. Вернуть список (копия, что сделано)."""
    package = source_package(source, lib)
    meta = source_meta(source, lib, label)
    if meta.get('name') != lib:
        raise SyncError(f'паспорт репозитория {source}/{PASSPORT}: name = {meta.get("name")!r}, ожидалось {lib!r}')
    commit = source_commit(source)
    targets = copies_of(lib, root)
    if not targets:
        raise SyncError(f'у либы «{lib}» нет ни одной копии в modules/*/lib/ — создать папку с паспортом руками')
    wanted = tree_digest(package, skip_passport=False)
    report = []
    for target in targets:
        passport = read_passport(target)
        passport.update(version=meta.get('version', ''), status=meta.get('status', ''),
                        source_repo=meta.get('source_repo', ''), source_commit=commit)
        same = tree_digest(target) == wanted
        report.append((target, 'без изменений кода' if same else 'обновлено'))
        if dry_run:
            continue
        for rel in _files(target, skip_passport=True):          # старое дерево — целиком, паспорт остаётся
            os.remove(os.path.join(target, rel))
        for base, dirs, _ in os.walk(target, topdown=False):
            if base != target and not os.listdir(base):
                os.rmdir(base)
        for rel in _files(package, skip_passport=False):
            dest = os.path.join(target, *rel.split('/'))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(os.path.join(package, *rel.split('/')), dest)
        with open(os.path.join(target, PASSPORT), 'w', encoding='utf-8', newline='\n') as f:
            f.write(render_passport(passport))
    return report


def check(libs, source=None, root=ROOT):
    """Расхождения: копии одной либы между собой, версии в паспортах, и (если дан источник) копия ↔ пакет репо."""
    problems = []
    for lib in libs:
        targets = copies_of(lib, root)
        digests = {t: tree_digest(t) for t in targets}
        versions = {t: read_passport(t).get('version', '') for t in targets}
        if len(set(digests.values())) > 1:
            problems.append(f'{lib}: копии различаются по коду — ' + ', '.join(sorted(os.path.relpath(t, root) for t in targets)))
        if len(set(versions.values())) > 1:
            problems.append(f'{lib}: копии различаются версией в паспорте — {sorted(set(versions.values()))}')
        if source is not None:
            wanted = tree_digest(source_package(source, lib), skip_passport=False)
            for t, d in digests.items():
                if d != wanted:
                    problems.append(f'{lib}: копия {os.path.relpath(t, root)} не совпадает с репозиторием либы')
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description='Копии либ в модулях из репозиториев либ.')
    parser.add_argument('--lib', help='имя либы (папка пакета в репо и в modules/*/lib/)')
    parser.add_argument('--source', help='путь к локальному клону репозитория либы')
    parser.add_argument('--check', action='store_true', help='только сверка, без записи')
    parser.add_argument('--dry-run', action='store_true', help='показать, что будет сделано, без записи')
    parser.add_argument('--source-label', help='метка источника в паспорте (обязательна для поставки без LIB.toml)')
    args = parser.parse_args(argv)
    try:
        if args.check:
            libs = [args.lib] if args.lib else all_libs()
            problems = check(libs, args.source)
            for line in problems:
                print(line)
            return 1 if problems else 0
        if not args.lib or not args.source:
            parser.error('для раскладки нужны --lib и --source (или --check)')
        for target, what in sync(args.lib, args.source, args.dry_run, label=args.source_label):
            print(f'{os.path.relpath(target, ROOT)}: {what}{" (dry-run)" if args.dry_run else ""}')
        return 0
    except SyncError as error:
        print(f'sync_libs: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
