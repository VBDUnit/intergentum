# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Точка входа процесса асинхронного декода: `python -m <пакет>.stream.worker_main --stream-worker`.

Исполняется в отдельном процессе ОС без системы хозяина внутри (процесс запускает дверь хоста,
HostMethods.open_worker). Касается только своих stdin/stdout и, если попросили, лимита
адресного пространства процесса (Linux/Unix RLIMIT_AS). Вся работа -- _stream_worker."""
import sys
from ..core.common import AudioError
from .process import _stream_worker, _worker_frame_read, _worker_frame_write

_WORKER_FLAG = '--stream-worker'


class _StdioConn:
    """Кадры обмена поверх stdin/stdout процесса (блокирующе: процесс занят одним делом)."""
    __slots__ = ('r', 'w')

    def __init__(self, r, w):
        self.r = r
        self.w = w

    def send(self, obj):
        _worker_frame_write(self.w.write, obj)
        self.w.flush()

    def recv(self):
        return _worker_frame_read(self._read)

    def _read(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.r.read(n - len(buf))
            if not chunk:
                raise EOFError('stream worker input closed')
            buf += chunk
        return bytes(buf)


def _apply_memory_limit(mb):
    """Стена ОС на адресное пространство процесса. Не удалось -- текст причины, иначе None."""
    try:
        import resource
    except ImportError:
        return 'process memory limit is not available on this platform'
    lim = int(mb) * 1024 * 1024
    try:
        resource.setrlimit(resource.RLIMIT_AS, (lim, lim))
    except (ValueError, OSError) as e:
        return 'process memory limit could not be set: %s' % e
    return None


def _stream_worker_main():
    conn = _StdioConn(sys.stdin.buffer, sys.stdout.buffer)
    sys.stdout = sys.stderr                     # stdout -- только кадры обмена
    try:
        codec, config, limits, on_error, snap, mem = conn.recv()
    except (EOFError, OSError, AudioError, ValueError):
        return
    if mem:
        why = _apply_memory_limit(mem)
        if why is not None:
            conn.send((False, ('UnsupportedError', why, None, None), (0, 0, 0, 0), None))
            return
    _stream_worker(conn, codec, config, limits, on_error, snap)


if __name__ == '__main__' and sys.argv[1:2] == [_WORKER_FLAG]:
    _stream_worker_main()
