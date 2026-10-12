# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelLock` — процессный замок когерентности ядра (арх 040 §2; навык `kernel-lock` §2, §6).

Реентерабельный замок слоя `sync/` (`Monitor`) с уровнем иерархии 0 — внешний: все остальные замки берутся
только под ним или без него. Контекст владения — поток ОС (внутри атомарных функций нет `await`). Хранит имя
текущей атомарной операции (через `contextvars` — стек имён при вложении восстанавливается сам). API
внутренний: модулям не выдаётся; берут его декораторы `kernel/atomic.py`.

Сторож долгого удержания: внешний захват держал замок дольше порога настроек → WARNING с именем операции и
временем; единичное превышение — оповещение, не ошибка (машина могла лагнуть).

Здесь же реэкспорт декораторов, флагов и гейта — одна точка импорта для ядра.
"""
from kernel import atomic as _atomic
from kernel import system_acts
from kernel.atomic import (ATOMIC_MARKER, GATED_KINDS, LONG_ATOMIC_MARKER, AtomicPostfixError, KernelGateError,
                           OperationDeadlineError, assert_allowed_here, atomic_operation, check_deadline,
                           current_handler_name, current_operation_name, in_atomic_operation, in_sync_handler,
                           long_atomic_operation, sync_handler_scope)
from kernel.notifications import SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from sync.base import LEVEL_KERNEL_LOCK
from sync.errors import WaitExhaustedError
from sync.locks import Monitor

__all__ = [
    'KernelLock', 'ATOMIC_MARKER', 'LONG_ATOMIC_MARKER', 'GATED_KINDS', 'AtomicPostfixError', 'KernelGateError',
    'OperationDeadlineError', 'assert_allowed_here', 'atomic_operation', 'long_atomic_operation', 'check_deadline',
    'in_atomic_operation', 'in_sync_handler', 'sync_handler_scope', 'current_operation_name', 'current_handler_name',
]


class _Held:
    """`with kernel.lock.held(имя, sanity, quantum):` — захват по Правилу 3, имя операции, сторож удержания."""

    __slots__ = ('_lock', '_name', '_sanity', '_quantum', '_outermost', '_since', '_token', '_previous')

    def __init__(self, lock, name, sanity, quantum):
        self._lock = lock
        self._name = name
        self._sanity = sanity
        self._quantum = quantum
        self._outermost = False
        self._since = None
        self._token = None
        self._previous = None

    def __enter__(self):
        monitor = self._lock._monitor
        try:
            monitor.acquire(self._sanity, self._quantum if self._quantum is not None else self._lock._quantum)
        except WaitExhaustedError as error:
            # Ошибка ожидания замка ядра всегда называет операцию-держателя (навык `kernel-lock` §6).
            raise WaitExhaustedError(
                error.primitive_name, elapsed=error.elapsed, quanta=error.quanta,
                holder=f'{error.holder}, операция «{self._lock._operation}»',
                what=f'захват KernelLock операцией «{self._name}»', reason=error.reason) from error
        self._outermost = monitor.depth == 1
        self._previous = self._lock._operation
        self._lock._operation = self._name          # при вложении — внутреннее имя, восстанавливается на выходе
        self._token = _atomic._operation_name.set(self._name)
        return self

    def __exit__(self, *exc):
        try:
            if self._outermost:
                self._lock._since = None
        finally:
            _atomic._operation_name.reset(self._token)
            self._lock._operation = self._previous
            self._lock._monitor.release()
        return False

    def measure_start(self):
        """Первое чтение тиков сторожа — изнутри контекста операции (флаг `in_atomic_operation` уже взведён:
        акт тиков зовётся из-под замка по правилам атомарных актов). Только в отладочных режимах и только
        когда у ядра уже есть часы (акт привязан менеджером актов); иначе `None` — мерить нечего (арх 040 §2)."""
        if self._outermost and self._lock._measure:
            self._since = system_acts.monotonic_or_none()
            self._lock._since = self._since

    def measure_end(self):
        """Второе чтение тиков и сторож порога — ещё под замком, оповещение атомарное, вход реентерабельный."""
        if self._since is None:
            return
        held = system_acts.monotonic() - self._since
        if held > self._lock._threshold:
            self._lock._kernel.notifications.kernel_notify_atomic(
                SEVERITY_WARNING, 'kernel.lock.long_hold',
                f'операция «{self._name}» держала KernelLock {held * 1000:.1f} мс (порог '
                f'{self._lock._threshold * 1000:.0f} мс)', source='lock')


class KernelLock(KernelSubsystem):
    """Один на `Kernel`; уровень иерархии 0; имя текущей операции; сторож долгого удержания."""

    def __init__(self, kernel):
        super().__init__(kernel, 'lock')
        # Проверка этажей выключена: атомарные операции зовутся и из корутин и ждут замок ядра микросекунды
        # по Правилу 3 — как замки коллекций слоя (вердикты 1.1 и 1.3).
        self._monitor = Monitor('KernelLock', level=LEVEL_KERNEL_LOCK, floor_check=False)
        self._operation = None
        self._since = None
        self._quantum = kernel.settings.lock_quantum
        self._threshold = kernel.settings.long_hold_threshold
        self._measure = kernel.settings.guards_measure

    def _apply_config(self, changes):
        if 'debug' in changes:
            self._measure = self._kernel.settings.guards_measure

    def held(self, operation_name, sanity, quantum=None):
        """Захват по Правилу 3 (у `sanity` умолчания нет, как у всего слоя); `quantum=None` — из настроек ядра."""
        if not isinstance(operation_name, str) or not operation_name:
            raise ValueError('имя операции — непустая строка')
        if not callable(sanity):
            raise TypeError('sanity — вызываемый предикат «ждать ещё осмысленно?»')
        return _Held(self, operation_name, sanity, quantum)

    def default_sanity(self):
        """Стандартный предикат захватов ядра: «система жива и не завершается»."""
        return self._kernel.is_alive()

    def is_held_by_current_context(self):
        return self._monitor.is_held_by_current_thread()

    def current_operation(self):
        """`(имя, секунды удержания)` операции под замком сейчас (внутренняя при вложении) или `None`.

        Время — от захвата замка внешней операцией; вне отладочных режимов и до старта актов — `None`
        вместо секунд (арх 040 §2)."""
        name = self._operation
        if name is None:
            return None
        since = self._since
        return name, (system_acts.monotonic() - since if since is not None else None)

    def report_deadline_exceeded(self, name, deadline):
        self._kernel.notifications.kernel_notify_atomic(
            SEVERITY_WARNING, 'kernel.lock.deadline_exceeded',
            f'операция «{name}» класса _long_atomic превысила дедлайн {deadline} с', source='lock')

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(self._monitor.debug_snapshot())
        snapshot['operation'] = self._operation
        return snapshot
