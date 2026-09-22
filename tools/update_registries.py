#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Оркестратор реестров: запускает все скрипты tools/registries/*.py по порядку имени.

Каждый скрипт-реестр обновляет СВОЙ файл в docs_ru/dev/registries/ по фактическому состоянию
репозитория (реестр либ — по папкам lib/, реестр событий — по коду, глоссарий имён — по докам, ...).
Запускается всегда перед тестами (tests/conftest или CI) — реестры никогда не бывают устаревшими,
потому что их никто не обновляет руками. Новый реестр = новый скрипт в tools/registries/.

Контракт скрипта-реестра: модуль с функцией `update(root: str) -> str` — возвращает путь
записанного файла; печатает ничего; при ошибке — исключение (оркестратор останавливает тесты).
"""
import importlib.util, os, sys, glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REG_DIR = os.path.join(ROOT, 'tools', 'registries')

def main() -> int:
    written = []
    for path in sorted(glob.glob(os.path.join(REG_DIR, '*.py'))):
        name = os.path.basename(path)[:-3]
        if name.startswith('_'):
            continue
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        out = mod.update(ROOT)
        written.append((name, os.path.relpath(out, ROOT)))
    for name, out in written:
        print(f'[registry] {name} -> {out}')
    return 0

if __name__ == '__main__':
    sys.exit(main())
