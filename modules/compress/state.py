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
#: Имена зарегистрированных тулов — для снятия в `unload`.
TOOLS = []
#: Подписки модуля — для снятия в `unload`.
SUBSCRIPTIONS = []
#: Идущие сжатия лент: id активности → (живой экземпляр, число операций) (пункт меню «Сжать контекст» выключен,
#: пока жмут). Счётчик, а не флаг: две операции по одной ленте законны (вторая откажет сверкой при вливании).
RUNNING = ConcurrentDict()
#: Экземпляры, влитые на текущем шаге загрузки. Метка проверяется после P-кадров.
RESTORED = ConcurrentDict()
#: Очередь заявок раздатчику задач машины сжатия (`jobs.py`) и ручка самого раздатчика (`None` — не поднят).
JOBS = None
DISPATCHER = None


def reset():
    global CTX, SETTINGS, FOLDER, WARNED, PUBLIC, TOOLS, SUBSCRIPTIONS, RUNNING, RESTORED, JOBS, DISPATCHER
    from sync.async_floor import AsyncQueue
    CTX = None
    SETTINGS = None
    FOLDER = None
    WARNED = ConcurrentDict()
    PUBLIC = []
    TOOLS = []
    SUBSCRIPTIONS = []
    RUNNING = ConcurrentDict()
    RESTORED = ConcurrentDict()
    JOBS = AsyncQueue('compress.jobs')
    DISPATCHER = None
