# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Защищённые настройки модулей (ТЗ `TZ_kernel_protected_settings`; черновик архитектуры
`docs_ru/design/draft_architecture_protected_settings.md`): файлы хранилища в папке модуля.

Файлы: `settings.bin` — текущая версия; `settings.bin.<n>` — прошлые версии (`n` ≥ 1 без ведущих нулей, 1 — самая
свежая); `settings.bin.tmp` и `settings.bin.<n>.tmp` — новая версия и копии поколений до подмены; `settings.lock` —
файл межпроцессного замка записи. Имя нарочно нейтральное (решение архитектора 24.10). Публичные `fs.*` на этих
файлах в папке любого модуля отказывают (решение 26.10): их читает и меняет только приватный контур `protected.*`."""

STORE_FILE = 'settings.bin'
LOCK_FILE = 'settings.lock'
TMP_SUFFIX = '.tmp'


def is_store_file_name(name):
    """Имя файла хранилища (без папки)? Сравнение — как есть: вызывающий уже привёл регистр по правилу платформы."""
    if name in (STORE_FILE, LOCK_FILE):
        return True
    if name.endswith(TMP_SUFFIX):
        name = name[:-len(TMP_SUFFIX)]
        if name == STORE_FILE:
            return True
    prefix = STORE_FILE + '.'
    if not name.startswith(prefix):
        return False
    tail = name[len(prefix):]
    return tail.isdigit() and tail.isascii() and not tail.startswith('0')
