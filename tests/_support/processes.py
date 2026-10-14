# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Процессы в тестах: жив ли процесс — актом ядра, а без ядра — поставщиком мира слоя `sync/`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.acts import names
from tests._support.frames import as_module

__all__ = ('process_alive',)


def process_alive(pid, *, kernel=None, module='tester'):
    """Жив ли процесс `pid` (зомби — мёртв).

    С ядром — акт `sys.process.alive` под идентичностью `module` (внешний мир — актами). Без ядра (оснастка стенда
    до сборки ядра: уборка наборов прошлых прогонов) — `os_world()` слоя `sync/`, единственная реализация ответа
    ОС в системе; своих `os.kill(pid, 0)` и чтений `/proc` в тестах нет.
    """
    if kernel is None:
        from sync.os_world import os_world
        return bool(os_world().process_alive(pid))
    with as_module(module):
        return bool(kernel.acts.kernel_get_act_atomic(names.PROCESS_ALIVE_ACT_NAME).run(pid).value)
