# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнение эффектора (арх 043 §4; ТЗ 1.11г §1 п.2–9, §2.4; записка §4.2).

На входе: эффектор жив и не удаляется — проверка и прибавление счётчика одним действием над атомарной ячейкой
(у менеджера); кадр контекста «эффектор»; проверка входа (типы чанков — по подсказке, без неё — умолчания; вход
генератора — по схеме лояльно) и параметров (по схеме, лишние — ошибка). Место — в процессе системы или в пуле
(`execution` эффектора и `preferred_execution` вызывающего; желание против `only` — игнор с оповещением INFO).
На выходе: результат сверяется с паспортом (структура анализатора — строго по правилам и схеме; типы выходных чанков),
бинарный чанк стороны без ядра из тела в процессе становится чанком ядра (из воркера это делает пул).

В процессе системы синхронный сеанс зовётся напрямую (синхронный — значит быстрый, по контракту автора эффектора),
асинхронный — `await`. В пуле разовый вызов — одна задача (`invoke_session` по пути, класс едет путём); сеанс —
аренда воркера и удалённый объект. Отказы пула (исключение в теле, смерть воркера, таймаут) — `EffectorExecutionError`
с текстом из воркера; повтора в процессе нет никогда.
"""
from kernel.action_context import FRAME_EFFECTOR, ActionFrame, current_module, frame_scope
from kernel.entities.chunks import BinaryChunk, Chunk, DetachedBinaryChunk, TextChunk
from kernel.lib.type_hints import OCTET_STREAM, TEXT_PLAIN
from kernel.multimodal.effectors import (EXECUTION_BOTH, EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY,
                                         KIND_ANALYZER, KIND_GENERATOR, PREFER_IN_PROCESS, PREFER_POOL, PREFERENCES,
                                         ExternalClass)
from kernel.multimodal.errors import EffectorExecutionError, EffectorRouteError, StructureError
from kernel.multimodal.router import route_key
from kernel.multimodal.schema import check_structure
from kernel.multimodal.session import (drive, invoke_session, session_close, session_feed, session_finish,
                                       session_open, session_setup, session_step)
from kernel.notifications import SEVERITY_INFO
from kernel.workers.errors import RemoteWorkerError
from kernel.workers.tasks import CallablePath


def chunk_type(chunk):
    """Тип чанка для менеджера: подсказка (без учёта регистра), без неё — умолчание по классу чанка."""
    if chunk.type_hint:
        return chunk.type_hint.casefold()
    return TEXT_PLAIN if isinstance(chunk, TextChunk) else OCTET_STREAM


class EffectorExecution:
    """Исполнитель эффекторов менеджера: место, вход, выход, сеансы. Живёт у менеджера (`manager.execution`)."""

    def __init__(self, manager):
        self._manager = manager

    # --- место исполнения ---

    def place_of(self, effector, preferred, quiet=False):
        """`EXECUTION_IN_PROCESS_ONLY` (в процессе) или `EXECUTION_POOL_ONLY` (в пуле) для этого вызова."""
        if preferred is not None and preferred not in PREFERENCES:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: желаемое исполнение — одно из {PREFERENCES}, '
                                         f'получено {preferred!r}')
        execution = effector.execution
        if execution == EXECUTION_BOTH:
            return EXECUTION_POOL_ONLY if preferred == PREFER_POOL else EXECUTION_IN_PROCESS_ONLY
        contradicts = ((execution == EXECUTION_POOL_ONLY and preferred == PREFER_IN_PROCESS)
                       or (execution == EXECUTION_IN_PROCESS_ONLY and preferred == PREFER_POOL))
        if contradicts and not quiet:
            self._manager._notify(SEVERITY_INFO, 'multimodal.preferred_execution_ignored',
                                  f'эффектор «{effector.name}» зарегистрирован с execution={execution}: желаемое '
                                  f'«{preferred}» проигнорировано')
        return execution

    # --- вход, параметры, выход ---

    def _check_chunk(self, effector, chunk):
        if not isinstance(chunk, Chunk):
            raise EffectorExecutionError(f'эффектор «{effector.name}»: вход — чанк или набор чанков, получено '
                                         f'{type(chunk).__name__}')
        if not effector.universal and chunk_type(chunk) not in effector.input_types:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: тип входа «{chunk_type(chunk)}» вне '
                                         f'объявленных {effector.input_types}')

    def check_element(self, effector, value):
        """Проверить один элемент входа по виду звена — одинаково для входа при открытии и для каждого элемента
        входного потока: генератору — структура (лояльно по схеме, в потолках), остальным — чанк или непустой набор
        чанков объявленных типов. Мощность (элемент или поток) — отдельная ось и правил элемента не меняет."""
        if effector.KIND == KIND_GENERATOR:
            if value is None and effector.input_schema is None:
                return None
            try:
                if effector.input_schema is not None:
                    value = effector.input_schema.coerce(value, where=f'вход генератора «{effector.name}»')
                return check_structure(value, **self._manager.structure_limits())
            except StructureError as error:
                raise EffectorExecutionError(f'эффектор «{effector.name}»: {error}') from error
        if isinstance(value, (list, tuple)):
            if not value:
                raise EffectorExecutionError(f'эффектор «{effector.name}»: пустой набор чанков на входе')
            for chunk in value:
                self._check_chunk(effector, chunk)
            return list(value)
        self._check_chunk(effector, value)
        return value

    def check_input(self, effector, value):
        """Вход при открытии сеанса: у звена, принимающего поток, входа нет — элементы подаются `feed`."""
        if effector.input_stream:
            if value is not None:
                raise EffectorExecutionError(f'эффектор «{effector.name}» принимает поток: вход подаётся элементами '
                                             f'(feed), не при открытии')
            return None
        return self.check_element(effector, value)

    # --- автоконверт ---

    def _needs_conversion(self, effector, value):
        return (getattr(effector, 'autoconvert', False) and isinstance(value, Chunk) and not effector.universal
                and chunk_type(value) not in effector.input_types)

    def _conversion_route(self, effector, value, synchronous, preferred):
        """Маршрут к ближайшему поддерживаемому входному типу по той же стоимости; нет — ошибка эффектора."""
        best = None
        for target in effector.input_types:
            try:
                route = self._manager.router.find(chunk_type(value), target, synchronous=synchronous,
                                                  preferred_execution=preferred)
            except EffectorRouteError:
                continue
            if best is None or route_key(route) < route_key(best):
                best = route
        if best is None:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: тип входа «{chunk_type(value)}» не '
                                         f'поддерживается, маршрута автоконверта к {effector.input_types} нет')
        return best

    def convert(self, effector, value, preferred):
        if not self._needs_conversion(effector, value):
            return value
        return self._conversion_route(effector, value, True, preferred).run(value, preferred_execution=preferred)

    async def convert_async(self, effector, value, preferred, lease=None):
        if not self._needs_conversion(effector, value):
            return value
        return await self._conversion_route(effector, value, False, preferred).run_async(
            value, preferred_execution=preferred, lease=lease)

    def check_parameters(self, effector, parameters):
        try:
            return effector.parameters.coerce({} if parameters is None else parameters, unknown_is_error=True,
                                              where=f'параметры эффектора «{effector.name}»')
        except StructureError as error:
            raise EffectorExecutionError(str(error)) from error

    def _chunk_out(self, effector, chunk):
        if isinstance(chunk, DetachedBinaryChunk):
            if chunk.temperature != 'hot':
                raise EffectorExecutionError(f'эффектор «{effector.name}»: тело результата — байты, не файл')
            chunk = self._manager.make_binary_chunk(chunk)
        if not isinstance(chunk, (TextChunk, BinaryChunk)):
            raise EffectorExecutionError(f'эффектор «{effector.name}»: результат — чанк, набор чанков или структура, '
                                         f'получено {type(chunk).__name__}')
        declared = effector.output_types or (effector.input_types if not effector.universal else ())
        if declared and chunk_type(chunk) not in declared:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: тип результата «{chunk_type(chunk)}» вне '
                                         f'объявленных {declared} — паспорт не должен врать')
        return chunk

    def finish_result(self, effector, value):
        """Сверить результат шага с паспортом и превратить в чанки ядра."""
        if effector.KIND == KIND_ANALYZER:
            try:
                check_structure(value, **self._manager.structure_limits())
                if effector.output_schema is not None:
                    effector.output_schema.check(value, where=f'выход анализатора «{effector.name}»')
            except StructureError as error:
                raise EffectorExecutionError(f'эффектор «{effector.name}»: {error}') from error
            return value
        if isinstance(value, (list, tuple)):
            return [self._chunk_out(effector, chunk) for chunk in value]
        return self._chunk_out(effector, value)

    # --- путь класса сеанса для воркера ---

    @staticmethod
    def session_path(effector):
        session = effector.session_class
        if isinstance(session, ExternalClass):
            return CallablePath(session.module, session.qualname)
        return CallablePath.of(session)

    @staticmethod
    def _frame(effector):
        return frame_scope(ActionFrame(kind=FRAME_EFFECTOR, module=current_module(), entity=effector.name))

    def _pool_error(self, effector, error):
        return EffectorExecutionError(f'эффектор «{effector.name}»: исполнение в пуле не удалось — {error}')

    def _require_sync(self, effector, preferred):
        if not effector.can_run_sync(preferred):
            raise EffectorExecutionError(f'эффектор «{effector.name}» синхронно не исполняется (асинхронный сеанс или '
                                         f'исполнение в пуле): только асинхронно')

    # --- разовый вызов ---

    def invoke(self, effector, input, parameters, preferred):
        self._require_sync(effector, preferred)
        input = self.convert(effector, input, preferred)
        manager = self._manager
        manager._enter(effector)
        try:
            with self._frame(effector):
                value = self.check_input(effector, input)
                params = self.check_parameters(effector, parameters)
                has, result = drive(invoke_session(effector.session_class, value, params))
                return self._single(effector, has, result)
        finally:
            manager._leave(effector)

    async def invoke_async(self, effector, input, parameters, preferred, lease=None):
        """`lease` — аренда вызывающего (цепочки): пуловое исполнение идёт на ней, своей аренды не берётся."""
        input = await self.convert_async(effector, input, preferred, lease)
        manager = self._manager
        manager._enter(effector)
        try:
            with self._frame(effector):
                value = self.check_input(effector, input)
                params = self.check_parameters(effector, parameters)
                if self.place_of(effector, preferred) == EXECUTION_POOL_ONLY:
                    task = (self.session_path(effector), value, params)
                    try:
                        if lease is not None:
                            has, result = await lease.run_async(invoke_session, task)
                        else:
                            has, result = await manager.pool.run_async(invoke_session, task, key=effector.name)
                    except RemoteWorkerError as error:
                        raise self._pool_error(effector, error) from error
                else:
                    has, result = await invoke_session(effector.session_class, value, params)
                return self._single(effector, has, result)
        finally:
            manager._leave(effector)

    def _single(self, effector, has, result):
        if not has:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: сеанс не дал ни одного результата')
        return self.finish_result(effector, result)

    # --- сеансы ---

    def session(self, effector, input, parameters, preferred):
        self._require_sync(effector, preferred)
        return SyncSessionHandle(self, effector, input, parameters)

    def session_async(self, effector, input, parameters, preferred, lease=None):
        return AsyncSessionHandle(self, effector, input, parameters, preferred, lease)


class _HandleBase:
    def __init__(self, execution, effector, input, parameters):
        self._execution = execution
        self._effector = effector
        self._input = input
        self._parameters = parameters
        self._opened = False
        self._closed = False

    def _check_open(self):
        if not self._opened or self._closed:
            raise EffectorExecutionError(f'сеанс эффектора «{self._effector.name}» не открыт или уже закрыт')

    def _item(self, item):
        return self._execution.check_element(self._effector, item)

    def _outputs(self, values):
        return [self._execution.finish_result(self._effector, value) for value in values]


class SyncSessionHandle(_HandleBase):
    """Синхронный сеанс эффектора в процессе системы (`with effector.session(...) as s`)."""

    def __enter__(self):
        execution, effector = self._execution, self._effector
        execution._manager._enter(effector)
        try:
            with execution._frame(effector):
                value = execution.check_input(effector, self._input)
                params = execution.check_parameters(effector, self._parameters)
                self._session = effector.session_class()
                drive(session_open(self._session, value, params))
        except BaseException:
            execution._manager._leave(effector)
            raise
        self._opened = True
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __iter__(self):
        return self

    def __next__(self):
        self._check_open()
        with self._execution._frame(self._effector):
            has, value = drive(session_step(self._session))
        if not has:
            raise StopIteration
        return self._execution.finish_result(self._effector, value)

    def setup(self, parameters):
        self._check_open()
        params = self._execution.check_parameters(self._effector, parameters)
        with self._execution._frame(self._effector):
            drive(session_setup(self._session, params))

    def feed(self, item):
        self._check_open()
        with self._execution._frame(self._effector):
            return self._outputs(drive(session_feed(self._session, self._item(item))))

    def finish(self):
        self._check_open()
        with self._execution._frame(self._effector):
            return self._outputs(drive(session_finish(self._session)))

    def close(self):
        if not self._opened or self._closed:
            return
        self._closed = True
        try:
            with self._execution._frame(self._effector):
                drive(session_close(self._session))
        finally:
            self._execution._manager._leave(self._effector)


class AsyncSessionHandle(_HandleBase):
    """Асинхронный сеанс эффектора (`async with effector.session_async(...) as s`): в процессе — экземпляр класса
    здесь же; в пуле — удалённый объект на арендованном воркере (ключ лимита — имя эффектора). С арендой вызывающего
    (цепочка) объект создаётся на ней, своей аренды сеанс не берёт и чужую не возвращает."""

    def __init__(self, execution, effector, input, parameters, preferred, lease=None):
        super().__init__(execution, effector, input, parameters)
        self._preferred = preferred
        self._in_pool = False
        self._scope = None
        self._lease = lease
        self._ref = None
        self._session = None

    async def _run(self, function, *args):
        """Функция исполнения сеанса: в процессе — прямо, в пуле — задачей арендованного воркера."""
        with self._execution._frame(self._effector):
            if not self._in_pool:
                return await function(self._session, *args)
            try:
                return await self._lease.run_async(function, (self._ref, *args))
            except RemoteWorkerError as error:
                raise self._execution._pool_error(self._effector, error) from error

    async def __aenter__(self):
        execution, effector = self._execution, self._effector
        manager = execution._manager
        manager._enter(effector)
        try:
            with execution._frame(effector):
                value = execution.check_input(effector, self._input)
                params = execution.check_parameters(effector, self._parameters)
                self._in_pool = execution.place_of(effector, self._preferred) == EXECUTION_POOL_ONLY
                if self._in_pool and self._lease is None:
                    self._scope = manager.pool.lease_async(key=effector.name)
                    self._lease = await self._scope.__aenter__()
                if self._in_pool:
                    try:
                        self._ref = await self._lease.create_async(execution.session_path(effector))
                    except RemoteWorkerError as error:
                        raise execution._pool_error(effector, error) from error
                else:
                    self._session = effector.session_class()
            self._opened = True
            await self._run(session_open, value, params)
        except BaseException:
            await self._release()
            raise
        return self

    async def __aexit__(self, *exc):
        await self.close_async()
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        self._check_open()
        has, value = await self._run(session_step)
        if not has:
            raise StopAsyncIteration
        return self._execution.finish_result(self._effector, value)

    async def setup_async(self, parameters):
        self._check_open()
        await self._run(session_setup, self._execution.check_parameters(self._effector, parameters))

    async def feed_async(self, item):
        self._check_open()
        return self._outputs(await self._run(session_feed, self._item(item)))

    async def finish_async(self):
        self._check_open()
        return self._outputs(await self._run(session_finish))

    async def close_async(self):
        if self._closed:
            return
        try:
            if self._opened:
                await self._run(session_close)
        finally:
            await self._release()

    async def _release(self):
        """Освободить объект, вернуть аренду, отпустить счётчик эффектора — при любом исходе."""
        if self._closed:
            return
        self._closed = True
        try:
            try:
                if self._ref is not None and self._lease.broken is None and not self._lease.expired:
                    await self._lease.release_async(self._ref)
            except RemoteWorkerError:
                pass                           # аренда сломана — выход из неё спишет воркер
            finally:
                if self._scope is not None:
                    await self._scope.__aexit__(None, None, None)
        finally:
            self._execution._manager._leave(self._effector)
