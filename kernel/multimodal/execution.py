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
import contextlib
import functools

from kernel.action_context import FRAME_EFFECTOR, ActionFrame, current_module, frame_scope
from kernel.entities.chunks import BinaryChunk, Chunk, TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.lib.type_hints import OCTET_STREAM, TEXT_PLAIN
from kernel.multimodal.effectors import (EXECUTION_BOTH, EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY,
                                         KIND_ANALYZER, KIND_GENERATOR, NOT_UNIVERSAL, PREFER_IN_PROCESS, PREFER_POOL,
                                         PREFERENCES, ExternalClass, accepts_input, is_recognizer)
from kernel.multimodal.errors import (EffectorExecutionError, EffectorInputError, EffectorRouteError, StructureError,
                                      SyncAttemptRefusedError, cleanup_failed, input_error, is_input_error)
from kernel.multimodal.schema import check_structure
from kernel.multimodal.session import (drive, invoke_session, session_close, session_feed, session_finish,
                                       session_open, session_setup, session_step)
from kernel.errors.boundary import report_boundary
from kernel.errors.kinds import ErrorKind
from kernel.notifications import SEVERITY_INFO
from kernel.workers.errors import RemoteWorkerError
from kernel.workers.tasks import CallablePath


def _closed(effectors):
    """Отказ шагу, ждущему снятия паузы, если эффектор закрыт для новых запусков; иначе `None` — ждать дальше."""
    for effector in effectors:
        if effector._state is not None and effector._state.closed:
            return EffectorExecutionError(f'эффектор «{effector.name}» удаляется или снят: шаг, ждавший снятия паузы '
                                          f'мира, не начнётся')
    return None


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
        if not accepts_input(effector, chunk_type(chunk), isinstance(chunk, TextChunk)):
            raise EffectorExecutionError(f'эффектор «{effector.name}»: тип входа «{chunk_type(chunk)}» вне '
                                         f'объявленных {effector.input_types}; эффектор сам не конвертирует — '
                                         f'маршрут строит вызывающий явно (kernel_find_route_non_atomic)')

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
            chunk = self._manager.make_binary_chunk(chunk, effector.owner)
        elif isinstance(chunk, (TextChunk, BinaryChunk)):
            chunk = self._manager.adopt_result_chunk(chunk, effector.owner)
        if not isinstance(chunk, (TextChunk, BinaryChunk)):
            raise EffectorExecutionError(f'эффектор «{effector.name}»: результат — чанк, набор чанков или структура, '
                                         f'получено {type(chunk).__name__}')
        declared = effector.output_types or (effector.input_types if effector.universality == NOT_UNIVERSAL else ())
        if declared and chunk_type(chunk) not in declared:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: тип результата «{chunk_type(chunk)}» вне '
                                         f'объявленных {declared} — паспорт не должен врать')
        return chunk

    def finish_result(self, effector, value):
        """Сверить результат шага с паспортом и превратить в чанки ядра."""
        if effector.KIND == KIND_ANALYZER:
            if (value is False or value is None) and is_recognizer(effector):
                return value                      # голый отказ анализатора распознавания (арх 043 §7а)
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
        """Путь класса тела для воркера: асинхронный запуск — асинхронный комплект, без него — синхронный."""
        session = effector.async_body_class
        if isinstance(session, ExternalClass):
            return CallablePath(session.module, session.qualname)
        return CallablePath.of(session)

    @staticmethod
    def _frame(effector):
        return frame_scope(ActionFrame(kind=FRAME_EFFECTOR, module=current_module(), entity=effector.name))

    @contextlib.contextmanager
    def body_errors(self, effector):
        """Граница тела эффектора (080 §2 п.1; вердикт 3 открытия 1.16): исключение тела — в процессе или в пуле —
        доклад `effector_error` с владельцем эффектора и дальше вызывающему как есть. Отказ синхронной попытки и отказ
        по вине входа (`EffectorInputError`) — не поломка, они не докладываются."""
        try:
            yield
        except (SyncAttemptRefusedError, EffectorInputError):
            raise
        except Exception as error:
            report_boundary(self._manager._kernel, error, ErrorKind.EFFECTOR_ERROR, culprit=effector.owner,
                            where=f'эффектор «{effector.name}»')
            raise

    def _pool_error(self, effector, error):
        if getattr(error, 'type_name', None) == SyncAttemptRefusedError.__name__:
            return self._refused_async(effector, error)
        if is_input_error(error):
            return input_error(effector, error)
        return EffectorExecutionError(f'эффектор «{effector.name}»: исполнение в пуле не удалось — {error}')

    @staticmethod
    def _refused_async(effector, error):
        """Асинхронный запуск, а синхронное тело отказало (тело чанка не в памяти) и асинхронного тела нет: это
        ошибка автору, не тихий провал."""
        return EffectorExecutionError(f'эффектор «{effector.name}»: синхронное тело отказало при асинхронном запуске '
                                      f'({error}); тело чанка читается из файла только асинхронно — добавь эффектору '
                                      f'асинхронное тело (async_session)')

    def _require_sync(self, effector, preferred):
        if not effector.can_run_sync(preferred):
            raise EffectorExecutionError(f'эффектор «{effector.name}» синхронно не исполняется (синхронного тела нет или '
                                         f'исполнение в пуле): только асинхронно')

    # --- граница шага на паузе мира ---

    async def step_boundary_async(self, *effectors):
        """Граница шага (ТЗ 1.15з §2.5; вердикт 4): на паузе мира новый шаг асинхронной работы эффектора — разовый
        запуск, открытие и шаг сеанса, шаг объединённого сегмента — не начинается до снятия; идущий доедает сам.
        Ожидание прерывается снятием любого из `effectors` (удаление, выгрузка владельца) — отказом «эффектор
        снят» (вердикт 5): выгрузка на паузе не ждёт замершую работу. Закрытие сеанса и уборка эту дверь не зовут."""
        await self._manager.wait_world_resumed_async(functools.partial(_closed, effectors))

    # --- разовый вызов ---

    def enter(self, effector, held):
        """Вход исполнения: новый запуск проверяет «удаляется» и прибавляет счётчик; шаг цепочки, которая уже
        держит звено (`held`), — нет: это не новый запуск, а часть идущего использования."""
        if not held:
            self._manager._enter(effector)

    def leave(self, effector, held):
        if not held:
            self._manager._leave(effector)

    def try_invoke(self, effector, input, parameters, preferred, held=False):
        """Попытаться синхронно: `(True, результат)` либо `(False, None)` — без синхронного тела или в пуле попытка
        ничего не запускает; тело отказало (`SyncAttemptRefusedError`) — тоже «не удалось», сеанс закрыт."""
        if not effector.can_run_sync(preferred):
            return False, None
        self.enter(effector, held)
        try:
            with self._frame(effector):
                value = self.check_input(effector, input)
                params = self.check_parameters(effector, parameters)
                try:
                    with self.body_errors(effector):
                        has, result = drive(invoke_session(effector.sync_session_class, value, params))
                except SyncAttemptRefusedError:
                    return False, None
                return True, self._single(effector, has, result)
        finally:
            self.leave(effector, held)

    async def invoke_async(self, effector, input, parameters, preferred, lease=None, held=False, quiet=False):
        """`lease` — аренда вызывающего (цепочки): пуловое исполнение идёт на ней, своей аренды не берётся;
        `held` — звено уже удерживается цепочкой; `quiet` — о месте вопреки желанию уже сообщено (цепочка сообщает
        один раз на звено при разметке, не на каждый элемент: ТЗ 1.15ж, пакет 4.13, MM-08)."""
        manager = self._manager
        self.enter(effector, held)
        try:
            await self.step_boundary_async(effector)
            with self._frame(effector):
                value = self.check_input(effector, input)
                params = self.check_parameters(effector, parameters)
                if self.place_of(effector, preferred, quiet) == EXECUTION_POOL_ONLY:
                    task = (self.session_path(effector), value, params)
                    timeout = effector.worker_task_timeout
                    with self.body_errors(effector):
                        try:
                            if lease is not None:
                                has, result = await lease.run_async(invoke_session, task, timeout=timeout)
                            else:
                                has, result = await manager.pool.run_async(invoke_session, task, timeout=timeout,
                                                                           key=effector.name)
                        except RemoteWorkerError as error:
                            raise self._pool_error(effector, error) from error
                else:
                    with self.body_errors(effector):
                        try:
                            has, result = await invoke_session(effector.async_body_class, value, params)
                        except SyncAttemptRefusedError as error:
                            raise self._refused_async(effector, error) from error
                return self._single(effector, has, result)
        finally:
            self.leave(effector, held)

    def _single(self, effector, has, result):
        if not has:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: сеанс не дал ни одного результата')
        return self.finish_result(effector, result)

    # --- сеансы ---

    def session(self, effector, input, parameters, preferred, held=False):
        self._require_sync(effector, preferred)
        return SyncSessionHandle(self, effector, input, parameters, held)

    def session_async(self, effector, input, parameters, preferred, lease=None, held=False, quiet=False):
        return AsyncSessionHandle(self, effector, input, parameters, preferred, lease, held, quiet)


class _HandleBase:
    def __init__(self, execution, effector, input, parameters, held=False):
        self._held = held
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
        execution.enter(effector, self._held)
        try:
            with execution._frame(effector):
                value = execution.check_input(effector, self._input)
                params = execution.check_parameters(effector, self._parameters)
                self._session = effector.sync_session_class()
                with execution.body_errors(effector):
                    drive(session_open(self._session, value, params))
        except BaseException:
            execution.leave(effector, self._held)
            raise
        self._opened = True
        return self

    def __exit__(self, kind, error, trace):
        try:
            self.close()
        except Exception as failure:
            cleanup_failed(error, failure)
        return False

    def __iter__(self):
        return self

    def __next__(self):
        self._check_open()
        with self._execution._frame(self._effector), self._execution.body_errors(self._effector):
            has, value = drive(session_step(self._session))
        if not has:
            raise StopIteration
        return self._execution.finish_result(self._effector, value)

    def setup(self, parameters):
        self._check_open()
        params = self._execution.check_parameters(self._effector, parameters)
        with self._execution._frame(self._effector), self._execution.body_errors(self._effector):
            drive(session_setup(self._session, params))

    def feed(self, item):
        self._check_open()
        item = self._item(item)
        with self._execution._frame(self._effector), self._execution.body_errors(self._effector):
            outputs = drive(session_feed(self._session, item))
        return self._outputs(outputs)

    def finish(self):
        self._check_open()
        with self._execution._frame(self._effector), self._execution.body_errors(self._effector):
            outputs = drive(session_finish(self._session))
        return self._outputs(outputs)

    def close(self):
        if not self._opened or self._closed:
            return
        self._closed = True
        try:
            with self._execution._frame(self._effector), self._execution.body_errors(self._effector):
                drive(session_close(self._session))
        finally:
            self._execution.leave(self._effector, self._held)


class AsyncSessionHandle(_HandleBase):
    """Асинхронный сеанс эффектора (`async with effector.session_async(...) as s`): в процессе — экземпляр класса
    здесь же; в пуле — удалённый объект на арендованном воркере (ключ лимита — имя эффектора). С арендой вызывающего
    (цепочка) объект создаётся на ней, своей аренды сеанс не берёт и чужую не возвращает."""

    def __init__(self, execution, effector, input, parameters, preferred, lease=None, held=False, quiet=False):
        super().__init__(execution, effector, input, parameters, held)
        self._preferred = preferred
        self._quiet = quiet
        self._in_pool = False
        self._scope = None
        self._lease = lease
        self._ref = None
        self._session = None

    async def _run(self, function, *args):
        """Функция исполнения сеанса: в процессе — прямо, в пуле — задачей арендованного воркера."""
        with self._execution._frame(self._effector), self._execution.body_errors(self._effector):
            if not self._in_pool:
                try:
                    return await function(self._session, *args)
                except SyncAttemptRefusedError as error:
                    raise self._execution._refused_async(self._effector, error) from error
            try:
                return await self._lease.run_async(function, (self._ref, *args),
                                                   timeout=self._effector.worker_task_timeout)
            except RemoteWorkerError as error:
                raise self._execution._pool_error(self._effector, error) from error

    async def __aenter__(self):
        execution, effector = self._execution, self._effector
        manager = execution._manager
        execution.enter(effector, self._held)
        try:
            await execution.step_boundary_async(effector)
            with execution._frame(effector):
                value = execution.check_input(effector, self._input)
                params = execution.check_parameters(effector, self._parameters)
                self._in_pool = execution.place_of(effector, self._preferred, self._quiet) == EXECUTION_POOL_ONLY
                if self._in_pool and self._lease is None:
                    scope = manager.pool.lease_async(key=effector.name)
                    try:
                        self._lease = await scope.__aenter__()
                    except RemoteWorkerError as error:        # пул закрыт, ожидание места исчерпано — причина наружу
                        raise execution._pool_error(effector, error) from error
                    self._scope = scope                       # только после входа: иначе выход из неё — из ничего
                if self._in_pool:
                    try:
                        self._ref = await self._lease.create_async(execution.session_path(effector),
                                                                  timeout=effector.worker_task_timeout)
                    except RemoteWorkerError as error:
                        raise execution._pool_error(effector, error) from error
                else:
                    self._session = effector.async_body_class()
            self._opened = True
            await self._run(session_open, value, params)
        except BaseException:
            await self._release()
            raise
        return self

    async def __aexit__(self, kind, error, trace):
        try:
            await self.close_async()
        except Exception as failure:
            cleanup_failed(error, failure)
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        self._check_open()
        await self._execution.step_boundary_async(self._effector)
        has, value = await self._run(session_step)
        if not has:
            raise StopAsyncIteration
        return self._execution.finish_result(self._effector, value)

    async def setup_async(self, parameters):
        self._check_open()
        await self._execution.step_boundary_async(self._effector)
        await self._run(session_setup, self._execution.check_parameters(self._effector, parameters))

    async def feed_async(self, item):
        self._check_open()
        await self._execution.step_boundary_async(self._effector)
        return self._outputs(await self._run(session_feed, self._item(item)))

    async def finish_async(self):
        self._check_open()
        await self._execution.step_boundary_async(self._effector)
        return self._outputs(await self._run(session_finish))

    async def close_async(self):
        if self._closed:
            return
        try:
            if self._opened and not self._worker_gone():
                await self._run(session_close)
        finally:
            await self._release()

    def _worker_gone(self):
        """Аренда сломана (воркер умер, убит по таймауту) или истекла: объекта сеанса в воркере уже нет, закрывать
        нечего — удалённый вызов дал бы новую ошибку поверх настоящей."""
        return self._in_pool and (self._lease.broken is not None or self._lease.expired)

    async def _release(self):
        """Освободить объект, вернуть аренду, отпустить счётчик эффектора — при любом исходе."""
        if self._closed:
            return
        self._closed = True
        try:
            try:
                if self._ref is not None and not self._worker_gone():
                    await self._lease.release_async(self._ref)
            except RemoteWorkerError:
                pass                           # аренда сломана — выход из неё спишет воркер
            finally:
                if self._scope is not None:
                    await self._scope.__aexit__(None, None, None)
        finally:
            self._execution.leave(self._effector, self._held)
