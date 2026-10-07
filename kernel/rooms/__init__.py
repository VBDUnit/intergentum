# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Комнаты в отдельном процессе и контейнере (030 §4.2–4.3; заход 1.14; записка `design_process_rooms.md` §4, §8).

Реестровая часть комнат — у менеджера активностей, тело-ждун локальной комнаты — у менеджера тулов; здесь — только
ветка изоляции: заказ ребёнку, тело удалённой комнаты (запуск системы самой собой, перекачка ленты-зеркала, три пути
завершения) и жнец сносимых детей. Система запускает саму себя: не через пул воркеров.
"""
from kernel.rooms.errors import RemoteRoomCrashError
from kernel.rooms.manager import KernelRoomManager

__all__ = ['KernelRoomManager', 'RemoteRoomCrashError']
