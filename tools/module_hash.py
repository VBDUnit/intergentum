#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечень файлов модуля для табеля `modules_table.toml`: `python tools/module_hash.py <папка модуля> [--toml]`
(ТЗ 1.13 §1 п.4–5).

Печатает пары «путь = md5» по правилу включения — тому же, что применяет ядро при старте (`kernel/lib/module_hash.py`):
по умолчанию исходники, данные поведения и бинари; `settings.toml`, `__pycache__`, `tests/` и временные файлы — нет;
`[module].hash_include` / `hash_exclude` из `settings.toml` модуля — учитываются; строка правила — под ключом
`[rule]`. `--toml` печатает готовую таблицу `[<имя>.files]` для табеля. Оснастка разработки: файлы читает сама.
"""
import os
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.lib import module_hash  # noqa: E402 — после настройки пути к репозиторию

USAGE = 'использование: python tools/module_hash.py <папка модуля> [--toml]'


def rule_of(folder):
    """Шаблоны `hash_include` / `hash_exclude` из `settings.toml` модуля (их нет — пустые)."""
    path = os.path.join(folder, module_hash.SETTINGS_FILE)
    if not os.path.isfile(path):
        return (), ()
    with open(path, 'rb') as f:
        section = tomllib.load(f).get('module', {})
    return tuple(section.get('hash_include', ())), tuple(section.get('hash_exclude', ()))


def _entries(folder):
    out = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, name), folder).replace(os.sep, '/')
            out.append(rel)
    return out


def _digest(path):
    """md5 файла по правилу либы (канон v26.125: у текста перевод строк приведён к `\\n`, бинарь — байт в байт)."""
    digest = module_hash.FileDigest(path)
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(module_hash.READ_WINDOW)
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)


def compute(folder):
    """Перечень «относительный путь → md5» папки модуля, включая строку правила под `RULE_KEY`."""
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise FileNotFoundError(f'папка модуля не найдена: {folder}')
    include, exclude = rule_of(folder)
    listing = {module_hash.RULE_KEY: module_hash.rule_digest(include, exclude)}
    for rel in module_hash.select(_entries(folder), include, exclude):
        listing[rel] = _digest(os.path.join(folder, rel))
    return listing


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_toml = '--toml' in argv
    argv = [a for a in argv if a != '--toml']
    if len(argv) != 1 or argv[0] in ('-h', '--help'):
        print(USAGE)
        return 2
    folder = argv[0]
    listing = compute(folder)
    if as_toml:
        name = os.path.basename(os.path.abspath(folder))
        print(f'[{name}.files]')
    for rel, digest in listing.items():
        print(f'"{rel}" = "{digest}"')
    return 0


if __name__ == '__main__':
    sys.exit(main())
