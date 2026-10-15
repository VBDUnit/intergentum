# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `environment.*` — байты внешней среды процесса (записка `design_bootstrap_and_run.md` §2.2).

Хозяин ядра даёт параметром запуска пару функций `EnvironmentIO` (точка входа — над своими stdin и stdout,
встраивающий — свою). Звать их — выход во внешний мир, поэтому только актами; акты приватные: по этим байтам ходит
канал ядра вверх с объектами самого ядра, модулю их не найти и не затенить. Тела без замыканий: пару функций ядро
кладёт в свой карантин под `ENVIRONMENT_KEY`, тело берёт её оттуда. Голые синхронные — зовутся из потоков канала.
"""
from kernel.acts.errors import ActRefusedRuntimeError, ActRefusedTypeError, ActRefusedValueError
from kernel.acts import names as act_names
from kernel.acts.builtin._shared import check_bytes
from kernel.acts.model import KIND_BARE, PRIVATE, SYNC, ActArgument

CATEGORIES = ('local',)
ENVIRONMENT_KEY = act_names.ENVIRONMENT_KEY


def _io(quarantine):
    found, environment = quarantine.try_get(ENVIRONMENT_KEY)
    if not found:
        raise ActRefusedRuntimeError('байтов внешней среды нет: хозяин ядра не дал их параметром запуска')
    return environment


def read(max_bytes, timeout, *, quarantine):
    """Порция: непустые байты не длиннее `max_bytes`; `b''` — за `timeout` данных нет; `None` — конец потока."""
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1:
        raise ActRefusedValueError(f'environment.read: max_bytes — целое ≥ 1, получено {max_bytes!r}')
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout < 0:
        raise ActRefusedValueError(f'environment.read: timeout — секунды ≥ 0, получено {timeout!r}')
    data = _io(quarantine).read(max_bytes, float(timeout))
    if data is None:
        return None
    if not isinstance(data, bytes):
        raise ActRefusedTypeError(f'environment.read: функция хозяина вернула {type(data).__name__}, ждали bytes или None')
    if len(data) > max_bytes:
        raise ActRefusedValueError(f'environment.read: функция хозяина вернула {len(data)} байт при просьбе не больше '
                         f'{max_bytes}')
    return data


def write(data, *, quarantine):
    """Записать байты целиком; собеседник закрыл поток — `BrokenPipeError`."""
    _io(quarantine).write(check_bytes(data))
    return None


def close_write(*, quarantine):
    """Закрыть сторону записи (собеседнику — конец потока), если хозяин это умеет; иначе — ничего."""
    close = _io(quarantine).close_write
    if close is not None:
        close()
    return None


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec

    def spec(name, body, description, arguments=()):
        return ActSpec(name, body, CATEGORIES, arguments, SYNC, description, KIND_BARE, PRIVATE)
    return (
        spec(act_names.ENVIRONMENT_READ_ACT_NAME, read, 'порция байт среды: байты, b\'\' (нет данных) или None (конец)',
             (ActArgument('max_bytes', kind='int'), ActArgument('timeout', kind='number'))),
        spec(act_names.ENVIRONMENT_WRITE_ACT_NAME, write, 'записать байты в среду целиком',
             (ActArgument('data', kind='bytes'),)),
        spec(act_names.ENVIRONMENT_CLOSE_WRITE_ACT_NAME, close_write, 'закрыть сторону записи среды'),
    )


ACTS = _acts
