# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичное событие палитры «Скиллы» (арх gui §8, решение архитектора 23.10 к v26.114): набор элементов изменился.
Пара `subscribe_palette_items_changed_event_atomic(обработчик)` / `unsubscribe_palette_items_changed_event_atomic(
обработчик)` — атомарно-быстрые: подписка — запись в реестр модуля, отписку зовут из синхронного `unload`. Обработчик —
синхронный, аргумент — имя палитры.

Издатель — пересканирование полок (`handlers/watch.py`): после подмены каталога, если изменился набор имён или анонсов.
Исключение обработчика изолируется (канон 060: WARNING, остальные получают событие, издатель не падает)."""
from kernel.notifications import SEVERITY_WARNING
from modules.skills import state

EVENT = 'palette_items_changed'
PALETTE = 'skills'
FAILED = 'skills.public_event_handler_failed'


def _shape(catalog):
    return tuple((entry.name, entry.description) for entry in catalog.skills) if catalog is not None else ()


def catalog_replaced(ctx, before, after):
    """Каталог подменён: набор элементов палитры изменился — подписчикам имя палитры."""
    if _shape(before) == _shape(after):
        return
    for handler in state.PALETTE_HANDLERS.snapshot():
        try:
            handler(PALETTE)
        except Exception as error:                       # канон 060: исключение подписчика изолируется
            ctx.kernel_notify_atomic(SEVERITY_WARNING, FAILED, f'обработчик публичного события «{EVENT}» упал: '
                                                               f'{type(error).__name__}: {error}')


def subscribe_palette_items_changed_event_atomic(handler):
    if not callable(handler):
        raise TypeError(f'обработчик события «{EVENT}» — функция одного аргумента (имя палитры)')
    state.PALETTE_HANDLERS.append(handler)


def unsubscribe_palette_items_changed_event_atomic(handler):
    removed, _handler = state.PALETTE_HANDLERS.remove_first_where(lambda item: item is handler)
    return removed


FUNCTIONS = (
    ('subscribe_palette_items_changed_event_atomic', subscribe_palette_items_changed_event_atomic,
     'подписаться на «набор элементов палитры «Скиллы» изменился»; обработчик — синхронная функция одного аргумента '
     '(имя палитры)'),
    ('unsubscribe_palette_items_changed_event_atomic', unsubscribe_palette_items_changed_event_atomic,
     'отписаться от «набор элементов палитры изменился» тем же обработчиком; true — подписка была и снята'),
)
