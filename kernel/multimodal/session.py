# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сеанс эффектора — единственная форма тела (ТЗ 1.11г §1 п.2–3; записка §4.2). Сторона без ядра: файл импортируют и
процесс системы, и воркер пула; ядро здесь не поднимается.

Протокол: `open(вход)` — привязать вход; `setup(параметры)` — как обрабатывать (до первого `next` и между ними,
обобщение seek); `next()` — следующий результат или `END_OF_STREAM`; `close()`. Звено, принимающее поток: `open()` без
входа, `feed(элемент)` → список выходов (может быть пуст), `finish()` → список оставшихся (у «поток → элемент» —
список из одного результата). `invoke` = `open`, `setup`, `next`, `close` — одна итерация.

Методы сеанса — все синхронные (наследник `EffectorSession`) или все асинхронные (наследник `AsyncEffectorSession`).
Тривиальному эффектору хватает разового сеанса: переопределить один метод `process(вход, параметры)`. У эффектора
может быть один комплект тела или оба (паспорт: `session` и `async_session`): синхронная попытка идёт синхронным
телом, асинхронный запуск — асинхронным, а без него — синхронным. Синхронное тело читает тело чанка только
попыткой (`read_all_or_refuse`): тела нет в памяти — `SyncAttemptRefusedError`, честное «не удалось».

Функции исполнения ниже зовут и менеджер в процессе системы, и воркер пула (по пути, задачей пула); синхронный
сеанс у них не ждёт ничего, поэтому менеджер прогоняет их и синхронно (`drive`). Конец потока через границу
процессов не ездит: функции отвечают `(есть, значение)` и списками.
"""
import collections
import inspect

from kernel.entities.chunks import TextChunk
from kernel.multimodal.errors import EffectorExecutionError, SyncAttemptRefusedError, cleanup_failed
from kernel.workers.executor import mark_progress

__all__ = ('END_OF_STREAM', 'EffectorSession', 'AsyncEffectorSession', 'SingleShotSession', 'AsyncSingleShotSession',
           'SESSION_METHODS', 'is_async_session', 'read_all_or_refuse', 'invoke_session', 'session_open', 'session_setup', 'session_step',
           'session_feed', 'session_finish', 'session_close', 'drive', 'ChainSession', 'SEGMENT_ITEM',
           'SEGMENT_NEED_INPUT', 'SEGMENT_END', 'segment_push', 'segment_close_input', 'segment_pull')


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


def read_all_or_refuse(chunk, limit=None):
    """Тело чанка для синхронного тела эффектора: текст — строка; бинарный — байты, если тело в памяти (в
    процессе-воркере файл читается синхронно), иначе `SyncAttemptRefusedError` — синхронная попытка не удалась."""
    if isinstance(chunk, TextChunk):
        return chunk.text
    data = chunk.try_read_all() if limit is None else chunk.try_read_all(limit)
    if data is None:
        raise SyncAttemptRefusedError(f'тело чанка {chunk.visible_name} не в памяти: синхронному телу его не прочитать '
                                      f'— нужна асинхронная попытка или асинхронное тело эффектора')
    return data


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


#: Ответы объединённого сегмента на запрос следующего результата.
SEGMENT_ITEM = 'item'
SEGMENT_NEED_INPUT = 'need_input'
SEGMENT_END = 'end'


class _Source:
    """Вход сегмента: элементы, поданные хозяином; кончились, а вход не закрыт — «нужен вход»."""

    def __init__(self):
        self.items = collections.deque()
        self.closed = False

    async def pull(self):
        if self.items:
            return SEGMENT_ITEM, self.items.popleft()
        return (SEGMENT_END, None) if self.closed else (SEGMENT_NEED_INPUT, None)

    async def close(self):
        pass


class _Stage:
    """Общее у стадий сегмента: имя звена, общий на сегмент учёт упавшего звена (первое — где родилось) и метка хода
    перед каждым шагом тела звена (`_run`): воркер умер или убит по таймауту посреди шага — пул назовёт звено по
    последней метке (вердикт 1.11г)."""

    def __init__(self, name, failure):
        self.name, self._failure = name, failure

    async def _run(self, method, *args):
        mark_progress(self.name)
        return await _call(method, *args)

    async def pull(self):
        try:
            return await self._pull()
        except Exception:
            if not self._failure:
                self._failure.append((self.name, False))
            raise


class _ItemStage(_Stage):
    """Звено «элемент → …» над потоком: на каждый входной элемент — свой сеанс; «элемент → элемент» —
    отображение (ровно один результат на элемент, как `Select`: сеанс без результата — ошибка с именем звена, не
    пропуск элемента, арх 043 §5а; ТЗ 1.15ж, пакет 1.11: MM-03 — так же, как `_single` у звеньев порознь),
    «элемент → поток» — все результаты сеанса по одному."""

    def __init__(self, name, failure, session_class, parameters, output_stream, upstream):
        super().__init__(name, failure)
        self._class, self._parameters, self._output_stream = session_class, parameters, output_stream
        self._upstream = upstream
        self._session = None

    async def _pull(self):
        while True:
            if self._session is not None:
                result = await self._run(self._session.next)
                if result is not END_OF_STREAM and self._output_stream:
                    return SEGMENT_ITEM, result
                await self._drop()
                if result is not END_OF_STREAM:
                    return SEGMENT_ITEM, result
                if not self._output_stream:
                    raise EffectorExecutionError(f'эффектор «{self.name}»: сеанс не дал ни одного результата')
            state, item = await self._upstream.pull()
            if state != SEGMENT_ITEM:
                return state, None
            session = self._class()
            await self._run(session.open, item)
            self._session = session
            await self._run(session.setup, self._parameters)

    async def _drop(self):
        session, self._session = self._session, None
        await self._run(session.close)

    async def close(self):
        if self._session is not None:
            await self._drop()


class _StreamStage(_Stage):
    """Звено, принимающее поток: один сеанс на весь входной поток; `feed` на каждый элемент, `finish` в конце;
    выходы отдаются по одному."""

    def __init__(self, name, failure, session_class, parameters, upstream):
        super().__init__(name, failure)
        self._class, self._parameters, self._upstream = session_class, parameters, upstream
        self._session = None
        self._ready = collections.deque()
        self._finished = False

    async def _pull(self):
        while True:
            if self._ready:
                return SEGMENT_ITEM, self._ready.popleft()
            if self._finished:
                return SEGMENT_END, None
            if self._session is None:
                session = self._class()
                await self._run(session.open, None)
                self._session = session
                await self._run(session.setup, self._parameters)
            state, item = await self._upstream.pull()
            if state == SEGMENT_NEED_INPUT:
                return state, None
            if state == SEGMENT_ITEM:
                self._ready.extend(await self._run(self._session.feed, item) or ())
            else:
                self._ready.extend(await self._run(self._session.finish) or ())
                self._finished = True

    async def close(self):
        session, self._session = self._session, None
        if session is not None:
            await self._run(session.close)


class _CheckedBoundary:
    def __init__(self, upstream, producer, consumer, contracts, failure):
        self.upstream = upstream
        self.producer = producer
        self.consumer = consumer
        self.contracts = contracts
        self.failure = failure

    async def pull(self):
        state, item = await self.upstream.pull()
        if state != SEGMENT_ITEM:
            return state, item
        link = self.producer
        try:
            item = self.contracts.finish_result(link, item)
            link = self.consumer
            return state, self.contracts.check_element(link, item)
        except EffectorExecutionError:
            self.failure.append((link.name, True))
            raise


class ChainSession(AsyncEffectorSession):
    """Объединённый сегмент цепочки на стороне воркера (ТЗ 1.11г §1 п.24; записка §5.2): сеанс над сеансами подряд
    идущих пуловых звеньев любой мощности. Сегмент — сам звено «поток → поток»: хозяин подаёт входные элементы
    (`segment_push`), закрывает вход (`segment_close_input`) и тянет результаты (`segment_pull`) по одному. Звенья —
    стадии, каждая тянет следующий элемент у предыдущей по запросу: промежуточные результаты остаются в воркере,
    ленивость та же, что у цепочки; звено, принимающее поток, видит весь входной поток сегмента, а не по элементу.
    Аргументы: классы звеньев (приехали путями и стали классами), затем список `(паспорт, параметры, принимает_поток,
    отдаёт_поток)` по звеньям и лимиты структур. Сегмент запоминает место отказа (`failure_site`): исключение уезжает к хозяину
    текстом, а назвать звено хозяин должен так же, как в остальных режимах."""

    def __init__(self, *arguments):
        from kernel.multimodal.contracts import ElementContracts, Passport
        *classes, specs, limits = arguments
        self._contracts = ElementContracts(lambda: limits)
        if len(classes) != len(specs) or not classes:
            raise ValueError('сегмент цепочки: по одному описанию на класс звена')
        self._links = [(session_class, Passport.unpack(data), *flags)
                       for session_class, (data, *flags) in zip(classes, specs)]
        self._source = None
        self._stages = []
        self._failure = []

    @property
    def failure_site(self):
        """Имя звена и признак ошибки контракта. Устанавливает исполнитель границы."""
        return self._failure[0] if self._failure else None

    async def open(self, input=None):
        await self.close()
        self._source = stage = _Source()
        self._stages = []
        self._failure = []
        previous = None
        for session_class, passport, parameters, input_stream, output_stream in self._links:
            name = passport.name
            if previous is not None:
                stage = _CheckedBoundary(stage, previous, passport, self._contracts, self._failure)
            previous = passport
            if input_stream:
                stage = _StreamStage(name, self._failure, session_class, parameters, stage)
            else:
                stage = _ItemStage(name, self._failure, session_class, parameters, output_stream, stage)
            self._stages.append(stage)

    async def setup(self, parameters):
        pass                                   # параметры звеньев приехали при создании сегмента

    def push(self, item):
        self._source.items.append(item)

    def close_input(self):
        self._source.closed = True

    async def pull(self):
        return await self._stages[-1].pull()

    async def close(self):
        stages, self._stages = self._stages, []
        failure = None
        for stage in reversed(stages):
            try:
                await stage.close()
            except BaseException as error:
                if failure is None:
                    failure = error
                else:
                    cleanup_failed(failure, error)
        if failure is not None:
            raise failure


async def segment_push(session, item):
    """Подать элемент сегменту и запросить следующий результат: `(состояние, значение)`."""
    session.push(item)
    return await session.pull()


async def segment_close_input(session):
    """Закрыть вход сегмента и запросить следующий результат."""
    session.close_input()
    return await session.pull()


async def segment_pull(session):
    return await session.pull()
