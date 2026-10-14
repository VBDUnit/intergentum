# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Удержание «не завершай Run» (записка `design_bootstrap_and_run.md` §2.4): скоуп, пока открыт который исчезновение
главной корневой комнаты Run ядра не заканчивает. Открывает `kernel_hold_run_atomic`, закрывает `release()` или
выход из `with` — идемпотентно; закрытие — атомарная операция менеджера активностей под замком ядра (решение «конец
Run» и смена главной комнаты — в одной критической секции)."""
from sync.atomic import Atomic


class RunHold:
    __slots__ = ('_release', 'hold_id', 'reason', '_released')

    def __init__(self, release, hold_id, reason):
        self._release = release
        self.hold_id = hold_id
        self.reason = reason
        self._released = Atomic(0)

    @property
    def released(self):
        return bool(self._released.get())

    def release(self):
        """Закрыть удержание; повторный вызов — ничего."""
        if self._released.compare_exchange(0, 1) == 0:
            self._release(self.hold_id)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()
        return False

    def __repr__(self):
        return f'RunHold(#{self.hold_id}, {self.reason!r}, released={self.released})'
