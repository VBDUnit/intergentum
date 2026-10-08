# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки процессных комнат."""


class RemoteRoomCrashError(RuntimeError):
    """Процесс комнаты умер не штатно (030 §4.2 «крах»): текст — код выхода и хвост stderr ребёнка."""
