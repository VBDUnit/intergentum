# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля старта — свойства ЖИВОГО процесса, не данные мира (функции состояния — `None`)."""

#: Контекст модуля (его идентичность) и захваченный канал процесса вверх (`None` — канала нет).
CTX = None
HANDLE = None
#: Настройки (`schema.BootstrapSettings`) и конфигурация запуска процесса (`None` — ядро встроено).
SETTINGS = None
LAUNCH = None
#: Корневая комната, поднятая модулем (`get_root_room`); чью ленту проецировать, обработчик узнаёт у ядра (главная
#: комната), не отсюда.
ROOM_ID = None
#: Проекция ленты корневой на канал — сущность ядра, полученная дверью (`None` — канала нет).
PROJECTION = None
#: Затенения решения проекции (`override_stdio_integration`): кортеж `(номер, модуль-владелец, decide)` в порядке
#: постановки; последний — внешний. Замена кортежа целиком под `Atomic` — читатель (обработчик под замком) видит
#: цепочку целиком до или после.
OVERRIDES = None
OVERRIDE_NUMBERS = None
#: Право поднять корневую (одно на процесс) — ячейка с событием исхода: `None` — свободно; иначе — событие того, кто
#: поднимает. Претендент кладёт своё событие сравнением-обменом с `None`: выиграл — поднимает и потом взводит своё
#: событие; проиграл — получил из того же обмена событие победителя и ждёт его (окна «право взято, события ещё нет»
#: нет по построению).
START = None
START_ROOT = None
START_ERROR = None
#: Задача-писатель проекции (ручка): её дожидается подготовка к выгрузке.
WRITER = None
#: Задачи модуля (читатель, писатель, владельческие объекты, конец входа) — отменяются при выгрузке.
TASKS = []


def reset():
    global CTX, HANDLE, SETTINGS, LAUNCH, ROOM_ID, PROJECTION, OVERRIDES, OVERRIDE_NUMBERS
    global START, START_ROOT, START_ERROR, WRITER, TASKS
    from sync.atomic import Atomic
    CTX = HANDLE = SETTINGS = LAUNCH = ROOM_ID = PROJECTION = WRITER = START_ROOT = START_ERROR = None
    OVERRIDES = Atomic(())
    OVERRIDE_NUMBERS = Atomic(0)
    START = Atomic(None)
    TASKS = []
