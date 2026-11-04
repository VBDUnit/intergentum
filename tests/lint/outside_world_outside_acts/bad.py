# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Внешний мир напрямую: ни надзора, ни трассы, ни снимков — импортом, вызовом, атрибутом и потоком процесса."""
import os
import sys
import time  # НАРУШЕНИЕ
from time import monotonic  # НАРУШЕНИЕ
import pathlib  # НАРУШЕНИЕ
from os import getcwd  # НАРУШЕНИЕ
import urllib.request  # НАРУШЕНИЕ


def read_settings_non_atomic(path):
    stamp = time.time()  # НАРУШЕНИЕ
    home = os.environ.get('HOME')  # НАРУШЕНИЕ
    with open(path) as f:  # НАРУШЕНИЕ
        return f.read(), stamp, home


def peek(path):
    pid = os.getpid()  # НАРУШЕНИЕ
    exists = os.path.exists(path)  # НАРУШЕНИЕ
    sys.stderr.write('agony\n')  # НАРУШЕНИЕ
    return pid, exists, monotonic(), pathlib.Path(path), getcwd()


def holes(path):
    """Дыры, найденные ревью (ТЗ 1.15ж, пакет 4.9: X-23)."""
    import asyncio
    import builtins
    import codecs
    import datetime
    import io
    today = datetime.date.today()  # НАРУШЕНИЕ
    now = datetime.datetime.today()  # НАРУШЕНИЕ
    child = asyncio.create_subprocess_exec('ls')  # НАРУШЕНИЕ
    shell = asyncio.create_subprocess_shell('ls')  # НАРУШЕНИЕ
    link = asyncio.open_connection('host', 1992)  # НАРУШЕНИЕ
    server = asyncio.start_server(None, 'host', 905)  # НАРУШЕНИЕ
    first = io.open(path)  # НАРУШЕНИЕ
    second = codecs.open(path)  # НАРУШЕНИЕ
    third = builtins.open(path)  # НАРУШЕНИЕ
    args = sys.argv  # НАРУШЕНИЕ
    binary = sys.executable  # НАРУШЕНИЕ
    where = sys.platform  # НАРУШЕНИЕ
    kill = getattr(os, 'kill')  # НАРУШЕНИЕ
    return today, now, child, shell, link, server, first, second, third, args, binary, where, kill
