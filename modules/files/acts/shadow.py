# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела затеняющих актов семейства `fs.*` и `fs.binary.*` (арх §12 «Тело акта»).

Тело — по ту сторону границы: аргументы, карантин и оригинал. Обёртка (`modules/files/router.py`) зовёт тело для
двух веток: **виртуальный том** — первый аргумент акта — адрес тома (`vdisk_address`): том из карантина → FAT32-либа
(`acts/vdisk.py`); **реальный путь** — тело отдаёт его ОРИГИНАЛУ ядра целиком (с обёрткой ядра: своп-файлы и файлы
под блоками-ссылками защищены там). Асинхронный двойник работает с томом в пуле потоков слоя: операции либы ждут
замков тома — цикл событий они не держат.

**Недостающие папки при записи** (ТЗ `TZ_files_one_door.md` §3, решение владельца 09.11). Перед аргументами акта
обёртка всегда кладёт один свой: `parents` — позиция аргумента-пути, чьи недостающие папки создать перед операцией,
либо `None`. Решает обёртка (настройка модуля `[write].create_parents` — внутренняя среда), создаёт тело: папка —
это внешний мир. На томе — либой внутри операции тома; на реальном пути — здесь, затем оригинал ядра с исходными
аргументами акта (без `parents`). Файл на месте папки — ошибка ОС с путём, как есть."""
import os

from modules.files import vdisk_address
from modules.files.acts import vdisk
from sync.base import deadline_sanity
from sync.os_world import os_world
from sync.threads import run_blocking

#: Предел шага над томом в пуле: том — в памяти, операция — миллисекунды-секунды; замок тома ждётся до своего
#: тайм-аута либы (30 с) — с запасом.
STEP_DEADLINE = 120.0


def _make_parents(path):
    """Недостающие папки реального пути файла (цепочкой); есть — ничего."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)


def real(parents, *args, original, quarantine):
    """Синхронный акт: том — либой; реальный путь — папки (если велено) и оригинал ядра с аргументами акта."""
    if args and vdisk_address.decode(args[0]) is not None:
        return vdisk.volume_fs(args[0], args, quarantine, parents)
    if parents is not None:
        _make_parents(args[parents])
    return original(*args)


async def real_async(parents, *args, original, quarantine):
    """Асинхронный двойник и потоковые тройки: том и папки — в пуле потоков; оригинал ядра — корутина."""
    if args and vdisk_address.decode(args[0]) is not None:
        return await run_blocking(vdisk.volume_fs, args[0], args, quarantine, parents,
                                  sanity=deadline_sanity(STEP_DEADLINE, os_world().monotonic))
    if parents is not None:
        await run_blocking(_make_parents, args[parents], sanity=deadline_sanity(STEP_DEADLINE, os_world().monotonic))
    return await original(*args)
