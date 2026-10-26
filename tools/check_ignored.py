# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка репозитория: файлы защищённых настроек модулей и главный ключ не попадают в git (ТЗ
`TZ_kernel_protected_settings` §2.6, решение архитектора 24.10).

Оснастка, не линтер кода: линтеры читают синтаксическое дерево, а это правило о файлах репозитория. Две проверки:
(1) в `.gitignore` есть все строки `REQUIRED`; (2) `git ls-files` не знает ни одного такого файла (уже закоммиченный
файл `.gitignore` не спасает). Запуск — `python tools/check_ignored.py`; ненулевой код — нарушение. Тест-каркас
зовёт `check()` из `tests/lint/`."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.lib import module_hash  # noqa: E402 — путь к репозиторию добавлен строкой выше

#: Строки `.gitignore`: файлы хранилища в папках модулей и файл главного ключа рядом с `kernel_table.toml`.
REQUIRED = ('modules/*/settings.bin', 'modules/*/settings.bin.*', 'modules/*/settings.lock', '/local.bin',
            '/local.bin.*')
KEY_FILE = 'local.bin'


def missing_lines(gitignore_text):
    """Строки `REQUIRED`, которых нет в тексте `.gitignore` (сравнение по строке без пробелов по краям)."""
    present = {line.strip() for line in gitignore_text.splitlines()}
    return tuple(line for line in REQUIRED if line not in present)


def is_protected_path(relative):
    """Путь из `git ls-files` (разделитель `/`) — файл хранилища модуля или главного ключа?"""
    parts = relative.split('/')
    if len(parts) == 1:
        return parts[0] == KEY_FILE or parts[0].startswith(KEY_FILE + '.')
    return len(parts) == 3 and parts[0] == 'modules' and module_hash.is_protected_store_file(parts[2])


def tracked_protected(tracked):
    return tuple(path for path in tracked if is_protected_path(path))


def check(root=ROOT):
    """Список нарушений словами (пусто — всё чисто)."""
    problems = []
    gitignore = os.path.join(root, '.gitignore')
    text = ''
    if os.path.isfile(gitignore):
        with open(gitignore, encoding='utf-8') as handle:
            text = handle.read()
    for line in missing_lines(text):
        problems.append(f'в .gitignore нет строки «{line}»')
    listed = subprocess.run(['git', 'ls-files'], cwd=root, capture_output=True, text=True, timeout=60)
    if listed.returncode != 0:
        problems.append(f'git ls-files не отработал: {listed.stderr.strip()}')
    else:
        for path in tracked_protected(listed.stdout.splitlines()):
            problems.append(f'файл защищённых настроек в git: {path} — убрать из индекса (git rm --cached)')
    return problems


def main():
    problems = check()
    for problem in problems:
        print(problem)
    print(f'нарушений: {len(problems)}')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
