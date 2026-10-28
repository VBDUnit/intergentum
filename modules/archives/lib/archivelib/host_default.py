# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""
archivelib.host_default — дверь хоста по умолчанию на стандартной библиотеке.

Единственное место библиотеки, которое само касается файловой системы, поэтому
файл помечен как код внешней среды: он работает вне системы (тесты, обычный
Python, песочница скриптов), а в системе хозяин ставит свою дверь.
Импортируется лениво, из host.get_host(), только если хозяин не подставил свою
дверь. Состояния не держит, поэтому потокобезопасна.
"""

import io
import os


class DefaultHost:
    """Дверь на os/io для обычного Python."""

    def open_read(self, path):
        return io.open(path, "rb")

    def open_write(self, path):
        return io.open(path, "wb")

    def make_dirs(self, path):
        os.makedirs(path, exist_ok=True)

    def real_path(self, path):
        return os.path.realpath(path)

    def replace(self, src, dst):
        os.replace(src, dst)

    def remove(self, path):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass

    def is_dir(self, path):
        return os.path.isdir(path)

    def list_dir(self, path):
        return os.listdir(path)
