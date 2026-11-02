# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заполнение контекста — в шапку ноды агента в окне (решение архитектора 29.10; ключи модуля gui — навык
`modules/gui.md` §2.13): заголовок `{{original}} 97k/128k`, при неизвестном окне — `{{original}} 97k/(~128k?)`
(условное окно модуля сжатия); полоса — доля окна, целым процентом. Пока ленту жмут (метка модуля сжатия
`compress.running`) — `{{original}} — Сжатие контекста… 97k/128k` на языке системы. Без окна (модуля сжатия нет) — только занятое,
полосы нет. Пишется только изменившееся: каждая запись меты — кадр интерфейсу."""
from kernel.entities.meta import AREA_GLOBAL

CAPTION_KEY = 'gui.caption_override'
PROGRESS_KEY = 'gui.caption_progress'
#: Метка модуля сжатия «ленту сейчас жмут» (реестр 120 §4): пока стоит — «Сжатие контекста…» в заголовке (решение
#: владельца 02.11; письмо сессии gui 02.11: заголовок ведёт тот, кто пишет его ключ).
RUNNING_KEY = 'compress.running'
LANGUAGE_VARIABLE = 'kernel_language'
COMPRESSING = {'ru': 'Сжатие контекста…', 'en': 'Compressing the context…'}


def _k(tokens):
    """Токены → «97k»."""
    return f'{round(tokens / 1000)}k'


def running(activity):
    """Идёт ли сжатие ленты активности — метка модуля сжатия."""
    found, value = activity.meta.try_get(AREA_GLOBAL, RUNNING_KEY)
    return found and value is True


def _compressing(ctx):
    found, language = ctx.kernel_global_try_get_atomic(LANGUAGE_VARIABLE) if ctx is not None else (False, None)
    return COMPRESSING.get(language) if found else COMPRESSING['en']


def text(record, ctx=None):
    used = _k(record.total)
    if record.window:
        window = _k(record.window)
        used += '/' + (window if record.known else f'(~{window}?)')
    if record.running:
        return '{{original}} — ' + (_compressing(ctx) or COMPRESSING['en']) + ' ' + used
    return '{{original}} ' + used


def _put(meta, key, value):
    found, old = meta.try_get(AREA_GLOBAL, key)
    if not found or old != value:
        meta.set(AREA_GLOBAL, key, value)


def show(activity, record, ctx=None):
    meta = activity.meta
    _put(meta, CAPTION_KEY, text(record, ctx))
    if record.window:
        _put(meta, PROGRESS_KEY, round(100 * record.total / record.window))
    else:
        meta.try_delete(AREA_GLOBAL, PROGRESS_KEY)
