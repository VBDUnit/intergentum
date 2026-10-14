# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь самого ядра к системным актам `sys.*` (арх 041_builtin «sys»; 040 §1.1 порядок старта).

Время и случайность ядро узнаёт только актами — исключений для замка, оповещений, boot-лога и идентификаторов
нет. Менеджер актов в `_start()` привязывает сюда зарегистрированные акты (`bind`), в `_shutdown()` отвязывает;
до привязки времени у ядра нет: строки boot-лога идут без метки, сторожа не меряют, а обращение за
случайностью — диагностируемая ошибка. Каждый вызов здесь — полный конвейер акта (события, затенение, граница).

Здесь же — мир для примитивов слоя `sync/` (`world()`; вердикт архитектора по вопросу 6 второго ревью): после
старта менеджера актов межпроцессные примитивы ядро создаёт с миром, каждый вопрос которого — акт (`sys.pid`,
`sys.time.monotonic`, `sys.process.alive`, `sys.process.start_token`). Исключения — только там, где актов нет
или где акт звал бы акт: сборка ядра до старта менеджера актов и тела встроенных актов берут `sync.os_world`.
"""
#: MECHANISM: Время, случайность и процесс

import datetime

from kernel.acts import scope as acts_scope
from sync.world import World

_acts = None


class KernelActsNotReadyError(RuntimeError):
    """Обращение ядра к системному акту до старта менеджера актов (или после его завершения)."""


class _Bound:
    __slots__ = ('monotonic', 'work', 'now', 'local', 'random', 'pid', 'process_alive', 'process_start_token', 'world')

    def __init__(self, monotonic, work, now, local, random, pid, process_alive, process_start_token):
        self.monotonic = monotonic
        self.work = work
        self.now = now
        self.local = local
        self.random = random
        self.pid = pid
        self.process_alive = process_alive
        self.process_start_token = process_start_token
        #: Мир примитивов слоя на этих актах — один на привязку (личность своего процесса кешируется в нём).
        self.world = World(pid=_world_pid, monotonic=_world_monotonic, process_alive=_world_process_alive,
                           process_start_token=_world_process_start_token)


def bind(monotonic, work, now, local, random, pid, process_alive, process_start_token):
    """Привязать акты (объекты `ExternalAct`) — зовёт менеджер актов в конце своего `_start()`."""
    global _acts
    _acts = _Bound(monotonic, work, now, local, random, pid, process_alive, process_start_token)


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


def work():
    """Рабочие секунды процесса актом `sys.time.work`: монотонные без времени, проведённого на паузе мира (ТЗ 1.15з
    §2.2) — часы сроков работы мира (дедлайн цепочки эффекторов, простой аренды воркера)."""
    with acts_scope.unrestricted_acts_scope():
        return _bound('рабочие часы').work.run().value


def local_datetime():
    """Местное время как `datetime` с поясом (актом `sys.time.local`) — единственное представление времени у
    сущностей ядра (вердикт архитектора, ревизия 1.1–1.10): создание активности, старт исполнения, время события,
    оповещение, запись скоупа; идентификаторы берут свой сегмент «ддччммссмс» отсюда же."""
    with acts_scope.unrestricted_acts_scope():
        year, month, day, hour, minute, second, micro, offset = _bound('местное время').local.run().value
    zone = datetime.timezone(datetime.timedelta(seconds=offset))
    return datetime.datetime(year, month, day, hour, minute, second, micro, tzinfo=zone)


def local_datetime_or_none():
    """То же, но до привязки актов — `None` (оповещения и записи фазы сборки)."""
    return local_datetime() if _acts is not None else None


def wall_clock_text():
    """`ЧЧ:ММ:СС.ммм` местного времени — только для строк boot-лога (человеку в файл), не для хранения."""
    return local_datetime().strftime('%H:%M:%S.%f')[:-3]


def wall_clock_text_or_dash():
    """Метка времени или прочерк до старта менеджера актов (строки boot-лога фазы сборки)."""
    return wall_clock_text() if _acts is not None else '--:--:--.---'


def random_bytes(count):
    """Случайные байты актом `sys.random.bytes` — зерно генератора ядра, одно обращение за жизнь процесса."""
    with acts_scope.unrestricted_acts_scope():
        return _bound('случайные байты').random.run(count).value


def pid():
    with acts_scope.unrestricted_acts_scope():
        return _bound('id процесса').pid.run().value


def process_alive(pid):
    """Жив ли процесс `pid` — актом `sys.process.alive`."""
    with acts_scope.unrestricted_acts_scope():
        return _bound('живость процесса').process_alive.run(pid).value


def process_start_token(pid):
    """Жетон старта процесса `pid` или `None` — актом `sys.process.start_token`."""
    with acts_scope.unrestricted_acts_scope():
        return _bound('жетон старта процесса').process_start_token.run(pid).value


def world():
    """Мир для примитивов слоя `sync/`: четыре вопроса — четыре акта; до привязки актов — ошибка."""
    return _bound('мир примитивов слоя').world


# Вопросы мира — именованные функции модуля (не замыкания на привязку): мир переживает перепривязку актов
# только как объект, а отвечает всегда действующей привязкой — после `unbind()` вопрос падает диагностируемо.
def _world_pid():
    return pid()


def _world_monotonic():
    return monotonic()


def _world_process_alive(pid):
    return process_alive(pid)


def _world_process_start_token(pid):
    return process_start_token(pid)
