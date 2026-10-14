# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Образцы сеансов для тестов двух комплектов тел эффектора (вердикт архитектора, заход 1.11г): синхронное тело
читает тело чанка попыткой и честно отказывает, если его нет в памяти; асинхронное — дочитывает из файла. Модуль
импортируется по имени и в воркере пула."""

from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.multimodal import (AsyncSingleShotSession, EffectorSession, SingleShotSession, SyncAttemptRefusedError,
                               read_all_or_refuse)
from tests._support import world

#: Сколько раз исполнялось каждое тело — по имени класса (проверка, какое тело выбрала среда).
CALLS = []


class SyncReverse(SingleShotSession):
    """Синхронное тело: тело чанка наоборот; тела нет в памяти — отказ попытки."""

    def process(self, input, parameters):
        CALLS.append(type(self).__name__)
        data = read_all_or_refuse(input)
        return DetachedBinaryChunk(bytes(data)[::-1], type_hint='test/raw')


class AsyncReverse(AsyncSingleShotSession):
    """Асинхронный двойник: дочитывает тело из файла."""

    async def process(self, input, parameters):
        CALLS.append(type(self).__name__)
        data = bytes(await input.read_all_async())
        return DetachedBinaryChunk(data[::-1], type_hint='test/raw')


class SyncSize(SingleShotSession):
    """Синхронный анализатор по шапке: тело не читает — отказать не может никогда."""

    def process(self, input, parameters):
        CALLS.append(type(self).__name__)
        return {'value': input.size}


class SyncProbe(SingleShotSession):
    """Анализатор: где исполнялся и удалась ли синхронная попытка прочитать тело целиком."""

    def process(self, input, parameters):
        return {'value': world.getpid(), 'sync_read': input.try_read_all() is not None,
                'placement': input.body_location_atomic().placement}


class SyncRawTokens(SingleShotSession):
    """Анализатор токенов `test/raw` по телу: байты / 10; тела нет в памяти — отказ попытки."""

    def process(self, input, parameters):
        return {'value': len(read_all_or_refuse(input)) // 10}


class SyncRefusingStream(EffectorSession):
    """Поток: первый элемент отдаёт, на втором честно отказывает — проверка «попытка целиком» у цепочки."""

    def open(self, input=None):
        self.given = 0

    def next(self):
        self.given += 1
        if self.given == 1:
            return DetachedBinaryChunk(b'first', type_hint='test/raw')
        raise SyncAttemptRefusedError('второй элемент синхронно не даётся')
