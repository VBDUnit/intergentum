# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля скачивания — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт ничего):
контекст, настройки, имена собственных регистраций для снятия в `unload`, замки записи `.download` (живой ресурс
процесса) и куки сайтов (кеш). Прогресс и параметры каждого скачивания живут в лентах инструментальных активностей и на диске
(`.download`), не здесь."""
from modules.download.cookies import Jar
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: Имена зарегистрированных тулов — снимаются в `unload` в обратном порядке.
TOOLS = ()
#: Путь `.download` → `AsyncLock`: один писатель на хвост. Два скачивания в один путь (два вызова, или прежнее тело,
#: которое после загрузки снимка в том же процессе ещё дописывает буфер в своём `finally`, и воскрешённое) иначе
#: писали бы в один файл вперемешку, а смещение докачки читалось бы до последней записи прежнего.
WRITERS = None
#: Куки сайтов — одно хранилище на систему, как у одного браузера (решения владельца 09.11; `cookies.py`): в памяти до
#: перезапуска, в снимок не идёт — кеш, сервер поставит заново.
COOKIES = None


def reset():
    global CTX, SETTINGS, TOOLS, WRITERS, COOKIES
    CTX = None
    SETTINGS = None
    TOOLS = ()
    WRITERS = ConcurrentDict('download.writers')
    COOKIES = Jar()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
