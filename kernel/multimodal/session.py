# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сеанс эффектора — единственная форма тела (ТЗ 1.11г §1 п.2–3; записка §4.2). Сторона без ядра: файл импортируют и
процесс системы, и воркер пула; ядро здесь не поднимается.

Протокол: `open(вход)` — привязать вход; `setup(параметры)` — как обрабатывать (до первого `next` и между ними,
обобщение seek); `next()` — следующий результат или `END_OF_STREAM`; `close()`. Звено, принимающее поток: `open()` без
входа, `feed(элемент)` → список выходов (может быть пуст), `finish()` → список оставшихся (у «поток → элемент» —
список из одного результата). `invoke` = `open`, `setup`, `next`, `close` — одна итерация.

Методы сеанса — все синхронные (наследник `EffectorSession`) или все асинхронные (наследник `AsyncEffectorSession`).
Тривиальному эффектору хватает разового сеанса: переопределить один метод `process(вход, параметры)`.

Функции исполнения ниже зовут и менеджер в процессе системы, и воркер пула (по пути, задачей пула); синхронный
сеанс у них не ждёт ничего, поэтому менеджер прогоняет их и синхронно (`drive`). Конец потока через границу
процессов не ездит: функции отвечают `(есть, значение)` и списками.
"""
import inspect

__all__ = ('END_OF_STREAM', 'EffectorSession', 'AsyncEffectorSession', 'SingleShotSession', 'AsyncSingleShotSession',
           'SESSION_METHODS', 'is_async_session', 'invoke_session', 'session_open', 'session_setup', 'session_step',
           'session_feed', 'session_finish', 'session_close', 'drive', 'ChainSession')


class _EndOfStream:
    __slots__ = ()

    def __repr__(self):
        return 'END_OF_STREAM'


#: Признак конца потока результатов сеанса.
END_OF_STREAM = _EndOfStream()
#: Методы протокола сеанса.
SESSION_METHODS = ('open', 'setup', 'next', 'feed', 'finish', 'close')


class EffectorSession:
    """Синхронный сеанс эффектора; наследник переопределяет нужные методы протокола."""

    def open(self, input=None):
        self.input = input

    def setup(self, parameters):
        self.parameters = parameters

    def next(self):
        raise NotImplementedError(f'{type(self).__name__}: сеанс не отдаёт результатов (next не переопределён)')

    def feed(self, item):
        raise NotImplementedError(f'{type(self).__name__}: сеанс не принимает поток (feed не переопределён)')

    def finish(self):
        return []

    def close(self):
        pass


class AsyncEffectorSession:
    """Асинхронный сеанс эффектора: те же методы протокола, `async def`."""

    async def open(self, input=None):
        self.input = input

    async def setup(self, parameters):
        self.parameters = parameters

    async def next(self):
        raise NotImplementedError(f'{type(self).__name__}: сеанс не отдаёт результатов (next не переопределён)')

    async def feed(self, item):
        raise NotImplementedError(f'{type(self).__name__}: сеанс не принимает поток (feed не переопределён)')

    async def finish(self):
        return []

    async def close(self):
        pass


class SingleShotSession(EffectorSession):
    """Разовый синхронный сеанс: один результат `process(вход, параметры)`."""

    def open(self, input=None):
        self.input = input
        self.parameters = {}
        self._given = False

    def next(self):
        if self._given:
            return END_OF_STREAM
        self._given = True
        return self.process(self.input, self.parameters)

    def process(self, input, parameters):
        raise NotImplementedError(f'{type(self).__name__}: разовый сеанс без process')


class AsyncSingleShotSession(AsyncEffectorSession):
    """Разовый асинхронный сеанс: один результат `await process(вход, параметры)`."""

    async def open(self, input=None):
        self.input = input
        self.parameters = {}
        self._given = False

    async def next(self):
        if self._given:
            return END_OF_STREAM
        self._given = True
        return await self.process(self.input, self.parameters)

    async def process(self, input, parameters):
        raise NotImplementedError(f'{type(self).__name__}: разовый сеанс без process')


def is_async_session(session_class):
    return isinstance(session_class, type) and issubclass(session_class, AsyncEffectorSession)


async def _call(method, *args):
    result = method(*args)
    if inspect.isawaitable(result):
        result = await result
    return result


async def invoke_session(session_class, input, parameters):
    """Одна итерация нового сеанса: `(есть, результат)`."""
    session = session_class()
    await _call(session.open, input)
    try:
        await _call(session.setup, parameters)
        result = await _call(session.next)
    finally:
        await _call(session.close)
    return (False, None) if result is END_OF_STREAM else (True, result)


async def session_open(session, input, parameters):
    await _call(session.open, input)
    await _call(session.setup, parameters)


async def session_setup(session, parameters):
    await _call(session.setup, parameters)


async def session_step(session):
    result = await _call(session.next)
    return (False, None) if result is END_OF_STREAM else (True, result)


async def session_feed(session, item):
    return list(await _call(session.feed, item) or ())


async def session_finish(session):
    return list(await _call(session.finish) or ())


async def session_close(session):
    await _call(session.close)


def drive(coroutine):
    """Прогнать корутину функции исполнения для синхронного сеанса: ожиданий в ней нет — она завершается сразу.
    Если корутина всё же чего-то ждёт, сеанс не синхронный — ошибка, не тихое зависание."""
    try:
        coroutine.send(None)
    except StopIteration as stop:
        return stop.value
    coroutine.close()
    raise RuntimeError('синхронный сеанс эффектора чего-то ждёт: исполнять его синхронно нельзя')


async def _one(item):
    yield item


async def _through(session_class, parameters, output_stream, upstream):
    """Звено сегмента над потоком: «элемент → элемент» — отображение, «элемент → поток» — поток на каждый элемент."""
    async for item in upstream:
        if not output_stream:
            has, result = await invoke_session(session_class, item, parameters)
            if has:
                yield result
            continue
        session = session_class()
        await _call(session.open, item)
        try:
            await _call(session.setup, parameters)
            while True:
                result = await _call(session.next)
                if result is END_OF_STREAM:
                    break
                yield result
        finally:
            await _call(session.close)


class ChainSession(AsyncEffectorSession):
    """Объединённый сегмент цепочки на стороне воркера (ТЗ 1.11г §1 п.24; записка §5.2): сеанс над сеансами подряд
    идущих пуловых звеньев, не принимающих поток. Промежуточные результаты остаются в воркере; ленивость та же, что у
    цепочки, — следующий результат тянется по запросу. Аргументы: классы звеньев (приехали путями и стали классами),
    затем список `(параметры, отдаёт_поток)` по звеньям."""

    def __init__(self, *arguments):
        *classes, specs = arguments
        if len(classes) != len(specs) or not classes:
            raise ValueError('сегмент цепочки: по одному описанию на класс звена')
        self._links = [(session_class, parameters, output_stream)
                       for session_class, (parameters, output_stream) in zip(classes, specs)]
        self._results = None

    async def open(self, input=None):
        await self.close()
        stream = _one(input)
        for session_class, parameters, output_stream in self._links:
            stream = _through(session_class, parameters, output_stream, stream)
        self._results = stream

    async def setup(self, parameters):
        pass                                   # параметры звеньев приехали при создании сегмента

    async def next(self):
        try:
            return await self._results.__anext__()
        except StopAsyncIteration:
            return END_OF_STREAM

    async def close(self):
        results, self._results = self._results, None
        if results is not None:
            await results.aclose()
