# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Доставка тел снимка контейнерному ребёнку (ТЗ 1.15 §1 п.36; записка `design_snapshots_and_world_lock.md` §9.4).

У контейнера своя файловая система: путь хоста в коллекции тел «знак → байты | путь» ребёнку бесполезен. Перед
отправкой заказа (`RemoteRoom.run_async`) или горячей загрузки (`kernel_apply_snapshot_to_room_async`) коллекция
собирается заново по настройке `snapshot_container_bodies`:

- `refuse` — среди адресатов контейнер: операция не начинается (`SnapshotContainerBodiesError`);
- `inline` — файлы читаются в байты в пределах `snapshot_container_inline_chunk_bytes` (одно тело) и
  `snapshot_container_inline_total_bytes` (всего); тело сверх предела — по `snapshot_container_bodies_overflow`:
  `refuse` — отказ, `corrupt` — тело выброшено с предупреждением, ребёнку велено сделать чанк ошибочным;
- `mount` — каталог `container_bodies_dir` хоста примонтирован в контейнер (`container_command`) только на чтение
  по пути `CONTAINER_BODIES_ROOT`; пути под каталогом переписываются в пространство контейнера, байты едут как есть,
  путь вне каталога — по тому же подварианту переполнения; каталог не задан — отказ с текстом;
- `stub` — контейнерные комнаты не поднимаются: сюда не доходит (оболочка получает тело-обрыв в загрузке).

Процессному ребёнку коллекция едет как есть — диск общий. Чистые операции над путями (`os.path`) — не внешний мир;
размер и байты файла — актами `fs.file.info` / `fs.binary.read`.
"""
import dataclasses
import os

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_WARNING
from kernel.rooms.launch import CONTAINER_ROOT
from kernel.snapshots.model import (CONTAINER_BODIES_INLINE, CONTAINER_BODIES_MOUNT, CONTAINER_BODIES_REFUSE,
                                    CONTAINER_BODIES_STUB, CONTAINER_OVERFLOW_REFUSE, MISSING_BODY_CORRUPTED,
                                    SnapshotContainerBodiesError)

#: Куда каталог тел хоста примонтирован внутри контейнера — рядом с корнем системы (`CONTAINER_ROOT`), тоже только
#: на чтение; имя производится от корня, чтобы два монтирования не разошлись.
CONTAINER_BODIES_ROOT = CONTAINER_ROOT + '_bodies'


def container_bodies_dir(kernel):
    """Каталог тел хоста для режима `mount` или `None`, если режим иной либо каталог не задан."""
    settings = kernel.settings
    if settings.snapshot_container_bodies != CONTAINER_BODIES_MOUNT:
        return None
    return settings.container_bodies_dir


def _under(path, root):
    """Лежит ли файл внутри каталога — чистая проверка путей (оба абсолютные: относительный путь не знает своего
    каталога, а рабочий каталог — внешний мир)."""
    root, path = os.path.normpath(root), os.path.normpath(path)
    if not os.path.isabs(root) or not os.path.isabs(path):
        return False
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _into_container(path, root):
    relative = os.path.normpath(path)[len(os.path.normpath(root)):].lstrip(os.sep).replace(os.sep, '/')
    return f'{CONTAINER_BODIES_ROOT}/{relative}'


class _Delivery:
    """Одна сборка коллекции: политика, подвариант переполнения, учёт выброшенных тел."""

    def __init__(self, kernel):
        self._kernel = kernel
        settings = kernel.settings
        self._policy = settings.snapshot_container_bodies
        self._refuse_on_overflow = settings.snapshot_container_bodies_overflow == CONTAINER_OVERFLOW_REFUSE
        self._chunk_limit = settings.snapshot_container_inline_chunk_bytes
        self._total_limit = settings.snapshot_container_inline_total_bytes
        self._dir = settings.container_bodies_dir
        self._dropped = []

    def _overflow(self, token, reason):
        if self._refuse_on_overflow:
            raise SnapshotContainerBodiesError(f'тело {token} контейнерному ребёнку не доставить: {reason} (настройка '
                                               f'snapshot_container_bodies_overflow = {CONTAINER_OVERFLOW_REFUSE})')
        self._dropped.append(token)
        self._kernel.snapshots.notify(SEVERITY_WARNING, 'snapshots.container_body_dropped',
                                      f'тело {token} контейнерному ребёнку не доставлено: {reason}; у ребёнка чанк '
                                      f'будет ошибочным')

    async def _inline(self, bodies):
        acts = self._kernel.acts
        info = acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME))
        read = acts.kernel_get_act_atomic(act_names.async_twin(act_names.FS_BINARY_READ_ACT_NAME))
        out = {}
        total = 0
        for token, source in bodies.items():
            if isinstance(source, str):
                size = (await info.run_async(source)).value.size
            else:
                size = len(source)
            if size > self._chunk_limit:
                self._overflow(token, f'{size} байт больше предела одного тела {self._chunk_limit} '
                                      f'(snapshot_container_inline_chunk_bytes)')
                continue
            if total + size > self._total_limit:
                self._overflow(token, f'с ним тел по каналу стало бы {total + size} байт — больше предела '
                                      f'{self._total_limit} (snapshot_container_inline_total_bytes)')
                continue
            total += size
            out[token] = bytes((await read.run_async(source, 0, size)).value) if isinstance(source, str) else bytes(source)
        return out

    def _mount(self, bodies):
        if self._dir is None:
            raise SnapshotContainerBodiesError('тела контейнерному ребёнку в режиме mount: каталог тел хоста не задан '
                                               '(настройка container_bodies_dir)')
        if not os.path.isabs(self._dir):
            raise SnapshotContainerBodiesError(f'тела контейнерному ребёнку в режиме mount: каталог тел хоста {self._dir} '
                                               f'не абсолютный (настройка container_bodies_dir) — монтировать нечего')
        out = {}
        for token, source in bodies.items():
            if not isinstance(source, str):
                out[token] = bytes(source)
            elif _under(source, self._dir):
                out[token] = _into_container(source, self._dir)
            else:
                self._overflow(token, f'файл {source} лежит вне каталога тел хоста {self._dir} '
                                      f'(container_bodies_dir) — контейнеру он не виден')
        return out

    async def prepare_async(self, snapshot):
        policy = self._policy
        if policy == CONTAINER_BODIES_REFUSE:
            raise SnapshotContainerBodiesError('среди адресатов снимка — контейнерная комната, а настройка '
                                               f'snapshot_container_bodies = {CONTAINER_BODIES_REFUSE}: операция не начинается')
        if policy == CONTAINER_BODIES_STUB:
            raise SnapshotContainerBodiesError('контейнерные комнаты не поднимаются (настройка snapshot_container_bodies = '
                                               f'{CONTAINER_BODIES_STUB}): снимок контейнерному ребёнку не отправляется')
        if snapshot.bodies is None:
            return snapshot
        if policy == CONTAINER_BODIES_INLINE:
            bodies = await self._inline(snapshot.bodies)
        else:
            bodies = self._mount(snapshot.bodies)
        params = snapshot.params
        if self._dropped and params.missing_body != MISSING_BODY_CORRUPTED:
            params = dataclasses.replace(params, missing_body=MISSING_BODY_CORRUPTED)
        return dataclasses.replace(snapshot, bodies=bodies, params=params)


async def prepare_bodies_for_container_async(kernel, snapshot):
    """`ApplySnapshot` для контейнерного ребёнка: коллекция тел по настройке, остальное — то же. Выброшенные тела
    велят ребёнку делать чанк ошибочным (`LoadParams.missing_body`), иначе параметры нетронуты."""
    return await _Delivery(kernel).prepare_async(snapshot)


__all__ = ['CONTAINER_BODIES_ROOT', 'container_bodies_dir', 'prepare_bodies_for_container_async']
