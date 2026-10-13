# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скоуп использования тела чанка (концепт 010; вердикт архитектора, заход 1.11г).

Снаружи скоуп открывают для чанка (`chunk.hold_body_atomic()`), внутри менеджер блоков закрепляет его за
конкретным представлением тела — файлом, который есть у блока в момент открытия (своп-файл ядра или чужой файл
под блоком-ссылкой). Пока скоуп открыт, это представление не удаляется и не переписывается; температура блока
меняться может. Память скоуп не держит: массив в ОЗУ живёт, пока на него есть ссылка, — это забота сборщика.
Скоуп нужен там, где менеджер сам не видит, что телом пользуются: путь к файлу уехал в другой процесс, тело
читается по шагам. Внутри процесса чтение чанка держит файл само.

Закрывает скоуп владелец (`release()` или `with`); второе закрытие — ошибка состояния. Скоуп, закрытый сборщиком
мусора вместо владельца, менеджер закрывает сам и сообщает WARNING `blocks.hold_leaked`: файл не живёт вечно, а
утечка не молчит. Скоуп стороны без ядра — без действия: держать там некому.
"""
from kernel.blocks.errors import BlockStateError

__all__ = ['BodyHold']


class BodyHold:
    """Открытый скоуп тела: путь закреплённого файла (`None` — тело в памяти, держать нечего), расположение тела
    (`BodyLocation`) на момент открытия — той же атомарной операцией, что и закрепление, `release()`."""

    __slots__ = ('_manager', '_id', '_path', '_location', '_active', '_finalizer', '__weakref__')

    def __init__(self, manager, hold_id, path, location):
        self._manager = manager
        self._id = hold_id
        self._path = path
        self._location = location
        self._active = manager is not None
        self._finalizer = None

    @classmethod
    def inert(cls, location):
        """Скоуп без действия — у чанка стороны без ядра: та же поверхность, никакого учёта."""
        return cls(None, None, location.path, location)

    @property
    def path(self):
        return self._path

    @property
    def location(self):
        """Где лежало тело, когда скоуп открывался: у ссылки на файл `location.path == path`; тело в памяти —
        путь `None`. Кто держит скоуп, читает расположение отсюда, а не отдельным вопросом менеджеру."""
        return self._location

    @property
    def active(self):
        return self._active

    def _arm(self, finalizer):
        self._finalizer = finalizer

    def release(self):
        """Закрыть скоуп: отложенное удаление файла, если оно ждало этого скоупа, догонит такт менеджера."""
        if self._manager is None:
            return
        if not self._active:
            raise BlockStateError('скоуп тела уже закрыт')
        self._active = False
        finalizer = self._finalizer
        if finalizer is not None:
            finalizer.detach()
        self._manager.kernel_release_block_file_atomic(self._id)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()
        return False

    def __repr__(self):
        state = 'open' if self._active else ('inert' if self._manager is None else 'closed')
        return f'BodyHold({self._path!r}, {state})'
