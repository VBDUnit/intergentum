# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хранение одного кадра на диске (ТЗ 1.15 §1 п.4; записка §5.8): `SnapshotWriter` / `SnapshotReader`.

Писатель: сначала тела — для каждого отложенного тела файл `<каталог тел>/<знак>.body` (есть — пропуск; тело в
чужом файле не копируется: в кадре и так ссылка с отпечатком), читается чанком окнами (`read_async`, окно —
настройка `block_chunk_size`) и пишется тройкой `fs.binary.stream_write.*`; затем кадр одним `fs.binary.write`.
Вырожденный P — те же четыре байта файлом. Своп-файлы ядра публичными актами не читаются по построению: тело идёт
через чанк.

Читатель: байты файла → `kernel_deserialize_non_atomic` → первая запись обязана быть заголовком →
`SnapshotFrameI`/`SnapshotFrameP`; плюс словарь «знак → путь файла тела» для отложенных тел, у которых файл в
каталоге есть (материализация 1.15в берёт его как коллекцию тел). Акты зовутся от имени вызывающего.
"""
import os

from kernel.acts import names as act_names
from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.record import Record
from kernel.serialization.structural.kinds import BODY_PAYLOAD_DEFERRED, LABEL_BODY, DeferredPayload
from kernel.snapshots import records as fr
from kernel.snapshots.model import FRAME_I, FRAME_P, SnapshotError
from kernel.blocks.model import PLACEMENT_FOREIGN_FILE

#: Расширение файла тела в каталоге тел.
BODY_SUFFIX = '.body'


class SnapshotStorageError(SnapshotError):
    """Файл кадра не по форме (не блок 078, первая запись — не заголовок)."""


class SnapshotFrame:
    """Прочитанный кадр: заголовок полями (`None` у вырожденного P), записи кортежем, байты."""

    __slots__ = ('header', 'records', 'bytes')

    def __init__(self, header, records, data):
        self.header = header
        self.records = records
        self.bytes = data

    @property
    def kind(self):
        raise NotImplementedError

    @property
    def number(self):
        return self.header.number if self.header is not None else None

    @property
    def base(self):
        return self.header.base if self.header is not None else None

    def __repr__(self):
        return f'{type(self).__name__}(number={self.number}, base={self.base}, records={len(self.records)})'


class SnapshotFrameI(SnapshotFrame):
    @property
    def kind(self):
        return FRAME_I


class SnapshotFrameP(SnapshotFrame):
    @property
    def kind(self):
        return FRAME_P


def body_file(bodies_dir, token):
    return os.path.join(bodies_dir, f'{token}{BODY_SUFFIX}')


def deferred_bodies(records):
    """Нагрузки отложенных тел из записей кадра."""
    out = []
    for record in records:
        if isinstance(record, Record) and record.label == LABEL_BODY and record.fields[3] == BODY_PAYLOAD_DEFERRED:
            out.append(DeferredPayload(*record.fields[4]))
    return tuple(out)


class SnapshotWriter:
    def __init__(self, kernel):
        self._kernel = kernel
        acts = kernel.acts
        self._exists = acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_EXISTS_ACT_NAME))
        self._mkdir = acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_DIR_CREATE_ACT_NAME))
        self._write = acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_BINARY_WRITE_ACT_NAME))
        self._begin = acts.kernel_get_act_atomic(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME)
        self._next = acts.kernel_get_act_atomic(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME)
        self._finish = acts.kernel_get_act_atomic(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME)
        self._window = kernel.settings.block_chunk_size

    async def write_async(self, frame, frame_path, bodies_dir):
        """Тела в каталог (раньше кадра), затем кадр; вернуть кортеж путей записанных файлов тел."""
        written = []
        for body in frame.bodies:
            if body.location.placement == PLACEMENT_FOREIGN_FILE:
                continue
            path = body_file(bodies_dir, body.token)
            if (await self._exists.run_async(path)).value:
                continue
            if not written and not (await self._exists.run_async(bodies_dir)).value:
                await self._mkdir.run_async(bodies_dir, True)
            await self._stream(body.chunk, path)
            written.append(path)
        await self._write.run_async(frame_path, frame.bytes, True)
        return tuple(written)

    async def _stream(self, chunk, path):
        talon = (await self._begin.run_async(path, True)).value
        offset, size = 0, chunk.size
        while offset < size:
            piece = min(self._window, size - offset)
            data = await chunk.read_async(offset, piece)
            await self._next.run_async(talon, bytes(data))
            offset += piece
        await self._finish.run_async(talon)


class SnapshotReader:
    def __init__(self, kernel):
        acts = kernel.acts
        self._read = acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_BINARY_READ_ACT_NAME))
        self._exists = acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_EXISTS_ACT_NAME))

    async def read_async(self, frame_path, bodies_dir):
        """`(SnapshotFrameI | SnapshotFrameP, {знак: путь файла тела})`."""
        data = bytes((await self._read.run_async(frame_path)).value)
        if data == EMPTY_MAGIC:
            return SnapshotFrameP(None, (), data), {}
        values, offset = kernel_deserialize_non_atomic(data)
        if offset != len(data):
            raise SnapshotStorageError(f'файл кадра {frame_path}: за блоком кадра лишние {len(data) - offset} байт')
        if not values:
            raise SnapshotStorageError(f'файл кадра {frame_path}: блок без записей')
        try:
            header = fr.parse_header(values[0])
        except ValueError as error:
            raise SnapshotStorageError(f'файл кадра {frame_path}: {error}') from None
        frame_class = SnapshotFrameI if header.kind == FRAME_I else SnapshotFrameP
        found = {}
        for payload in deferred_bodies(values):
            path = body_file(bodies_dir, payload.token)
            if (await self._exists.run_async(path)).value:
                found[payload.token] = path
        return frame_class(header, tuple(values), data), found


__all__ = ['SnapshotWriter', 'SnapshotReader', 'SnapshotFrame', 'SnapshotFrameI', 'SnapshotFrameP',
           'SnapshotStorageError', 'body_file', 'deferred_bodies', 'BODY_SUFFIX']
