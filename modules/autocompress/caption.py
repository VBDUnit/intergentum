# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заполнение контекста — в шапку ноды агента в окне (решение архитектора 29.10; ключи модуля gui — навык
`modules/gui.md` §2.13): заголовок `{{original}} 97k/128k`, при неизвестном окне — `{{original}} 97k/(~128k?)`
(условное окно модуля сжатия); полоса — доля окна, целым процентом. Без окна (модуля сжатия нет) — только занятое,
полосы нет. Пишется только изменившееся: каждая запись меты — кадр интерфейсу."""
from kernel.entities.meta import AREA_GLOBAL

CAPTION_KEY = 'gui.caption_override'
PROGRESS_KEY = 'gui.caption_progress'


def _k(tokens):
    """Токены → «97k»."""
    return f'{round(tokens / 1000)}k'


def text(record):
    used = _k(record.total)
    if not record.window:
        return '{{original}} ' + used
    window = _k(record.window)
    return '{{original}} ' + used + '/' + (window if record.known else f'(~{window}?)')


def _put(meta, key, value):
    found, old = meta.try_get(AREA_GLOBAL, key)
    if not found or old != value:
        meta.set(AREA_GLOBAL, key, value)


def show(activity, record):
    meta = activity.meta
    _put(meta, CAPTION_KEY, text(record))
    if record.window:
        _put(meta, PROGRESS_KEY, round(100 * record.total / record.window))
    else:
        meta.try_delete(AREA_GLOBAL, PROGRESS_KEY)
