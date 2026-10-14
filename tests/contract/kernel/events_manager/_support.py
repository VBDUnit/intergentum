# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера событий: ядро с событиями, «модули» кадрами контекста, критичность.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses

from kernel.events import EventPayload, SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK
from kernel.lock import atomic_operation
from kernel.subsystem import KernelSubsystem
from tests._support.frames import as_module
from tests.contract.kernel.kernel_lock_and_context._support import (KernelAsyncContractCase, KernelContractCase,
                                                                     settings)

#: Тестовые типы: под замком и вне; имена несут постфикс скоупа (арх 050 §2).
UNDER = 'test_thing_changed_atomic'
UNDER_2 = 'test_other_changed_atomic'
FREE = 'test_thing_seen_non_atomic'
FREE_2 = 'test_other_seen_non_atomic'


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Note(EventPayload):
    """Нагрузка с одним подменяемым полем `text` и одним неподменяемым `fixed`."""

    text: str = ''
    fixed: int = 0
    SUBSTITUTABLE = frozenset({'text'})


class Emitter(KernelSubsystem):
    """Подсистема-эмитент: эмит под замком из атомарной операции."""

    def __init__(self, kernel):
        super().__init__(kernel, 'emitter')

    @atomic_operation('emitter.emit')
    def emit_atomic(self, name, payload):
        return self._kernel.events.kernel_emit_atomic(name, payload)

    @atomic_operation('emitter.emit_lazy')
    def emit_lazy_atomic(self, name, factory):
        return self._kernel.events.kernel_emit_lazy_atomic(name, factory)

    @atomic_operation('emitter.free_from_lock')
    def free_from_lock_atomic(self, name, payload):
        """Нарушение для теста: неатомарный эмит из-под замка."""
        return self._kernel.events.kernel_emit_non_atomic(name, payload)


class _EventsMixin:
    critical = ()

    def make_events_kernel(self, **kwargs):
        from kernel.events import KernelEventManager
        from kernel.kernel import Kernel
        from kernel.lock import KernelLock
        from kernel.notifications import KernelNotifications
        kwargs.setdefault('settings', settings())
        from kernel.acts import KernelExternalActsManager
        kwargs.setdefault('subsystems', (('lock', KernelLock), ('acts', KernelExternalActsManager),
                                         ('notifications', KernelNotifications), ('events', KernelEventManager),
                                         ('emitter', Emitter)))
        kernel = Kernel(**kwargs)
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        critical = set(self.critical)
        kernel.events.set_owner_criticality_resolver(lambda owner: owner in critical)
        for name, scope in ((UNDER, SCOPE_UNDER_LOCK), (UNDER_2, SCOPE_UNDER_LOCK),
                            (FREE, SCOPE_OUTSIDE_LOCK), (FREE_2, SCOPE_OUTSIDE_LOCK)):
            kernel.events.kernel_register_event_kind_atomic(name, f'тестовый тип {name}', scope)
        return kernel


class EventsContractCase(_EventsMixin, KernelContractCase):
    pass


class EventsAsyncContractCase(_EventsMixin, KernelAsyncContractCase):
    pass
