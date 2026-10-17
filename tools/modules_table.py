#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Табель модулей `modules_table.toml` в корне репозитория (арх 060 «Табель модулей», 070 §7):
`python tools/modules_table.py [--check]`.

Две независимые оси табеля — критичность и перечень файлов с md5. Критичность решает архитектор руками (строка
`critical` модуля); перечни файлов пересчитывает этот инструмент по фактическому содержимому `modules/<имя>/` для
каждого модуля, УПОМЯНУТОГО в табеле (упомянут ≠ критический; модуль вне табеля — без хеша, его сюда не добавляют
автоматически). Зовётся через `tools/update_registries.py` перед каждым прогоном — перечни никогда не бывают
устаревшими. Расчёт перечня — `tools/module_hash.py` (та же либа, что у ядра при сверке)."""
import os
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kernel.lib import module_hash  # noqa: E402 — после настройки пути к репозиторию
from tools import module_hash as hash_tool  # noqa: E402

TABLE_NAME = 'modules_table.toml'
MODULES_DIR = 'modules'
FILES_KEY = 'files'
CRITICAL_KEY = 'critical'
HEADER = ('# Табель модулей (арх 060 «Табель модулей», 070 §7): две независимые оси — критичность и перечень файлов с '
          'md5.\n# Критичность (`critical`) ставится руками; перечни `[<имя>.files]` пересчитывает '
          '`tools/modules_table.py` через\n# `tools/update_registries.py` по фактическому содержимому `modules/<имя>/` '
          '— руками не править. Упомянут ≠ критический.\n# Процесс берёт табель параметром `--modules_table=<путь>`; '
          'без параметра — `modules_table.toml` рядом с папкой модулей.')


def table_path(root=ROOT):
    return os.path.join(root, TABLE_NAME)


def read(root=ROOT):
    """Табель как записан: `имя → {critical, files}`; файла нет — пустой."""
    path = table_path(root)
    if not os.path.isfile(path):
        return {}
    with open(path, 'rb') as f:
        return tomllib.load(f)


def compute(root=ROOT):
    """Табель с пересчитанными перечнями: критичность — из файла, перечень — по папке модуля; папки нет — перечень
    остаётся прежним (модуль мог приехать не из `modules/`)."""
    out = {}
    for name, entry in read(root).items():
        if not isinstance(entry, dict):
            raise ValueError(f'{TABLE_NAME}: строка «{name}» — таблица с полями critical/files')
        folder = os.path.join(root, MODULES_DIR, name)
        files = hash_tool.compute(folder) if os.path.isdir(folder) else entry.get(FILES_KEY)
        out[name] = {CRITICAL_KEY: bool(entry.get(CRITICAL_KEY, False)), FILES_KEY: files}
    return out


def render(table):
    lines = ['# SPDX-License-Identifier: Apache-2.0', '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)', HEADER]
    for name in sorted(table):
        entry = table[name]
        lines.extend(('', f'[{name}]', f'{CRITICAL_KEY} = {"true" if entry[CRITICAL_KEY] else "false"}'))
        files = entry.get(FILES_KEY)
        if files:
            lines.extend(('', f'[{name}.{FILES_KEY}]'))
            lines.extend(f'"{key}" = "{files[key]}"' for key in sorted(files, key=module_hash.normalize))
    return '\n'.join(lines) + '\n'


def update(root=ROOT):
    """Переписать табель с пересчитанными перечнями; табеля нет — ничего не создавать (критичность — решение
    архитектора, пустой табель ему не нужен). Вернуть путь файла."""
    path = table_path(root)
    if os.path.isfile(path):
        text = render(compute(root))  # сначала расчёт по старому файлу, потом запись: открытие на запись обнуляет его
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
    return path


def check(root=ROOT):
    """Табеля нет — сверять нечего (истина); есть — перечни совпадают с папками."""
    if not os.path.isfile(table_path(root)):
        return True
    current = read(root)
    return all(current[name].get(FILES_KEY) == entry[FILES_KEY] for name, entry in compute(root).items())


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if '--check' in argv:
        if check():
            return 0
        sys.stderr.write(f'{TABLE_NAME} расходится с папками модулей: python tools/modules_table.py\n')
        return 1
    print(update())
    return 0


if __name__ == '__main__':
    sys.exit(main())
