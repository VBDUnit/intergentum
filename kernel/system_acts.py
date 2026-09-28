# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь самого ядра к системным актам `sys.*` (арх 041_builtin «sys»; 040 §1.1 порядок старта).

Время и случайность ядро узнаёт только актами — исключений для замка, оповещений, boot-лога и идентификаторов
нет. Менеджер актов в `_start()` привязывает сюда зарегистрированные акты (`bind`), в `_shutdown()` отвязывает;
до привязки времени у ядра нет: строки boot-лога идут без метки, сторожа не меряют, а обращение за
случайностью — диагностируемая ошибка. Каждый вызов здесь — полный конвейер акта (события, затенение, граница).
"""

from kernel.acts import scope as acts_scope

_acts = None


class KernelActsNotReadyError(RuntimeError):
    """Обращение ядра к системному акту до старта менеджера актов (или после его завершения)."""


class _Bound:
    __slots__ = ('monotonic', 'now', 'local', 'random', 'pid')

    def __init__(self, monotonic, now, local, random, pid):
        self.monotonic = monotonic
        self.now = now
        self.local = local
        self.random = random
        self.pid = pid


def bind(monotonic, now, local, random, pid):
    """Привязать акты (объекты `ExternalAct`) — зовёт менеджер актов в конце своего `_start()`."""
    global _acts
    _acts = _Bound(monotonic, now, local, random, pid)


def unbind():
    global _acts
    _acts = None


def is_bound():
    return _acts is not None


def _bound(what):
    acts = _acts
    if acts is None:
        raise KernelActsNotReadyError(f'{what}: менеджер актов ещё не стартовал (или ядро завершено) — '
                                      f'время и случайность ядро узнаёт только актами')
    return acts


def monotonic():
    """Монотонные секунды актом `sys.time.monotonic`."""
    with acts_scope.unrestricted_acts_scope():
        return _bound('монотонные часы').monotonic.run().value


def monotonic_or_none():
    """То же, но до привязки — `None` (сторожа, которым до старта актов мерить нечего)."""
    acts = _acts
    if acts is None:
        return None
    with acts_scope.unrestricted_acts_scope():
        return acts.monotonic.run().value


def local_time():
    """`(год, месяц, день, час, минута, секунда, микросекунда, смещение UTC)` актом `sys.time.local`."""
    with acts_scope.unrestricted_acts_scope():
        return _bound('местное время').local.run().value


def wall_clock_text():
    """`ЧЧ:ММ:СС.ммм` местного времени для строк boot-лога и оповещений."""
    _, _, _, hour, minute, second, micro, _ = local_time()
    return f'{hour:02d}:{minute:02d}:{second:02d}.{micro // 1000:03d}'


def wall_clock_text_or_dash():
    """Метка времени или прочерк до старта менеджера актов (строки boot-лога фазы сборки)."""
    return wall_clock_text() if _acts is not None else '--:--:--.---'


def local_day_time():
    """`(день, час, минута, секунда, миллисекунда)` — сегмент «ддччммссмс» идентификатора."""
    _, _, day, hour, minute, second, micro, _ = local_time()
    return day, hour, minute, second, micro // 1000


def random_bytes(count):
    """Случайные байты актом `sys.random.bytes` — зерно генератора ядра, одно обращение за жизнь процесса."""
    with acts_scope.unrestricted_acts_scope():
        return _bound('случайные байты').random.run(count).value


def pid():
    with acts_scope.unrestricted_acts_scope():
        return _bound('id процесса').pid.run().value
