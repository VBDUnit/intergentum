# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `sys.*` — системный пласт скрытого недетерминизма (041_builtin): время, случайность, идентичность, ресурсы.

Все акты — атомарные (ничего не ждут, спрашивают ОС/процесс из памяти), публичные, категории `system` +
`local`. Тела — обычные функции без замыканий; единственное место ядра, где `time`/`os`/`secrets` легальны.
"""
import os
import platform
import secrets
import socket
import time

from kernel.acts.model import ActArgument, KIND_ATOMIC, PUBLIC, SYNC

CLOCK_ACT_NAME = 'sys.time.monotonic'
WALL_CLOCK_ACT_NAME = 'sys.time.now'
LOCAL_TIME_ACT_NAME = 'sys.time.local'
ENTROPY_ACT_NAME = 'sys.random.bytes'
PID_ACT_NAME = 'sys.pid'
CATEGORIES = ('system', 'local')


def time_now():
    """Секунды эпохи по стенным часам (float)."""
    return time.time()


def time_monotonic():
    """Монотонные секунды процесса — дедлайны, сторожа, длительности."""
    return time.monotonic()


def time_local():
    """Местное время кортежем `(год, месяц, день, час, минута, секунда, микросекунда, смещение UTC в секундах)`."""
    now = time.time()
    local = time.localtime(now)
    return (local.tm_year, local.tm_mon, local.tm_mday, local.tm_hour, local.tm_min, local.tm_sec,
            int((now - int(now)) * 1_000_000), local.tm_gmtoff)


def random_bytes(count):
    """`count` криптографически случайных байт."""
    if not isinstance(count, int) or count < 0:
        raise ValueError(f'sys.random.bytes: число байт — целое ≥ 0, получено {count!r}')
    return secrets.token_bytes(count)


def pid():
    return os.getpid()


def hostname():
    return socket.gethostname()


def env_get(name):
    """Значение переменной окружения или `None`."""
    return os.environ.get(name)


def cpu_count():
    return os.cpu_count() or 1


def platform_info():
    """`(система, релиз, машина, версия python)`."""
    return (platform.system(), platform.release(), platform.machine(), platform.python_version())


def _spec(name, body, description, arguments=()):
    from kernel.acts.builtin.providers import ActSpec
    return ActSpec(name, body, CATEGORIES, arguments, SYNC, description, KIND_ATOMIC, PUBLIC)


def _acts():
    return (
        _spec(WALL_CLOCK_ACT_NAME, time_now, 'секунды эпохи по стенным часам'),
        _spec(CLOCK_ACT_NAME, time_monotonic, 'монотонные секунды процесса'),
        _spec(LOCAL_TIME_ACT_NAME, time_local, 'местное время кортежем'),
        _spec(ENTROPY_ACT_NAME, random_bytes, 'случайные байты', (ActArgument('count', kind='int'),)),
        _spec(PID_ACT_NAME, pid, 'идентификатор процесса'),
        _spec('sys.hostname', hostname, 'имя хоста'),
        _spec('sys.env.get', env_get, 'переменная окружения или None', (ActArgument('name', kind='str'),)),
        _spec('sys.cpu_count', cpu_count, 'число процессоров'),
        _spec('sys.platform', platform_info, 'система, релиз, машина, версия python'),
    )


#: Паспорта актов домена — функция, а не константа: `ActSpec` живёт в `providers`, который импортирует нас.
ACTS = _acts
