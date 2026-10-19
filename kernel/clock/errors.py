# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки грубых часов ядра."""


class ClockError(RuntimeError):
    """Общий предок ошибок подсистемы часов."""


class ClockWaitAbandonedError(ClockError):
    """Ожидание секундомера брошено по предикату актуальности (Правило 3): ядро завершено либо вызывающий сказал
    «ждать больше нечего». Это не срок и не событие — исход ожидания неизвестен вызывающему по построению."""
