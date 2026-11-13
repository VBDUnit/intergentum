# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Один многопроцессный рендер на машину (арх §3.1, §13 `[render].max_processes`; решения владельца 04–05.11 — как
декод видео, `video_audio/effectors/external_environment/video_host.py`).

Код внешней среды: работает только в воркере пула менеджера мультимодальности, где ядра нет. Замок — файл ОС, общий
для всех процессов машины; ждут его без бесконечного ожидания: попытка, сон `RENDER_LOCK_PAUSE` секунд, проверка, что
родитель (процесс системы, держащий пул) ещё жив, снова попытка. Умер процесс — ОС отпускает замок сама. Ожидание
прерывает и флаг останова сеанса (`stopped()` — отмена тула, таймаут)."""
import contextlib
import os
import sys
import tempfile
import time

RENDER_LOCK_NAME = 'fmaos-graphics3d-render.lock'
RENDER_LOCK_PAUSE = 1.0


def _try_lock(handle):
    if sys.platform == 'win32':
        import msvcrt
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _unlock(handle):
    if sys.platform == 'win32':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def render_lock(stopped=lambda: False):
    """Один многопроцессный рендер на машину: остальные ждут очереди квантами по секунде."""
    parent = os.getppid()
    with open(os.path.join(tempfile.gettempdir(), RENDER_LOCK_NAME), 'a+b') as handle:
        while not _try_lock(handle):
            if os.getppid() != parent:
                raise OSError('the system process is gone: the render is not needed any more')
            if stopped():
                raise OSError('the render was stopped while waiting for its turn')
            time.sleep(RENDER_LOCK_PAUSE)
        try:
            yield
        finally:
            _unlock(handle)
