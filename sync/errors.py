# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки слоя примитивов — диагностируемые, никогда молчаливые (`general-coding` §4.6; арх 006 §6).

Слой ядра не знает: оповещений у него нет, только исключения. По тексту любой ошибки должно быть
понятно, ЧТО и ГДЕ, без чтения кода: имя примитива, время, кванты, держатель.
"""


class SyncError(Exception):
    """Корень ошибок слоя."""


class WaitExhaustedError(SyncError):
    """Ожидание исчерпано: `sanity` ответил «ждать больше нечего» (Правило 3, арх 006 §2).

    Поля: `primitive_name`, `elapsed` (секунды суммарно), `quanta` (число квантов), `holder`
    (описание держателя или `None`), `reason` (почему ожидание кончилось).
    """

    def __init__(self, primitive_name, *, elapsed, quanta, holder, what='захват', reason=None):
        self.primitive_name = primitive_name
        self.elapsed = elapsed
        self.quanta = quanta
        self.holder = holder
        self.what = what
        self.reason = reason or 'sanity ответил «ждать больше нечего»'
        holder_text = f'держит: {holder}' if holder else 'держатель не известен'
        super().__init__(
            f'{what} «{primitive_name}» не состоялся: {self.reason}; ждали {elapsed:.3f} с, '
            f'квантов: {quanta}; {holder_text}')


class DeadHolderError(WaitExhaustedError):
    """Межпроцессный держатель мёртв: heartbeat указывает на несуществующий pid (арх 006 §3)."""


class LockHierarchyError(SyncError):
    """Нарушение иерархии захвата: взят замок уровня ниже уже удерживаемого (навык §6; арх 040 §2)."""


class DeadlockCycleError(SyncError):
    """Граф ожидания замкнулся в цикл — дедлок (арх 006 §6 «граф „кто кого ждёт“»)."""

    def __init__(self, cycle):
        self.cycle = tuple(cycle)
        chain = ' → '.join(f'{thread} ждёт «{primitive}»' for thread, primitive in self.cycle)
        super().__init__(f'дедлок: цикл ожидания {chain} → {self.cycle[0][0]}')


class FloorViolationError(SyncError):
    """Железное правило этажей: блокирующее ожидание поточного примитива в потоке event loop (арх 006 §3)."""


class LockUpgradeError(SyncError):
    """Попытка upgrade read→write у `ReadWriteLock` — дедлок-ловушка, запрещена (арх 006 §3)."""


class SemaphoreOverflowError(SyncError, ValueError):
    """`Semaphore.release` сверх начального счётчика — баг парности (арх 006 §3: bounded)."""


class LockLostError(SyncError):
    """Замок отобран у живого держателя: его признали мёртвым по протухшему heartbeat (арх 040 §5.1), пока он
    держал, — всё, что он сделал под замком после этого, могло пересечься со следующим держателем."""


class PoolClosedError(SyncError):
    """Пул объектов закрыт: новые выдачи отвергаются, ожидавшие выдачи будятся этой ошибкой (`AsyncObjectPool`)."""
