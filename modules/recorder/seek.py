# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Вернуться сюда» — перемотка настоящего мира на кадр записи (ТЗ `TZ_module_recorder` §5).

Пауза → стоп записи → опорная группа позиции (I и P до неё, пропуски — пустышками) → материализация (мир не тронут при
отказе) → обрезка будущего записи (решение архитектора: первая версия стирает) → вливание замещением. Мир остаётся на
паузе. Окна, смотревшие эту запись, на следующем запросе кадров получают `gone` (поколение записи сдвинуто).
Состояние рекордера из кадра не берётся (`restore_state` пуст): точки, записи и окна — текущие. Вызывающий держит
`state.OPERATIONS`."""
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO
from kernel.snapshots import SnapshotError
from kernel.snapshots.settings import LoadParams

from modules.recorder import model, playback, recording, state, storage


class SeekError(RuntimeError):
    """Перемотка не удалась — текст окну; мир не тронут, если упала материализация."""


async def return_here(name, position):
    """→ сводка: запись, позиция, время кадра, сколько кадров стёрто."""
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
    ctx.kernel_pause_world_atomic()
    await recording.stop()
    try:
        chain = await storage.chain_bytes(index, entries[start:position + 1])
        bodies = await storage.bodies_map(index)
        materialized = await ctx.kernel_materialize_snapshot_async(chain[0], tuple(chain[1:]), bodies)
    except (SnapshotError, OSError) as error:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'recorder.seek_failed',
                                 {'recording': name, 'position': position, 'reason': str(error)})
        raise SeekError(f'кадры записи не загрузились: {error}') from error
    dropped = await storage.truncate_after(index, position)
    playback.forget_recording(name)
    ctx.kernel_set_snapshot_long_atomic(materialized, LoadParams())
    summary = {'recording': name, 'position': position, 'time': entries[position].time, 'dropped': dropped}
    model.set_values(**{model.RECORDINGS: recording.recordings_value()})
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'recorder.seek_performed', summary)
    return summary
