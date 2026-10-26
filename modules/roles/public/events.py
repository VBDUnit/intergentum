# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичное событие модуля ролей `grants_changed` (арх ролей §8а; конвенция публичных событий 060): права активности
изменились. Пара публичных функций `subscribe_grants_changed_event_async(обработчик) → id` /
`unsubscribe_grants_changed_event_async(id) → bool`; суффикс `_async` — тип события: обработчик — корутина одного
аргумента (id активности, чьей ленты коснулось).

Шины нет: подписки — словарь слоя «id → обработчик», id растёт счётчиком, поэтому порядок вызова — порядок
регистрации. Издатель — задача модуля, одна на активность за раз: синхронный обработчик ядра (`handlers/grants.py`)
только ставит её, если для этой активности задача ещё не стоит. Задача первым делом снимает отметку «стоит» и лишь
потом зовёт подписчиков: изменение, пришедшее во время рассылки, поставит новую задачу — изменения склеиваются, но не
теряются. Исключение обработчика изолируется (канон 060: WARNING, остальные получают событие, издатель не падает);
событие — уведомление, не хук: подписчик сам спрашивает, что теперь можно."""
import inspect

from kernel.notifications import SEVERITY_WARNING
from modules.roles import state
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

EVENT = 'grants_changed'
FAILED = 'roles.public_event_handler_failed'


class EventHub:
    """Подписки события `grants_changed` и отметки «рассылка для активности уже стоит»."""

    def __init__(self):
        self._handlers = ConcurrentDict('roles-event-grants-changed')
        self._ids = Atomic(0)
        self._pending = ConcurrentDict('roles-grants-changed-pending')

    def subscribe(self, handler):
        if not inspect.iscoroutinefunction(handler):
            raise TypeError(f'обработчик события «{EVENT}» — корутина одного аргумента (id активности), получено '
                            f'{type(handler).__name__}')
        subscription = self._ids.increment() + 1
        self._handlers.set(subscription, handler)
        return subscription

    def unsubscribe(self, subscription):
        found, _handler = self._handlers.try_remove(subscription)
        return found

    def quiet(self):
        """Подписчиков нет: изменения лент некому рассылать (горячий путь обработчиков ядра — без замка)."""
        return self._handlers.is_empty_hint()

    def touch(self, ctx, activity_id):
        """Права `activity_id` изменились: рассылка задачей, если для неё ещё не стоит."""
        found, _previous = self._pending.exchange(activity_id, True)
        if not found:
            ctx.kernel_spawn_task_non_atomic(self.publish_async, ctx, activity_id, name='roles.grants_changed')

    async def publish_async(self, ctx, activity_id):
        self._pending.try_remove(activity_id)
        for subscription, handler in sorted(self._handlers.snapshot(), key=lambda pair: pair[0]):
            try:
                await handler(activity_id)
            except Exception as error:                   # канон 060: исключение подписчика изолируется
                ctx.kernel_notify_atomic(SEVERITY_WARNING, FAILED,
                                         f'обработчик публичного события «{EVENT}» (подписка {subscription}) упал: '
                                         f'{type(error).__name__}: {error}')


def subscribe_grants_changed_event_async(handler):
    return state.EVENTS.subscribe(handler)


def unsubscribe_grants_changed_event_async(subscription):
    return state.EVENTS.unsubscribe(subscription)


#: Публичные функции события: (имя, делегат, описание) — регистрирует `main.py` классом «атомарно-быстрая».
FUNCTIONS = (
    ('subscribe_grants_changed_event_async', subscribe_grants_changed_event_async,
     'подписаться на событие ролей «grants_changed» (права активности изменились: изменилось сообщение с правовой '
     'меткой в её ленте); обработчик — корутина одного аргумента (id активности); возврат — id подписки'),
    ('unsubscribe_grants_changed_event_async', unsubscribe_grants_changed_event_async,
     'отписаться от события ролей «grants_changed» по id подписки; true — подписка была и снята'),
)
