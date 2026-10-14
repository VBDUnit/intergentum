# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Байты внешней среды процесса над его stdin и сохранённым stdout (записка `design_bootstrap_and_run.md` §2.1) —
то, что точка входа даёт ядру параметром запуска. До-ядерный код хозяина: дескрипторы процесса знает только он;
ядро зовёт эти функции только приватными актами `environment.*`."""
import os

from kernel.channels import EnvironmentIO
from kernel.transport.pipe_wait import wait_readable


def stdio_environment(read_fd, write_fd):
    """Пара функций над дескрипторами: чтение со сроком (`b''` — данных нет, `None` — конец потока), запись целиком,
    закрытие записи — собеседнику конец потока."""

    def read(max_bytes, timeout):
        if not wait_readable(read_fd, timeout):
            return b''
        try:
            data = os.read(read_fd, max_bytes)
        except BrokenPipeError:
            return None
        return data if data else None

    def write(data):
        view = memoryview(data)
        written = 0
        while written < len(view):
            written += os.write(write_fd, view[written:])

    def close_write():
        os.close(write_fd)
    return EnvironmentIO(read=read, write=write, close_write=close_write)
