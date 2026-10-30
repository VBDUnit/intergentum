# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Набор точек останова (ТЗ `TZ_module_recorder` §6.4–§6.5).

Каждая включённая точка держит свои подписки — ровно на события своего вида и в своей форме; выключили или сняли —
отписка. Так подписка есть, только пока есть точка, которой она нужна, и общих структур для подписок нет.

Срабатывание — прямо в обработчике: синхронный повод ставит паузу мира в той же операции, что его породила (точно:
следующий шаг мира уже на паузе); асинхронный (дерево утверждений) — с опозданием на проверку. Пока мир на паузе и
пока вливается снимок (перемотка) — точки не проверяются. Сработавшая горит до снятия паузы (`clear_hits` по событию
ядра «пауза снята»). Точки — пульт оператора: в снимок не едут, перемотку переживают (живут в модуле)."""
from kernel.events import FORM_SYNC
from kernel.notifications import SEVERITY_WARNING
from sync.atomic import Atomic
from sync.collections_rw import ReadWriteDict

from modules.recorder import model, state
from modules.recorder.breakpoints import kinds

EMITS = ()


class Item:
    """Точка: условие, включённость, подсветка, счётчик, свои подписки."""

    def __init__(self, identifier, condition):
        self.id = identifier
        self.condition = condition
        self.enabled = False
        self.hit = False
        self.hit_time = None
        self.hits = Atomic(0)
        self.subscriptions = Atomic(())

    def value(self):
        return {'id': self.id, 'kind': self.condition.KIND, 'describe': self.condition.describe(),
                'args': self.condition.to_value(), 'enabled': self.enabled, 'hit': self.hit,
                'hit_time': self.hit_time, 'hits': self.hits.get()}

    # --- подписки -----------------------------------------------------------------------------------------------

    def subscribe(self):
        ctx = state.CTX
        made = []
        for event, form in self.condition.events():
            handler = self.on_event if form == FORM_SYNC else self.on_event_async
            made.append(ctx.kernel_subscribe_atomic(event, handler, form, 0, EMITS))
        old = self.subscriptions.exchange(tuple(made))
        _unsubscribe(old)

    def unsubscribe(self):
        _unsubscribe(self.subscriptions.exchange(()))

    # --- поводы -------------------------------------------------------------------------------------------------

    def on_event(self, payload):
        if self._quiet():
            return None
        if self.condition.check(payload):
            self.fire(payload)
        return None

    async def on_event_async(self, payload):
        if self._quiet():
            return None
        if await self.condition.check_async(payload) and not self._quiet():
            self.fire(payload)
        return None

    def _quiet(self):
        """Первая строка: точка выключена, модуль гаснет, вливается снимок, мир уже на паузе — проверять нечего."""
        ctx = state.CTX
        return (not self.enabled or ctx is None or not ctx.is_alive or ctx.kernel_is_snapshot_loading_atomic()
                or ctx.kernel_is_world_paused_atomic())

    def fire(self, payload=None):
        ctx = state.CTX
        ctx.kernel_pause_world_atomic()
        self.hit = True
        self.hits.increment()
        self.hit_time = ctx.kernel_get_coarse_time_atomic().local.isoformat(timespec='milliseconds')
        if not self.condition.on_hit():
            self.enabled = False                        # одноразовая; подписки снимет следующая правка набора
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.breakpoint_hit',
                                 {'breakpoint': self.id, 'kind': self.condition.KIND, 'event': _event_of(payload),
                                  'time': self.hit_time})
        publish()


def _event_of(payload):
    return getattr(payload, 'event', None) if payload is not None else 'time'


def _unsubscribe(subscriptions):
    ctx = state.CTX
    if ctx is None:
        return
    for subscription in subscriptions:
        ctx.kernel_unsubscribe_atomic(subscription)


class Breakpoints:
    def __init__(self):
        self.items = ReadWriteDict('recorder.breakpoints')
        self.counter = Atomic(0)

    def add(self, args, enabled=True):
        """Новая точка по параметрам вкладки → id; негодные — `BreakpointArgsError`."""
        condition = kinds.make(args)
        identifier = f'bp{self.counter.increment() + 1}'
        item = Item(identifier, condition)
        self.items.set(identifier, item)
        self.toggle(identifier, enabled)
        return identifier

    def remove(self, identifier):
        removed, item = self.items.try_remove(identifier)
        if not removed:
            return False
        item.enabled = False
        item.unsubscribe()
        publish()
        return True

    def toggle(self, identifier, enabled):
        found, item = self.items.try_get(identifier)
        if not found:
            raise KeyError(identifier)
        item.enabled = bool(enabled)
        if item.enabled:
            item.subscribe()
        else:
            item.unsubscribe()
            item.hit = False
        publish()

    def get(self, identifier):
        found, item = self.items.try_get(identifier)
        return item if found else None

    def ordered(self):
        return sorted(self.items.values_snapshot(), key=lambda item: int(item.id[2:]))

    def clear_hits(self):
        lit = [item for item in self.items.values_snapshot() if item.hit]
        for item in lit:
            item.hit = False
        if lit:
            publish()

    def tidy(self):
        """Снять подписки у выключенных сработавших одноразовых (вне замка ядра)."""
        for item in self.items.values_snapshot():
            if not item.enabled and item.subscriptions.get():
                item.unsubscribe()

    def check_time(self, now):
        for item in self.items.values_snapshot():
            if item.enabled and item.condition.timer and not item._quiet() and item.condition.check_time(now):
                item.fire()

    def close(self):
        for item in self.items.values_snapshot():
            item.enabled = False
            item.unsubscribe()


def publish():
    breakpoints = state.BREAKPOINTS
    if breakpoints is not None:
        model.set_values(**{model.BREAKPOINTS: [item.value() for item in breakpoints.ordered()]})


async def time_poll_async():
    """Опрос точек по времени — на реальных часах; заодно снимает подписки погасших одноразовых."""
    ctx = state.CTX
    period = state.SETTINGS.breakpoints.time_poll_seconds
    while state.alive():
        if await state.STOP.try_wait_for(period):
            return
        breakpoints = state.BREAKPOINTS
        if breakpoints is None:
            return
        breakpoints.tidy()
        breakpoints.check_time(ctx.kernel_get_coarse_time_atomic().local)
