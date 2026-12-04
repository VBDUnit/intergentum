# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля (ТЗ `TZ_module_recorder` §7, §11). Всё здесь — сессия оператора и кеши: модель вкладки, идущая
запись, индексы записей, учёт окон gui, точки останова. В мир не входит: `restore_state` ничего не восстанавливает
(перемотка не откатывает пульт), модель вкладки едет в кадрах только как показ."""

CTX = None
SETTINGS = None
#: Модель вкладки — `model.Cell` в `Atomic` (копия при записи: снимок модели читается одной операцией).
MODEL = None
#: Операции, меняющие записи (старт, стоп, вход в просмотр, «Вернуться сюда», удаление), — по одной.
OPERATIONS = None
#: Идущая запись — `recording.Session` либо `None` (в `Atomic`).
RECORDING = None
#: Индексы записей: id записи → `storage.Index`.
INDEXES = None
CATALOG_ORDER = None
#: Кеш подготовленных исторических позиций.
POSITION_CACHE = None
#: Учёт окон gui: `(gui, session)` → `playback.Watch`.
WINDOWS = None
#: Мгновенные снимки по сессиям окон. Файлы держит задача выдачи.
INSTANT_JOBS = None
#: Точки останова — `breakpoints.manager.Breakpoints`.
BREAKPOINTS = None
#: Постоянные подписки модуля.
SUBSCRIPTIONS = ()
#: Версия списка записей для модели вкладки (растёт на каждом изменении списка).
LIST_VERSION = None
#: Номер «открой вкладку» по щелчку в дереве: вкладка исполняет каждый номер один раз (данные пульта gui помнит).
OPENS = None
#: Взводится выгрузкой: задачи модуля выходят.
STOP = None


def alive():
    """Модуль жив (для ожиданий слоя примитивов)."""
    return CTX is not None and CTX.is_alive and STOP is not None and not STOP.is_set()


def reset():
    global CTX, SETTINGS, MODEL, OPERATIONS, RECORDING, INDEXES, WINDOWS, BREAKPOINTS, SUBSCRIPTIONS, STOP, LIST_VERSION, \
        OPENS, INSTANT_JOBS, POSITION_CACHE, CATALOG_ORDER
    from sync.async_floor import AsyncLock, AsyncManualResetEvent
    from sync.atomic import Atomic
    from sync.collections_rw import ReadWriteDict
    from modules.recorder import model
    CTX = None
    SETTINGS = None
    MODEL = Atomic(model.EMPTY)
    OPERATIONS = AsyncLock('recorder.operations')
    RECORDING = Atomic(None)
    INDEXES = ReadWriteDict('recorder.indexes')
    CATALOG_ORDER = Atomic((None, ()))
    POSITION_CACHE = None
    WINDOWS = ReadWriteDict('recorder.windows')
    INSTANT_JOBS = ReadWriteDict('recorder.instant-jobs')
    BREAKPOINTS = None
    SUBSCRIPTIONS = ()
    STOP = AsyncManualResetEvent('recorder.stop')
    LIST_VERSION = Atomic(0)
    OPENS = Atomic(0)
