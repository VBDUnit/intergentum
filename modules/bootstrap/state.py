# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля старта — свойства ЖИВОГО процесса, не данные мира (бутстрап §4: `get_i_state` — `None`)."""
import contextvars

from sync.collections_concurrent import ConcurrentQueue

#: Контекст модуля (его идентичность) и захваченный канал процесса вверх (`None` — канала нет).
CTX = None
HANDLE = None
#: Настройки (`schema.BootstrapSettings`) и конфигурация запуска процесса (`None` — ядро встроено).
SETTINGS = None
LAUNCH = None
#: Корневая комната процесса и её корневая активность.
ROOM_ID = None
ROOT_ID = None
#: Цикл событий процесса — для побудки писателя из синхронного обработчика в любом потоке.
LOOP = None
#: Очередь вывода проекции и её сигнал (заполняет синхронный обработчик, вычерпывает задача-писатель).
OUTBOX = None
OUTBOX_SIGNAL = None
#: Окно старта проекции: корневая создана, но её идентификаторы ещё не известны обработчику (сообщения старта уже в
#: ленте). Пока окно открыто, «кто первым отметил id — тот и отправил» (обработчик или досмотр ленты после создания).
STARTUP = True
OFFERED = None
#: Флаг перекачки: сообщение кладёт в ленту сама проекция входа — наружу его не отправлять (анти-эхо по построению).
PUMPING = contextvars.ContextVar('bootstrap_pumping', default=False)
#: Завершение уже начато (повторы — без эффекта).
SHUTTING_DOWN = False
#: Задача-писатель (ручка): остановка ждёт, пока она выпишет очередь.
WRITER = None
#: Задача остановки (ручка): переживает выгрузку модуля — выгрузка и есть её шаг.
STOPPER = None
#: Задачи проекции (читатель, владельческие объекты, писатель) — гасятся при выгрузке.
TASKS = []


def reset():
    global CTX, HANDLE, SETTINGS, LAUNCH, ROOM_ID, ROOT_ID, LOOP, OUTBOX, OUTBOX_SIGNAL, SHUTTING_DOWN, TASKS, STARTUP, OFFERED, WRITER, STOPPER
    from sync.async_floor import AsyncAutoResetEvent
    from sync.collections_rw import ReadWriteSet
    CTX = HANDLE = SETTINGS = LAUNCH = ROOM_ID = ROOT_ID = LOOP = WRITER = STOPPER = None
    OUTBOX = ConcurrentQueue('bootstrap.outbox')
    OUTBOX_SIGNAL = AsyncAutoResetEvent('bootstrap.outbox')
    SHUTTING_DOWN = False
    TASKS = []
    STARTUP = True
    OFFERED = ReadWriteSet('bootstrap.offered_at_startup')
