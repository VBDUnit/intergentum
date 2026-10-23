# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акт `fs.link.read` — цель символической ссылки (для канонизации пути, арх §8 `canonize_path`: ссылки
разворачиваются по одному компоненту с проверкой на каждом шаге). Своего акта для этого у ядра нет: `fs.file.link_info`
говорит только «это ссылка». Тело отвечает текстом цели ссылки как он записан в ссылке (относительный — от её
папки), `None` — имени нет или это не ссылка."""
import errno
import os

NAME = 'fs.link.read'


def read_link(path):
    """Цель ссылки `path` либо `None`; ошибка ОС (нет прав) — как есть, это ответ мира."""
    try:
        return os.readlink(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        if error.errno == errno.EINVAL:     # имя есть, но это не ссылка
            return None
        raise


ACTS = ((NAME, read_link, ('filesystem', 'local'), 'цель символической ссылки или None'),)
