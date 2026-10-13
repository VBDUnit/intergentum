# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр готовых механизмов: что исполнитель обязан взять, а не написать заново (плашка п.18; ТЗ ревизии 1.1–1.10 §4.6).

Собирается из публичных имён слоя `sync/` (`__all__`), либ ядра `kernel/lib/*.py` и файлов ядра с пометкой
`#: MECHANISM: <секция>` в шапке (ТЗ 1.15ж, пакет 4.9): имя → файл → первая строка докстринга. Руками не правится:
новый механизм попадает сюда сам, как только у его файла есть пометка, у него — публичное имя и докстринг.
"""
import ast
import importlib
import os
import sys
import types

HEADER = '# Реестр готовых механизмов (генерируется `tools/registries/mechanisms.py`; руками не править)'
#: Пометка файла ядра, чьи публичные имена — механизмы (ТЗ 1.15ж, пакет 4.9: X-16): `#: MECHANISM: <секция>` в шапке
#: модуля. Ручного списка файлов нет: новая дверь попадает в реестр вместе с пометкой своего файла.
MARK = '#: MECHANISM:'
#: Сколько первых строк файла просматривается в поисках пометки — шапка модуля, не тело.
MARK_LINES = 40
#: Либы ядра — секция по положению (`kernel/lib/*.py`), без пометки.
LIB_SECTION = 'Алгоритмы над данными'


def _marked_sections(root):
    """`{секция: [файлы]}` по пометкам в шапках файлов `kernel/` (кроме `kernel/lib/`) в порядке обхода."""
    sections = {}
    kernel_root = os.path.join(root, 'kernel')
    for folder, dirs, files in os.walk(kernel_root):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__' and not d.startswith('.'))
        rel_folder = os.path.relpath(folder, root).replace(os.sep, '/')
        if rel_folder == 'kernel/lib' or rel_folder.startswith('kernel/lib/'):
            continue
        for name in sorted(files):
            if not name.endswith('.py'):
                continue
            rel = f'{rel_folder}/{name}'
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                head = [next(f, '') for _ in range(MARK_LINES)]
            for line in head:
                if line.startswith(MARK):
                    sections.setdefault(line[len(MARK):].strip(), []).append(rel)
                    break
    return sections

#: Разбивка слоя `sync/` по модулям-источникам.
SYNC_SECTIONS = (
    ('Ожидание и замки', ('sync.base', 'sync.locks', 'sync.signals', 'sync.async_floor', 'sync.interprocess',
                          'sync.shared_memory', 'sync.settings', 'sync.errors', 'sync.atomic', 'sync.mutable')),
    ('Коллекции, очереди и пул', ('sync.collections_concurrent', 'sync.collections_rw', 'sync.queues', 'sync.pool')),
    ('Потоки, процессы и таймеры', ('sync.threads', 'sync.tasks', 'sync.timers', 'sync.processes', 'sync.context',
                                    'sync.debug')),
)


def _first_doc_line(node):
    doc = ast.get_docstring(node)
    return doc.strip().splitlines()[0].strip() if doc else '—'


def _public_names(root, rel):
    """Публичные def/class верхнего уровня файла → (имя, первая строка докстринга)."""
    with open(os.path.join(root, rel), encoding='utf-8') as f:
        tree = ast.parse(f.read())
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
            out.append((node.name, _first_doc_line(node)))
    return out


def _sync_rows(root):
    if root not in sys.path:
        sys.path.insert(0, root)
    sync = importlib.import_module('sync')
    rows = {title: [] for title, _ in SYNC_SECTIONS}
    other = []
    for name in sorted(sync.__all__):
        obj = getattr(sync, name)
        if isinstance(obj, types.ModuleType) or not (callable(obj) or isinstance(obj, type)):
            continue                                        # подмодули и константы слоя — не механизмы
        module = getattr(obj, '__module__', None) or ''
        doc = (getattr(obj, '__doc__', None) or '').strip().splitlines()
        first = doc[0].strip() if doc else '—'
        rel = module.replace('.', '/') + '.py' if module.startswith('sync') else 'sync/__init__.py'
        placed = False
        for title, modules in SYNC_SECTIONS:
            if module in modules:
                rows[title].append((name, rel, first))
                placed = True
                break
        if not placed:
            other.append((name, rel, first))
    if other:
        rows.setdefault('Прочее слоя', []).extend(other)
    return rows


def _table(rows):
    lines = ['| Имя | Файл | Что это |', '|---|---|---|']
    for name, rel, doc in rows:
        safe = doc.replace('|', '\\|')
        lines.append(f'| `{name}` | `{rel}` | {safe} |')
    return lines


def update(root: str) -> str:
    lines = [HEADER, '',
             'Перед новой функцией-помощником, обёрткой, циклом ожидания, очередью, пулом, сравнением значений или '
             'выводом идентичности исполнитель ищет здесь и грепом по названным файлам (плашка п.18). Второй экземпляр '
             'механизма в кодовой базе — дефект.', '']
    for title, rows in _sync_rows(root).items():
        if rows:
            lines += [f'## {title} (слой `sync/`)', ''] + _table(rows) + ['']
    sections = list(_marked_sections(root).items())
    lib_folder = os.path.join(root, 'kernel', 'lib')
    if os.path.isdir(lib_folder):
        sections.append((LIB_SECTION, tuple(sorted(f'kernel/lib/{name}' for name in os.listdir(lib_folder)
                                                   if name.endswith('.py') and name != '__init__.py'))))
    for title, files in sections:
        rows = []
        for rel in files:
            if os.path.exists(os.path.join(root, rel)):
                rows += [(name, rel, doc) for name, doc in _public_names(root, rel)]
        if rows:
            lines += [f'## {title}', ''] + _table(rows) + ['']
    out_dir = os.path.join(root, 'docs_ru', 'dev', 'registries')
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, 'MECHANISMS.md')
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines).rstrip() + '\n')
    return out
