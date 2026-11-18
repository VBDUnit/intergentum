# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Вернуться сюда» — перемотка настоящего мира на кадр записи (ТЗ `TZ_recorder_return_here_18_11`).

Материализация I/P-цепочки → пауза → финализация текущей записи → замещение мира. Запись-источник сохраняется.
Состояние рекордера из кадра не берётся. Вызывающий держит `state.OPERATIONS`."""
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO
from kernel.serialization import SerializationError
from kernel.snapshots import SnapshotError
from kernel.snapshots.settings import LoadParams

from modules.recorder import playback, recording, state, storage


class SeekError(RuntimeError):
    """Перемотка не удалась — текст окну; мир не тронут, если упала материализация."""


async def return_here(name, position):
    """Вернуть запись, позицию и время кадра. Поле `dropped` сохранено для совместимости."""
    ctx = state.CTX
    index = playback.index_of(name)
    if index is None:
        raise SeekError(f'записи {name!r} нет')
    entries = index.snapshot()
    if not 0 <= position < len(entries):
        raise SeekError(f'позиции {position} в записи {name} нет (кадров {len(entries)})')
    start = index.group(position)
    if start is None:
        raise SeekError(f'в записи {name} перед позицией {position} нет полного кадра')
    phase = 'чтение кадров записи'
    try:
        chain = await storage.chain_bytes(index, entries[start:position + 1])
        bodies = await storage.bodies_map(index)
        materialized = await ctx.kernel_materialize_snapshot_async(chain[0], tuple(chain[1:]), bodies)
        ctx.kernel_pause_world_atomic()
        phase = 'завершение текущей записи'
        await recording.stop(require_finalized=True)
        phase = 'загрузка снимка мира'
        ctx.kernel_set_snapshot_long_atomic(materialized, LoadParams())
    except (SnapshotError, SerializationError, OSError, recording.FinalizationError) as error:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'recorder.seek_failed',
                                 {'recording': name, 'position': position, 'phase': phase, 'reason': str(error)})
        raise SeekError(f'Перемотка прервана ({phase}): {error}') from error
    summary = {'recording': name, 'position': position, 'time': entries[position].time, 'dropped': 0}
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'recorder.seek_performed', summary)
    return summary
