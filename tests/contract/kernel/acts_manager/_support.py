# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера актов: ядро с актами, «модули» кадрами контекста, тела без замыканий.

Тела актов не имеют замыканий (гейт регистрации), поэтому наблюдения из тел идут через модульные
переменные этого файла (`CALLS`, `SEEN`) — это глобалы модуля, не свободные переменные функции.
"""
import time

from kernel.action_context import ActionFrame, frame_scope
from kernel.acts import (ASYNC, KIND_ATOMIC, KIND_BARE, KIND_WRAPPED, PRIVATE, PUBLIC, SYNC, ActArgument)
from kernel.lock import atomic_operation
from kernel.subsystem import KernelSubsystem
from tests.contract.kernel.kernel_lock_and_context._support import (KernelAsyncContractCase, KernelContractCase,
                                                                     settings)

#: Счётчик вызовов тел: тела зовут `CALLS.append(имя)` — модульный глобал, не замыкание.
CALLS = []
#: Что тела увидели (аргументы, карантин) — для проверок границы и секретов.
SEEN = {}
#: Ссылка на ядро для теста «эмит из тела — ошибка»: тело достаёт ядро глобалом, а не замыканием.
KERNEL_HOLDER = []
#: Атомарные акты ядра, которые есть всегда (041_builtin, домен `sys.*`).
SYS_PID = 'sys.pid'
SYS_MONOTONIC = 'sys.time.monotonic'
SYS_NOW = 'sys.time.now'
SYS_RANDOM = 'sys.random.bytes'


def as_module(name):
    """Кадр «функция модуля»: идентичность регистратора и вызывающего берётся из контекста."""
    return frame_scope(ActionFrame(kind='module_function', module=name))


def reset_observations():
    CALLS.clear()
    SEEN.clear()
    KERNEL_HOLDER.clear()


# --- тела без замыканий ---

def echo(value):
    CALLS.append('echo')
    return value


def echo_two(first, second):
    CALLS.append('echo_two')
    return (first, second)


def constant_one():
    CALLS.append('constant_one')
    return 1


def mutate_list(items):
    CALLS.append('mutate_list')
    items.append('из тела')
    return len(items)


def same_object(pair):
    CALLS.append('same_object')
    return pair[0] is pair[1]


def is_self_cycle(node):
    CALLS.append('is_self_cycle')
    return node[0] is node


def object_id(value):
    CALLS.append('object_id')
    return id(value)


def returns_live_object():
    CALLS.append('returns_live_object')
    return object()


def keep_in_quarantine(key, items, *, quarantine):
    """Кладёт список в карантин и отдаёт его же — вызывающий получит копию."""
    CALLS.append('keep_in_quarantine')
    quarantine.set(key, items)
    return items


def read_from_quarantine(key, *, quarantine):
    CALLS.append('read_from_quarantine')
    found, value = quarantine.try_get(key)
    return list(value) if found else None


def issue_talon(payload, *, quarantine):
    CALLS.append('issue_talon')
    return quarantine.issue_talon(payload)


def redeem_talon(talon, *, quarantine):
    CALLS.append('redeem_talon')
    return quarantine.by_talon(talon)


def revoke_talon(talon, *, quarantine):
    CALLS.append('revoke_talon')
    return quarantine.revoke_talon(talon)


def see_secret(login, token):
    CALLS.append('see_secret')
    SEEN['token'] = token
    return login


def slow_body():
    CALLS.append('slow_body')
    time.sleep(0.003)      # тест области `tests`: имитация акта, который «ничего не ждёт», но ждёт
    return 1


def emit_from_body():
    CALLS.append('emit_from_body')
    from kernel.events import EventPayload
    return KERNEL_HOLDER[0].events.kernel_emit_non_atomic('test_thing_seen_non_atomic', EventPayload())


async def async_echo(value):
    CALLS.append('async_echo')
    return value


def shadow_double(value, *, original):
    CALLS.append('shadow_double')
    return original(value) * 2


def shadow_calls_twice(value, *, original):
    CALLS.append('shadow_calls_twice')
    original(value)
    return original(value)


def shadow_fixed_bytes(count):
    CALLS.append('shadow_fixed_bytes')
    return bytes([7]) * count


def secret_args():
    return (ActArgument('login'), ActArgument('token', secret=True))


class Probe(KernelSubsystem):
    """Подсистема-зонд: вызов акта из-под замка (атомарная операция) — для гейта З-10 и событий под замком."""

    def __init__(self, kernel):
        super().__init__(kernel, 'probe')

    @atomic_operation('probe.run_act')
    def run_act_atomic(self, act, *args):
        return act.run(*args)


class _ActsMixin:
    def make_acts_kernel(self, **overrides):
        from kernel.acts import KernelExternalActsManager
        from kernel.events import KernelEventManager, SCOPE_OUTSIDE_LOCK
        from kernel.kernel import Kernel
        from kernel.lock import KernelLock
        from kernel.notifications import KernelNotifications
        reset_observations()
        kernel = Kernel(settings=settings(**overrides),
                        subsystems=(('lock', KernelLock), ('acts', KernelExternalActsManager),
                                    ('notifications', KernelNotifications), ('events', KernelEventManager),
                                    ('probe', Probe)))
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        kernel.events.kernel_register_event_kind_atomic('test_thing_seen_non_atomic', 'тестовый тип',
                                                        SCOPE_OUTSIDE_LOCK)
        KERNEL_HOLDER.append(kernel)
        return kernel

    @staticmethod
    def register(kernel, name, body, *, categories=('filesystem', 'local'), arguments=(), sync=SYNC, kind=KIND_BARE,
                 visibility=PUBLIC, description='тестовый акт', wrapper=None):
        return kernel.acts.kernel_register_act_atomic(name, body, categories, arguments, sync, description,
                                                      kind=kind, visibility=visibility, wrapper=wrapper)

    def notifications(self, kernel, code=None, severity=None):
        ring = kernel.notifications.ring_snapshot()
        return tuple(n for n in ring if (code is None or n.code == code) and (severity is None or n.severity == severity))

    def assert_no_warnings(self, kernel, allowed=()):
        loud = [n for n in kernel.notifications.ring_snapshot()
                if n.severity in ('WARNING', 'ERROR', 'CRITICAL') and n.code not in allowed]
        self.assertEqual(loud, [], f'неожиданные оповещения: {[(n.code, n.payload) for n in loud]}')


class ActsContractCase(_ActsMixin, KernelContractCase):
    pass


class ActsAsyncContractCase(_ActsMixin, KernelAsyncContractCase):
    pass


__all__ = ['ActsContractCase', 'ActsAsyncContractCase', 'as_module', 'CALLS', 'SEEN', 'KERNEL_HOLDER',
           'SYS_PID', 'SYS_MONOTONIC', 'SYS_NOW', 'SYS_RANDOM', 'KIND_ATOMIC', 'KIND_BARE', 'KIND_WRAPPED',
           'SYNC', 'ASYNC', 'PUBLIC', 'PRIVATE']
