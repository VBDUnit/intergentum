# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля (арх §4, справочный блок §3): контекст, настройки, перечень агентов, кеш токенов, агенты в
сжатии, тикер. Всё производное — в снимок не едет, после загрузки греется лениво."""

CTX = None
SETTINGS = None
#: Агенты, о рождении которых сказало ядро: id (текст) → экземпляр. Мёртвых тик вычёркивает сам (решение архитектора 29.10:
#: перебрать все активности модулю нельзя, спуск по детям теряет сирот и параллельные корни — свой перечень).
AGENTS = None
#: Кеш тика: id агента (текст) → `monitor.Record`. Пишет только тикер.
CACHE = None
#: Экземпляры агентов, у которых идёт ожидание или сжатие: активность → `True`.
RUNNING = None
#: Взводится выгрузкой: тикер и ожидания тулов выходят.
STOP = None
#: Ручка задачи-тикера (запущен ли).
TICKER = None
SUBSCRIPTIONS = ()
#: Модуль сжатия есть (проверено по «все модули загружены»).
COMPRESS_PRESENT = False


def reset():
    global CTX, SETTINGS, AGENTS, CACHE, RUNNING, STOP, TICKER, SUBSCRIPTIONS, COMPRESS_PRESENT
    from sync.async_floor import AsyncManualResetEvent
    from sync.collections_concurrent import ConcurrentDict
    from sync.collections_rw import ReadWriteDict
    CTX = None
    SETTINGS = None
    AGENTS = ConcurrentDict('autocompress.agents')
    CACHE = ReadWriteDict('autocompress.cache')
    RUNNING = ReadWriteDict('autocompress.running')
    STOP = AsyncManualResetEvent('autocompress.stop')
    TICKER = None
    SUBSCRIPTIONS = ()
    COMPRESS_PRESENT = False
