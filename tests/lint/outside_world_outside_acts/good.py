# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файл, время и окружение — актами менеджера актов; чистые строковые функции путей и типы времени — свои."""
import datetime
import os
import urllib.parse
from urllib.parse import quote


async def read_settings_async(ctx, path):
    stamp = await ctx.kernel_run_act_async('sys.time.now')
    home = await ctx.kernel_run_act_async('sys.env.get', name='HOME')
    text = await ctx.kernel_run_act_async('fs.file.read', path=os.path.join(path, 'settings.toml'))
    return text, stamp, home


def normalized(path):
    return os.path.normpath(path) if os.path.isabs(path) else None, os.sep, datetime.timedelta(seconds=1)


def address(url):
    """Разбор адреса — чистая строковая работа (`urllib.parse` разрешён, решение владельца 03.11)."""
    return urllib.parse.urlsplit(url).netloc, quote('a b')
