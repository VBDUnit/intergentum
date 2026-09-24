# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер событий ядра (050): одна точка импорта модели, ошибок, менеджера и объявления операций."""
from kernel.events.cascade import cascade_depth, cascade_tail, find_cascade_ring
from kernel.events.declared import (declare_event_kind, declare_operation_events, declared_event_kinds,
                                    declared_operation_events)
from kernel.events.errors import (EventCascadeError, EventKindError, EventScopeError, EventVetoedError,
                                  PayloadSubstitutionError, SubscriptionError, SubscriptionRingError)
from kernel.events.manager import KERNEL_OWNER, KernelEventManager
from kernel.events.model import (EMPTY_RESULT, FORM_ASYNC_TASK, FORM_SYNC, FORMS, SCOPE_OUTSIDE_LOCK,
                                 SCOPE_UNDER_LOCK, SCOPES, EmitResult, EventKind, EventPayload, HandlerResult,
                                 Subscription, scope_of_name)

__all__ = [
    'KernelEventManager', 'KERNEL_OWNER', 'EventKind', 'Subscription', 'EventPayload', 'HandlerResult', 'EmitResult',
    'EMPTY_RESULT', 'SCOPE_UNDER_LOCK', 'SCOPE_OUTSIDE_LOCK', 'SCOPES', 'FORM_SYNC', 'FORM_ASYNC_TASK', 'FORMS',
    'scope_of_name', 'declare_operation_events', 'declared_operation_events', 'declare_event_kind',
    'declared_event_kinds', 'cascade_depth', 'cascade_tail',
    'find_cascade_ring', 'EventKindError', 'SubscriptionError', 'SubscriptionRingError', 'EventScopeError',
    'EventCascadeError', 'EventVetoedError', 'PayloadSubstitutionError',
]
