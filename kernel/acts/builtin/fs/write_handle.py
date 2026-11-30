# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Открытие реального файла для записи внутри тела акта. Дескриптор остаётся тем же до закрытия."""
import errno
import io
import os
import stat

from kernel.acts.errors import ActRefusedPermissionError


_UNKNOWN_NAMES = 'Запись отклонена: не удалось проверить число жёстких ссылок.'


def _open_without_truncation(path, flags):
    return os.open(path, flags & ~os.O_TRUNC, 0o666)


class _CheckedFile(io.FileIO):
    """Без буфера записи: seek, flush и освобождение талона не могут дописать ранее принятые байты."""

    def check_names(self):
        try:
            info = os.fstat(self.fileno())
        except OSError as error:
            raise ActRefusedPermissionError(errno.EACCES, _UNKNOWN_NAMES) from error
        if not stat.S_ISREG(info.st_mode):
            return False
        names = getattr(info, 'st_nlink', None)
        if not isinstance(names, int) or names < 0:
            raise ActRefusedPermissionError(errno.EACCES, _UNKNOWN_NAMES)
        if names > 1:
            raise ActRefusedPermissionError(errno.EACCES, 'Запись отклонена: у файла несколько жёстких имён. '
                                            'Для редактирования создай отдельную копию.')
        return True

    def write(self, data):
        if not self.check_names():
            return super().write(data)
        view = memoryview(data)
        offset = 0
        while True:
            count = super().write(view[offset:])
            if count is None or (not count and offset < len(view)):
                raise BlockingIOError(errno.EAGAIN, 'запись не продвинулась', offset)
            offset += count
            if offset == len(view):
                return offset
            self.check_names()

    def truncate(self, size=None):
        self.check_names()
        return super().truncate(size)


def open_file(path, mode, deny_multilink):
    if mode == 'rb' or not deny_multilink:
        return open(path, mode)
    handle = _CheckedFile(path, mode, opener=_open_without_truncation)
    try:
        regular = handle.check_names()
        if regular:
            if mode == 'wb':
                handle.truncate(0)
            return handle
        # Устройства и FIFO сохраняют обычную буферизацию open(); O_TRUNC для них не требуется.
        if '+' in mode:
            return io.BufferedRandom(handle)
        return io.BufferedWriter(handle)
    except BaseException:
        handle.close()
        raise
