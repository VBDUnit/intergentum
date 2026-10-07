# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки канала процесса и рассылки (ТЗ 1.14 §1 п.3–8; записка `design_process_rooms.md`)."""


class ChannelError(Exception):
    """Ошибка канала мира или рассылки."""


class StdioCaptureError(ChannelError, RuntimeError):
    """Захват канала процесса вне `init` модуля (ТЗ 1.14 §1 п.3): захват — только из `init`."""


class StdioHandleClosedError(ChannelError, RuntimeError):
    """Дверь владельца канала погашена: модуль выгружен или канал закрыт ядром."""


class ChannelOverflowError(ChannelError, RuntimeError):
    """Очередь записи канала полна: собеседник не успевает читать; сообщение не принято (не потеряно молча)."""


class BroadcastPayloadError(ChannelError, ValueError):
    """Нагрузка волны не годится: не укладывается в 078 без асинхронного чтения тел или больше потолка."""
