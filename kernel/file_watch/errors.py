# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки наблюдателя файловой системы ядра."""


class FileWatchError(RuntimeError):
    """Общий предок ошибок подсистемы наблюдения."""


class FileWatchLimitError(FileWatchError):
    """Модуль исчерпал потолок живых наблюдателей (`fs_watch_limit`)."""


class FileWatchOwnerError(PermissionError):
    """Подписка, отписка или закрытие чужого наблюдателя: ими распоряжается только модуль-создатель (иначе чужой
    обработчик ядро вызвало бы в кадре владельца)."""
