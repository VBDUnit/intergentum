# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля сжатия — только контекст и настройки: операция сжатия живёт в своих объектах и умирает с ними,
политики и дополнения читаются с диска на каждый прогон (арх §4: «кухни нет»). `WARNED` — о каких файлах
дополнений уже предупреждали (пара «путь, время изменения»): битый файл не шумит на каждый прогон."""
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
FOLDER = None
WARNED = ConcurrentDict()
#: Имена зарегистрированных публичных функций — для снятия в `unload` (пишется только в `init`).
PUBLIC = []


def reset():
    global CTX, SETTINGS, FOLDER, WARNED, PUBLIC
    CTX = None
    SETTINGS = None
    FOLDER = None
    WARNED = ConcurrentDict()
    PUBLIC = []
