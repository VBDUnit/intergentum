# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сеансы комбинаторного стенда цепочек (`test_chain_matrix`): по одному классу на мощность звена (элемент → элемент,
элемент → поток, поток → элемент, поток → поток) и роль (чанки, анализатор, генератор), синхронный и асинхронный
двойник. Тела — чистые функции над текстом из `matrix_model`: эталонная модель считает ровно то же, поэтому любое
расхождение — в исполнении цепочки, а не в эффекторе. Файл импортирует и воркер пула (сторона без ядра)."""
import os
import time

from kernel.entities.chunks import DetachedBinaryChunk, TextChunk
from kernel.multimodal import END_OF_STREAM, AsyncEffectorSession, EffectorSession
from tests.contract.kernel.multimodal_manager import matrix_model as model

TEXT = 'text/plain'
#: Бинарный вид стенда: тело — текст модели в UTF-8.
BINARY = 'test/bin'


class ColdBodyError(ValueError):
    """Синхронный сеанс получил бинарный чанк, тело которого не в памяти: синхронно его не прочитать."""


def _is_binary(chunk):
    return not isinstance(chunk, TextChunk)


def _read_sync(chunk):
    if not _is_binary(chunk):
        return chunk.text
    data = chunk.try_read_all_atomic()
    if data is None:
        raise ColdBodyError('тело бинарного чанка не в памяти: синхронный сеанс читает только то, что в памяти')
    return bytes(data).decode('utf-8')


async def _read_async(chunk):
    if not _is_binary(chunk):
        return chunk.text
    return bytes(await chunk.read_all_async()).decode('utf-8')


def _kind(value):
    """Вид элемента: бинарный, если бинарный он сам или первый чанк набора."""
    if isinstance(value, list):
        return bool(value) and _is_binary(value[0])
    return value is not None and not isinstance(value, dict) and _is_binary(value)


def _plain_sync(value):
    """Вход сеанса → значение модели: чанк → текст, набор чанков → список текстов, структура — как есть."""
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return [_read_sync(chunk) for chunk in value]
    return _read_sync(value)


async def _plain_async(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return [await _read_async(chunk) for chunk in value]
    return await _read_async(value)


def _chunk(text, binary):
    if binary:
        return DetachedBinaryChunk(text.encode('utf-8'), type_hint=BINARY)
    return TextChunk(text, type_hint=TEXT)


def _out(role, value, binary):
    """Значение модели → результат сеанса: вид выхода — вид входа (генератор отдаёт текст, анализатор — структуру)."""
    if role == model.ANALYZER:
        return value
    binary = binary and role != model.GENERATOR
    if isinstance(value, list):
        return [_chunk(text, binary) for text in value]
    return _chunk(value, binary)


class _Core:
    """Общее тело: параметры — роль, тег, число элементов потока, набор чанков на выходе."""

    def _start(self, plain, binary):
        self.input = plain
        self.binary = binary
        self.parameters = {}
        self.pending = None
        self.parts = []

    def _link(self):
        p = self.parameters
        return model.Link(p['role'], p['card'], p['tag'], p['count'], p['multi'])

    def _next(self):
        if self.pending is None:
            self.pending = list(model.produce(self._link(), self.input))
        if not self.pending:
            return END_OF_STREAM
        return _out(self.parameters['role'], self.pending.pop(0), self.binary)

    def _feed(self, plain, binary):
        self.binary = binary
        return [_out(self.parameters['role'], value, binary) for value in model.feed(self._link(), self.parts, plain)]

    def _finish(self):
        return [_out(self.parameters['role'], value, self.binary) for value in model.finish(self._link(), self.parts)]


class SyncLink(_Core, EffectorSession):
    def open(self, input=None):
        self._start(None if input is None else _plain_sync(input), _kind(input))

    def setup(self, parameters):
        self.parameters = parameters

    def next(self):
        return self._next()

    def feed(self, item):
        return self._feed(_plain_sync(item), _kind(item))

    def finish(self):
        return self._finish()


class AsyncLink(_Core, AsyncEffectorSession):
    async def open(self, input=None):
        self._start(None if input is None else await _plain_async(input), _kind(input))

    async def setup(self, parameters):
        self.parameters = parameters

    async def next(self):
        return self._next()

    async def feed(self, item):
        return self._feed(await _plain_async(item), _kind(item))

    async def finish(self):
        return self._finish()


class SyncFail(SyncLink):
    """Звено, падающее на первом элементе (проверка уборки после ошибки посреди цепочки)."""

    def next(self):
        raise ValueError("сбой звена")

    def feed(self, item):
        raise ValueError("сбой звена")


class AsyncFail(AsyncLink):
    async def next(self):
        raise ValueError("сбой звена")

    async def feed(self, item):
        raise ValueError("сбой звена")


class SyncSeek(EffectorSession):
    """Перемотка: поток `0..count-1`; `setup(start=…)` между шагами — следующий элемент с позиции `start`."""

    def open(self, input=None):
        self.count, self.position = int(input.text), 0

    def setup(self, parameters):
        if parameters.get('start') is not None:
            self.position = parameters['start']

    def next(self):
        if self.position >= self.count:
            return END_OF_STREAM
        self.position += 1
        return TextChunk(f'кадр {self.position - 1}', type_hint=TEXT)


class AsyncSeek(AsyncEffectorSession):
    async def open(self, input=None):
        self.count, self.position = int(input.text), 0

    async def setup(self, parameters):
        if parameters.get('start') is not None:
            self.position = parameters['start']

    async def next(self):
        if self.position >= self.count:
            return END_OF_STREAM
        self.position += 1
        return TextChunk(f'кадр {self.position - 1}', type_hint=TEXT)


class SyncDie(SyncLink):
    """Звено, убивающее процесс воркера (только пуловое): смерть воркера посреди цепочки."""

    def next(self):
        os._exit(17)

    def feed(self, item):
        os._exit(17)


class AsyncDie(AsyncLink):
    async def next(self):
        os._exit(17)

    async def feed(self, item):
        os._exit(17)


class SyncHang(SyncLink):
    """Звено, зависающее дольше таймаута задачи (только пуловое): воркер убивается по таймауту."""

    def next(self):
        time.sleep(3600)

    def feed(self, item):
        time.sleep(3600)


class AsyncHang(AsyncLink):
    async def next(self):
        time.sleep(3600)

    async def feed(self, item):
        time.sleep(3600)
