#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Таблица хешей ядра `kernel_table.toml` (ТЗ 1.15 §1 п.31): `python tools/kernel_table.py [--check]`.

Перечень «путь → md5» папок `kernel/` и `sync/` по тому же правилу включения, что применяет ядро при сборке
(`kernel/integrity.py`: `DEFAULT_INCLUDE`, без `__pycache__`/`tests`/временных), пути с префиксом папки, строка правила —
под ключом `[rule]`. Пишется оркестратором реестров перед каждым прогоном тестов (`tools/registries/kernel_table.py`);
`--check` сверяет файл с кодом и возвращает 1 при расхождении. Оснастка разработки: файлы читает сама.
"""
import os
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.integrity import KERNEL_FOLDERS, TABLE_FILES_KEY, digest  # noqa: E402 — после настройки пути
from kernel.lib import module_hash  # noqa: E402
from tools import module_hash as hash_tool  # noqa: E402

TABLE_NAME = 'kernel_table.toml'
HEADER = ('# Таблица хешей ядра (генерируется `tools/kernel_table.py` через `tools/update_registries.py`; руками не '
          'править).\n# Ядро сверяет с ней `kernel/` и `sync/` при сборке (настройка `kernel_integrity_check`); хеш '
          'ядра — дайджест этого перечня.')


def compute(root=ROOT):
    """Перечень кода ядра: папки `KERNEL_FOLDERS`, пути с префиксом папки, строка правила под `RULE_KEY`."""
    listing = {module_hash.RULE_KEY: module_hash.rule_digest((), ())}
    for folder in KERNEL_FOLDERS:
        for rel, value in hash_tool.compute(os.path.join(root, folder)).items():
            if rel != module_hash.RULE_KEY:
                listing[f'{folder}/{rel}'] = value
    return listing


def render(listing):
    lines = ['# SPDX-License-Identifier: Apache-2.0', '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)', HEADER, '',
             f'kernel_hash = "{digest(listing)}"', '', f'[{TABLE_FILES_KEY}]']
    for key in sorted(listing, key=module_hash.normalize):
        lines.append(f'"{key}" = "{listing[key]}"')
    return '\n'.join(lines) + '\n'


def table_path(root=ROOT):
    return os.path.join(root, TABLE_NAME)


def update(root=ROOT):
    """Записать таблицу по фактическому коду; вернуть путь файла."""
    path = table_path(root)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(render(compute(root)))
    return path


def check(root=ROOT):
    path = table_path(root)
    if not os.path.isfile(path):
        return False
    with open(path, 'rb') as f:
        table = tomllib.load(f)
    return table.get(TABLE_FILES_KEY) == compute(root)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if '--check' in argv:
        if check():
            return 0
        sys.stderr.write(f'{TABLE_NAME} расходится с кодом: python tools/kernel_table.py\n')
        return 1
    print(update())
    return 0


if __name__ == '__main__':
    sys.exit(main())
