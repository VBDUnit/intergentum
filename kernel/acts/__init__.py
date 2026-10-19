# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер актов внешнего взаимодействия (041): одна точка импорта модели, ошибок, менеджера.

Имена подгружаются лениво (PEP 562): пакет `kernel.acts` импортируется раньше всего остального ядра —
`kernel.atomic` берёт из `kernel.acts.builtin` поставщика времени, — и жадный импорт менеджера здесь замкнул
бы цикл `atomic → acts → events → atomic`.
"""
_MODEL = ('KIND_ATOMIC', 'KIND_BARE', 'KIND_WRAPPED', 'KINDS', 'SYNC', 'ASYNC', 'SYNCS', 'PUBLIC', 'PRIVATE',
          'VISIBILITIES', 'ARGUMENT_KINDS', 'KNOWN_CATEGORIES', 'SECRET_MASK', 'ActArgument', 'ActOutcome',
          'ActBeforePayload', 'ActAfterPayload', 'ActCancelPayload', 'ActProtocolErrorPayload', 'ActRegistryPayload',
          'ACT_RUN_BEFORE', 'ACT_RUN_AFTER', 'ATOMIC_ACT_RUN_BEFORE', 'ATOMIC_ACT_RUN_AFTER', 'ASYNC_ACT_RUN_BEFORE',
          'ASYNC_ACT_RUN_AFTER', 'ASYNC_ACT_CANCEL_BEFORE', 'ASYNC_ACT_CANCEL_AFTER', 'ACT_PROTOCOL_ERROR')
_ERRORS = ('ActRegistrationError', 'ActNotRegisteredError', 'ActProtocolError', 'ActVetoedError', 'TalonError',
           'ActNotAllowedError', 'ActBlockedError')
_ACT = ('ExternalAct', 'WrappedExternalAct')
_MANAGER = ('KernelExternalActsManager',)
_QUARANTINE = ('QuarantineStore',)
_WHERE = {**{n: 'kernel.acts.model' for n in _MODEL}, **{n: 'kernel.acts.errors' for n in _ERRORS},
          **{n: 'kernel.acts.act' for n in _ACT}, **{n: 'kernel.acts.manager' for n in _MANAGER},
          **{n: 'kernel.acts.quarantine' for n in _QUARANTINE}}

__all__ = list(_WHERE)


def __getattr__(name):
    module_name = _WHERE.get(name)
    if module_name is None:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    import importlib
    value = getattr(importlib.import_module(module_name), name)
    globals()[name] = value
    return value
