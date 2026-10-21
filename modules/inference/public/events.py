# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные события инференса (арх инференса §8а; конвенция публичных событий 060): пять событий `_sync` — пара
публичных функций на каждое, `subscribe_<имя>_event_sync(обработчик) → id` / `unsubscribe_<имя>_event_sync(id) → bool`.

Шины нет: подписки — словарь слоя «id → обработчик» на каждое событие, id растёт счётчиком, поэтому порядок вызова —
порядок регистрации. Издатель — задача генерации: зовёт обработчиков синхронно, по одному, с нагрузкой-словарём.
Исключение обработчика изолируется (канон 060: WARNING, остальные получают событие, издатель не падает); событие —
уведомление, не хук: обработчик получает копию нагрузки и на ход генерации не влияет."""
import copy

from kernel.notifications import SEVERITY_WARNING
from modules.inference import state
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

BEFORE_SEND = 'before_send'
AFTER_SEND = 'after_send'
BEFORE_RECEIVE = 'before_receive'
AFTER_RECEIVE_COMPLETED = 'after_receive_completed'
AFTER_RECEIVE_INTERRUPTED = 'after_receive_interrupted'
EVENTS = (BEFORE_SEND, AFTER_SEND, BEFORE_RECEIVE, AFTER_RECEIVE_COMPLETED, AFTER_RECEIVE_INTERRUPTED)
DESCRIPTIONS = {
    BEFORE_SEND: 'после сборки запроса, до отправки провайдеру',
    AFTER_SEND: 'запрос ушёл провайдеру (поток открыт)',
    BEFORE_RECEIVE: 'пришла первая порция ответа',
    AFTER_RECEIVE_COMPLETED: 'ответ получен целиком',
    AFTER_RECEIVE_INTERRUPTED: 'поток ответа оборван',
}


class EventHub:
    """Подписки пяти событий модуля."""

    def __init__(self):
        self._handlers = {event: ConcurrentDict(f'inference-event-{event}') for event in EVENTS}
        self._ids = Atomic(0)

    def subscribe(self, event, handler):
        if not callable(handler):
            raise TypeError(f'обработчик события «{event}» — вызываемый объект, получено {type(handler).__name__}')
        subscription = self._ids.increment() + 1
        self._handlers[event].set(subscription, handler)
        return subscription

    def unsubscribe(self, event, subscription):
        found, _handler = self._handlers[event].try_remove(subscription)
        return found

    def publish(self, ctx, event, payload):
        for subscription, handler in sorted(self._handlers[event].snapshot(), key=lambda pair: pair[0]):
            try:
                handler(copy.copy(payload))
            except Exception as error:                   # канон 060: исключение подписчика изолируется
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.public_event_handler_failed',
                                         f'обработчик публичного события «{event}» (подписка {subscription}) упал: '
                                         f'{type(error).__name__}: {error}')


def publish(ctx, event, payload):
    """Издать событие подписчикам модуля (зовёт задача генерации)."""
    state.EVENTS.publish(ctx, event, payload)


def subscribe_before_send_event_sync(handler):
    return state.EVENTS.subscribe(BEFORE_SEND, handler)


def unsubscribe_before_send_event_sync(subscription):
    return state.EVENTS.unsubscribe(BEFORE_SEND, subscription)


def subscribe_after_send_event_sync(handler):
    return state.EVENTS.subscribe(AFTER_SEND, handler)


def unsubscribe_after_send_event_sync(subscription):
    return state.EVENTS.unsubscribe(AFTER_SEND, subscription)


def subscribe_before_receive_event_sync(handler):
    return state.EVENTS.subscribe(BEFORE_RECEIVE, handler)


def unsubscribe_before_receive_event_sync(subscription):
    return state.EVENTS.unsubscribe(BEFORE_RECEIVE, subscription)


def subscribe_after_receive_completed_event_sync(handler):
    return state.EVENTS.subscribe(AFTER_RECEIVE_COMPLETED, handler)


def unsubscribe_after_receive_completed_event_sync(subscription):
    return state.EVENTS.unsubscribe(AFTER_RECEIVE_COMPLETED, subscription)


def subscribe_after_receive_interrupted_event_sync(handler):
    return state.EVENTS.subscribe(AFTER_RECEIVE_INTERRUPTED, handler)


def unsubscribe_after_receive_interrupted_event_sync(subscription):
    return state.EVENTS.unsubscribe(AFTER_RECEIVE_INTERRUPTED, subscription)


def _described(function, event, subscribe):
    if subscribe:
        return (function.__name__, function,
                f'подписаться на событие инференса «{event}» ({DESCRIPTIONS[event]}); обработчик — быстрая синхронная '
                f'функция одного аргумента (словарь нагрузки); возврат — id подписки')
    return (function.__name__, function,
            f'отписаться от события инференса «{event}» по id подписки; true — подписка была и снята')


#: Публичные функции событий: (имя, делегат, описание) — регистрирует `main.py` классом «атомарно-быстрая».
FUNCTIONS = (
    _described(subscribe_before_send_event_sync, BEFORE_SEND, True),
    _described(unsubscribe_before_send_event_sync, BEFORE_SEND, False),
    _described(subscribe_after_send_event_sync, AFTER_SEND, True),
    _described(unsubscribe_after_send_event_sync, AFTER_SEND, False),
    _described(subscribe_before_receive_event_sync, BEFORE_RECEIVE, True),
    _described(unsubscribe_before_receive_event_sync, BEFORE_RECEIVE, False),
    _described(subscribe_after_receive_completed_event_sync, AFTER_RECEIVE_COMPLETED, True),
    _described(unsubscribe_after_receive_completed_event_sync, AFTER_RECEIVE_COMPLETED, False),
    _described(subscribe_after_receive_interrupted_event_sync, AFTER_RECEIVE_INTERRUPTED, True),
    _described(unsubscribe_after_receive_interrupted_event_sync, AFTER_RECEIVE_INTERRUPTED, False),
)
