# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сеансы комбинаторного стенда цепочек (`test_chain_matrix`): по одному классу на мощность звена (элемент → элемент,
элемент → поток, поток → элемент, поток → поток) и роль (чанки, анализатор, генератор), синхронный и асинхронный
двойник. Тела — чистые функции над текстом из `matrix_model`: эталонная модель считает ровно то же, поэтому любое
расхождение — в исполнении цепочки, а не в эффекторе. Файл импортирует и воркер пула (сторона без ядра)."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import END_OF_STREAM, AsyncEffectorSession, EffectorSession
from tests.contract.kernel.multimodal_manager import matrix_model as model

TEXT = 'text/plain'


def _plain(value):
    """Вход сеанса → значение модели: чанк → текст, набор чанков → список текстов, структура — как есть."""
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return [chunk.text for chunk in value]
    return value.text


def _out(role, value):
    """Значение модели → результат сеанса: текст → чанк, список текстов → набор чанков, структура — как есть."""
    if role == model.ANALYZER:
        return value
    if isinstance(value, list):
        return [TextChunk(text, type_hint=TEXT) for text in value]
    return TextChunk(value, type_hint=TEXT)


class _Core:
    """Общее тело: параметры — роль, тег, число элементов потока, набор чанков на выходе."""

    def _start(self, input):
        self.input = None if input is None else _plain(input)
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
        return _out(self.parameters['role'], self.pending.pop(0))

    def _feed(self, item):
        return [_out(self.parameters['role'], value) for value in model.feed(self._link(), self.parts, _plain(item))]

    def _finish(self):
        return [_out(self.parameters['role'], value) for value in model.finish(self._link(), self.parts)]


class SyncLink(_Core, EffectorSession):
    def open(self, input=None):
        self._start(input)

    def setup(self, parameters):
        self.parameters = parameters

    def next(self):
        return self._next()

    def feed(self, item):
        return self._feed(item)

    def finish(self):
        return self._finish()


class AsyncLink(_Core, AsyncEffectorSession):
    async def open(self, input=None):
        self._start(input)

    async def setup(self, parameters):
        self.parameters = parameters

    async def next(self):
        return self._next()

    async def feed(self, item):
        return self._feed(item)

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
