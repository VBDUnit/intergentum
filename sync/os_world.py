# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мир на вызовах ОС — единственная реализация `World` в слое (белый список: вердикт архитектора по вопросу 6
второго ревью).

Кому он положен: сборке ядра до старта менеджера актов (актов ещё нет), телам встроенных актов (они и есть дверь
во внешний мир: акт, зовущий акт, ушёл бы в рекурсию), слою и его тестам. Всё остальное ядро после старта актов
берёт мир у `kernel/system_acts.py::world()`, где каждый вопрос — акт. Прямые вызовы ОС о процессах и времени
в остальных файлах слоя ловит линтер `sync_world_outside_provider`.

Один экземпляр на процесс: личность своего процесса кешируется в нём, и двум мирам ОС в одном процессе взяться
неоткуда. Примитив, уехавший в другой процесс (`pickle` при спавне), получает там этот мир (`sync/interprocess.py`).
"""
import os
import threading
import time

from sync.processes import process_inspector
from sync.world import World

_world = None
_world_guard = threading.Lock()


def os_world():
    """Мир текущего процесса на вызовах ОС: `os.getpid`, `time.monotonic`, сведения о процессах платформы."""
    global _world
    world = _world
    if world is None:
        with _world_guard:
            if _world is None:
                inspector = process_inspector()
                _world = World(pid=os.getpid, monotonic=time.monotonic, process_alive=inspector.is_alive,
                               process_start_token=inspector.start_token)
            world = _world
    return world
