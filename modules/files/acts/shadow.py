# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела затеняющих актов семейства `fs.*` и `fs.binary.*` (арх §12 «Тело акта»).

Тело — по ту сторону границы: аргументы, карантин и оригинал. Обёртка (`modules/files/router.py`) зовёт тело для
двух веток: **виртуальный том** — первый аргумент — адрес тома (`vdisk_address`): том из карантина → FAT32-либа
(`acts/vdisk.py`); **реальный путь** — тело отдаёт его ОРИГИНАЛУ ядра целиком (с обёрткой ядра: своп-файлы и файлы
под блоками-ссылками защищены там). Асинхронный двойник работает с томом в пуле потоков слоя: операции либы ждут
замков тома — цикл событий они не держат."""
from modules.files import vdisk_address
from modules.files.acts import vdisk
from sync.base import deadline_sanity
from sync.os_world import os_world
from sync.threads import run_blocking

#: Предел шага над томом в пуле: том — в памяти, операция — миллисекунды-секунды; замок тома ждётся до своего
#: тайм-аута либы (30 с) — с запасом.
STEP_DEADLINE = 120.0


def real(*args, original, quarantine):
    """Синхронный акт: том — либой; реальный путь — оригинал ядра с теми же аргументами."""
    if args and vdisk_address.decode(args[0]) is not None:
        return vdisk.volume_fs(args[0], args, quarantine)
    return original(*args)


async def real_async(*args, original, quarantine):
    """Асинхронный двойник и потоковые тройки: том — либой в пуле; иначе оригинал ядра — корутина."""
    if args and vdisk_address.decode(args[0]) is not None:
        return await run_blocking(vdisk.volume_fs, args[0], args, quarantine,
                                  sanity=deadline_sanity(STEP_DEADLINE, os_world().monotonic))
    return await original(*args)
