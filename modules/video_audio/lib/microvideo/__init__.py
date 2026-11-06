# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo — чтение видео: контейнеры MP4 / MOV / MKV / WebM / MPEG-TS / M2TS,
видео H.264 (чистый Python и необязательное ядро Rust), звук через microaudio,
текстовые субтитры. Синхронный и асинхронный API.

Внешний мир — только через дверь хоста. До первого вызова её ставит хозяин:

    import microvideo
    from microvideo.host_default import DefaultHost     # вне системы
    microvideo.set_host(DefaultHost())

    with microvideo.open("film.mp4") as s:
        frame = s.read()
"""
from .host import set_host, get_host, HostMethods, HostError, HostNotSetError  # noqa: F401
from .mv_api import *                                                          # noqa: F401,F403
from .mv_api import __all__ as _API
from . import h264dec                                                          # noqa: F401

__version__ = "1.2.2"
__all__ = list(_API) + ["set_host", "get_host", "HostMethods", "HostError",
                        "HostNotSetError", "h264dec", "__version__"]
