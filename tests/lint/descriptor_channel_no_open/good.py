# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канал читает и пишет данные ему дескрипторы и закрывает их."""
import os


class DescriptorChannel:
    def __init__(self, read_fd, write_fd):
        self._read_fd = read_fd
        self._write_fd = write_fd

    def is_open(self):
        return self._read_fd is not None

    def read(self, size):
        return os.read(self._read_fd, size)

    def write(self, data):
        return os.write(self._write_fd, data)

    def close(self):
        os.close(self._read_fd)
