# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Точка входа процесса-воркера: `python -m launch.worker` (ТЗ 1.11в §2.4) — до-ядерный код: ядра в процессе нет,
циклом событий владеет эта точка входа (в `kernel/` цикла не крутит никто — инвариант встраивания, канон 070).

Первое действие — перенаправление stdout в stderr: `os.dup(1)` сохраняет пайп к родителю под протокол, `os.dup2(2, 1)`
отправляет всё, что код задач пишет «в stdout», в stderr — канал стерилен по построению. Затем цикл исполнителя.
Дескриптор протокола лежит в этом (главном) модуле — `WORKER_PROTOCOL_FD`; ядра в процессе нет.
"""
import asyncio
import os
import sys

#: Дескриптор канала протокола (сохранённый stdout); ставится первым действием `main`.
WORKER_PROTOCOL_FD = None


def main():
    global WORKER_PROTOCOL_FD
    WORKER_PROTOCOL_FD = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    from kernel.workers.executor import WorkerExecutor
    return asyncio.run(WorkerExecutor(0, WORKER_PROTOCOL_FD).main_async())


if __name__ == '__main__':
    sys.exit(main())
