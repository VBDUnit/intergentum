# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля старта — свойства ЖИВОГО процесса, не данные мира (бутстрап §4: `get_i_state` — `None`)."""

#: Контекст модуля (его идентичность) и захваченный канал процесса вверх (`None` — канала нет).
CTX = None
HANDLE = None
#: Настройки (`schema.BootstrapSettings`) и конфигурация запуска процесса (`None` — ядро встроено).
SETTINGS = None
LAUNCH = None
#: Корневая комната процесса и её корневая активность.
ROOM_ID = None
ROOT_ID = None
#: Проекция корневой ленты на канал процесса — сущность ядра (ТЗ 1.15ж, пакет 4.12): очередь вывода, писатель,
#: читатель, анти-эхо; `None` — канала нет.
PROJECTION = None
#: Окно старта проекции: корневая создана, но её идентификаторы ещё не известны обработчику (сообщения старта уже в
#: ленте). Пока окно открыто, «кто первым отметил id — тот и отправил» (обработчик или досмотр ленты после создания).
STARTUP = True
OFFERED = None
#: Право остановить процесс (одно на процесс, атомарно — ТЗ 1.15ж, пакет 1.13: B-05): 0 — свободно, 1 — взято;
#: инициируют из разных потоков (смерть корневой — поток снёсшего, отказ корневой — цикл).
SHUTTING_DOWN = None
#: Идёт замена корневой снимком от родителя (горячая загрузка, 1.15д): смерть прежней корневой при предочистке
#: замещения — не повод останавливать процесс.
REPLACING_ROOT = False
#: Право поднять корневую (одно на процесс): 0 — свободно, 1 — взято (идёт создание или корневая есть). Корень,
#: с которым она поднята (`None` — по заказу родителя), и ожидание исхода для одновременных пинков.
START_CLAIM = None
START_ROOT = None
START_DONE = None
START_ERROR = None
#: Задача-писатель проекции (ручка); знак ей «выписать очередь и выйти» — `PROJECTION.finish()` стадии подготовки к
#: выгрузке модуля (ТЗ 1.15ж, пакет 1.18: B-04) — до неё писатель живёт при любом источнике остановки (сигнал ОС,
#: смерть корневой): финальные сообщения чужих умирающих модулей ещё уходят наружу.
WRITER = None
#: Задача остановки (ручка): переживает выгрузку модуля — выгрузка и есть её шаг.
STOPPER = None
#: Задачи проекции (читатель, владельческие объекты, писатель) — гасятся при выгрузке.
TASKS = []


def reset():
    global CTX, HANDLE, SETTINGS, LAUNCH, ROOM_ID, ROOT_ID, PROJECTION, SHUTTING_DOWN, TASKS, REPLACING_ROOT
    global STARTUP, OFFERED, WRITER, STOPPER, START_CLAIM, START_ROOT, START_DONE, START_ERROR
    from sync.atomic import Atomic
    from sync.collections_rw import ReadWriteSet
    CTX = HANDLE = SETTINGS = LAUNCH = ROOM_ID = ROOT_ID = WRITER = STOPPER = START_ROOT = START_DONE = START_ERROR = None
    PROJECTION = None
    SHUTTING_DOWN = Atomic(0)
    REPLACING_ROOT = False
    TASKS = []
    STARTUP = True
    OFFERED = ReadWriteSet('bootstrap.offered_at_startup')
    START_CLAIM = Atomic(0)
