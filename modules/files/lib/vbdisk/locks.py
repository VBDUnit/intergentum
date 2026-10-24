# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Библиотечная сторона замков диска (сами замки — в двери хоста, host.make_rw_lock).

DiskLock оборачивает замок двери:
  - таймаут всегда конечный (из DiskConfig.lock_timeout / ручки диска);
    TimeoutError двери -> LockError с понятным текстом;
  - errors.PreviousWriterDied от двери: том помечается «pending» во всех процессах
    (флаг в control-области) и исключение уходит выше — там, где операция уже
    отпустила все свои замки, VirtualDisk проверяет том и поднимает VolumeSuspect;
  - после успешного захвата — проверка состояния тома: удалённый владельцем диск ->
    VolumeGone (всегда); «pending»/«damaged» блокируют операции (VolumeSuspect),
    пока хозяин не проверит/не подтвердит том (кроме захватов с check=False).

Порядок захвата (Фаза B) — «полоса -> метаданные», метаданные всегда внутренний
замок; заморозка для среза берёт полосы по возрастанию индекса, затем метаданные.
"""

from contextlib import contextmanager

from .config import check_timeout
from .errors import LockError, PreviousWriterDied


class DiskLock:
    def __init__(self, raw, name, timeout, on_dead_writer, on_acquired):
        self._raw = raw                    # объект замка двери
        self.name = name                   # имя для сообщений
        self._timeout = timeout            # конечный, сек
        self._on_dead = on_dead_writer     # callback(name): пометить том pending
        self._on_acq = on_acquired         # callback(check): диск не удалён (всегда);
                                           # при check — том не «подозрительный»

    def _t(self, timeout):
        return self._timeout if timeout is None else check_timeout(timeout)

    def _timed_out(self, kind, t):
        return LockError("timed out after %.3fs waiting for %s lock %r"
                         % (t, kind, self.name))

    def acquire_read(self, check=True, timeout=None):
        t = self._t(timeout)
        try:
            self._raw.acquire_read(t)
        except TimeoutError:
            raise self._timed_out("read", t) from None
        except PreviousWriterDied:
            self._on_dead(self.name)
            raise
        try:
            self._on_acq(check)
        except BaseException:
            self._raw.release_read()
            raise

    def release_read(self):
        self._raw.release_read()

    def acquire_write(self, check=True, timeout=None):
        t = self._t(timeout)
        try:
            self._raw.acquire_write(t)
        except TimeoutError:
            raise self._timed_out("write", t) from None
        except PreviousWriterDied:
            self._on_dead(self.name)
            raise
        try:
            self._on_acq(check)
        except BaseException:
            self._raw.release_write()
            raise

    def release_write(self):
        self._raw.release_write()

    def close(self):
        fn = getattr(self._raw, "close", None)
        if fn is not None:
            fn()

    @contextmanager
    def read(self, check=True, timeout=None):
        self.acquire_read(check, timeout)
        try:
            yield
        finally:
            self.release_read()

    @contextmanager
    def write(self, check=True, timeout=None):
        self.acquire_write(check, timeout)
        try:
            yield
        finally:
            self.release_write()


@contextmanager
def freeze(stripes, meta, check=True, timeout=None):
    """Эксклюзивно заморозить диск целиком: все полосы данных (по возрастанию
    индекса), затем метаданные. При сбое на середине — отпустить уже взятое."""
    held = []
    try:
        for st in stripes:
            st.acquire_write(False, timeout)
            held.append(st)
        meta.acquire_write(check, timeout)
    except BaseException:
        for st in reversed(held):
            st.release_write()
        raise
    try:
        yield
    finally:
        meta.release_write()
        for st in reversed(held):
            st.release_write()
