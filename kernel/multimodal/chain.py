# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Цепочка эффекторов (ТЗ 1.11г §1 п.21–24, §2.6; записка §5).

Цепочка — объект, исполняется сама (как эффектор). Собирает её маршрутизатор или вызывающий руками
(`kernel_build_chain_atomic`); сборка проверяет совместимость звеньев: типы выхода и входа сходятся (универсальное
звено принимает любые), генератор — первым или после анализатора, после анализатора — генератор или конец, структуры
анализатора и генератора сверяются по схемам (если обе объявлены).

Тип значений и мощность (одно значение или поток) — независимые оси, как `T` и `IEnumerable<T>` (вердикт
архитектора 1.11г). Правило мощности — как в LINQ: звено «элемент → элемент» после потока применяется к каждому
элементу (`Select`) и даёт поток; «элемент → поток» после потока — поток (`SelectMany`); «поток → элемент» —
элемент; «поток → поток» — поток. Исполнение ленивое: звенья — асинхронные генераторы, следующий элемент тянется по
запросу. Синхронно — только если каждое звено может синхронно. Подряд идущие пуловые звенья любой мощности
объединяются в один сегмент на одном арендованном воркере (`ChainSession` — сам звено «поток → поток»):
промежуточные результаты не пересекают границу процессов. Исключение тела звена несёт заметку с именем звена (тип
исключения сохранён).
"""
import contextlib
import functools

from kernel import system_acts
from kernel.errors.boundary import report_boundary
from kernel.errors.kinds import ErrorKind
from kernel.multimodal.contracts import passport_data
from kernel.multimodal.effectors import EXECUTION_POOL_ONLY, KIND_ANALYZER, KIND_GENERATOR, NOT_UNIVERSAL
from kernel.multimodal.errors import (EffectorChainError, EffectorExecutionError, EffectorInputError,
                                      SyncAttemptRefusedError, cleanup_failed, input_error, is_input_error)
from kernel.multimodal.session import (SEGMENT_END, SEGMENT_ITEM, ChainSession, segment_close_input, segment_pull,
                                      segment_push, session_close, session_open)
from kernel.workers.errors import RemoteWorkerError
from kernel.workers.tasks import CallablePath

ITEM = 'item'
STREAM = 'stream'


def _produced_types(effector):
    return effector.output_types or (effector.input_types if effector.KIND not in (KIND_ANALYZER,) else ())


def schemas_compatible(produced, wanted):
    """Структура анализатора (`produced`) годится генератору (`wanted`): каждое обязательное поле генератора есть
    у анализатора и его вид приводится к нужному лояльными правилами. Без схемы у любой стороны — не судим (`None`)."""
    if produced is None or wanted is None:
        return None
    for field in wanted:
        source = produced.get(field.name)
        if source is None:
            if field.required:
                return False
            continue
        if field.kind in ('any', source.kind) or source.kind == 'any':
            continue
        if (source.kind, field.kind) in (('int', 'float'), ('float', 'int')):
            continue
        return False
    return True


NOTE_PREFIX = 'звено цепочки — эффектор'


def _note(error, effector):
    """Заметка с именем звена — одна, у звена, где исключение родилось (выше по цепочке оно лишь проходит)."""
    notes = getattr(error, '__notes__', ())
    if not any(note.startswith(NOTE_PREFIX) for note in notes):
        error.add_note(f'{NOTE_PREFIX} «{effector.name}»')
    return error


class EffectorChain:
    """Цепочка звеньев-эффекторов: `try_run`/`try_iterate` (попытаться синхронно, целиком или ничего),
    `run_async`/`iterate_async`."""

    __slots__ = ('_manager', '_links', '_output_stream', '_cost', '_lossy', '_deadline')

    def __init__(self, manager, links):
        if not links:
            raise EffectorChainError('цепочка без звеньев')
        self._manager = manager
        self._links = tuple(links)
        self._check()
        state = ITEM
        for link in self._links:
            if link.input_stream:
                state = STREAM if link.output_stream else ITEM
            elif link.output_stream:
                state = STREAM
        self._output_stream = state == STREAM
        self._lossy = sum(1 for link in self._links if link.lossy)
        self._cost = 1000 * self._lossy + sum(link.cost for link in self._links)
        self._deadline = manager.chain_deadline(self._links)   # до него живёт аренда воркера под цепочку

    def _check(self):
        for index, link in enumerate(self._links):
            if not link.is_alive:
                raise EffectorChainError(f'звено «{link.name}» не зарегистрировано')
            previous = self._links[index - 1] if index else None
            if link.KIND == KIND_GENERATOR and previous is not None and previous.KIND != KIND_ANALYZER:
                raise EffectorChainError(f'генератор «{link.name}» стоит первым или после анализатора')
            if previous is None:
                continue
            if previous.KIND == KIND_ANALYZER:
                if link.KIND != KIND_GENERATOR:
                    raise EffectorChainError(f'после анализатора «{previous.name}» — генератор или конец цепочки, '
                                             f'а не «{link.name}»')
                if schemas_compatible(previous.output_schema, link.input_schema) is False:
                    raise EffectorChainError(f'структура анализатора «{previous.name}» не годится генератору '
                                             f'«{link.name}» по схемам')
                continue
            produced = _produced_types(previous)
            if link.universality != NOT_UNIVERSAL or previous.universality != NOT_UNIVERSAL or not produced:
                continue
            if not set(produced) & set(link.input_types):
                raise EffectorChainError(f'выход «{previous.name}» {produced} не сходится со входом «{link.name}» '
                                         f'{link.input_types}')

    # --- свойства ---

    @property
    def links(self):
        return self._links

    @property
    def deadline(self):
        """Дедлайн исполнения цепочки, секунды от старта: Σ пределов звеньев × множитель + запас."""
        return self._deadline

    @property
    def names(self):
        return tuple(link.name for link in self._links)

    @property
    def output_stream(self):
        return self._output_stream

    @property
    def cost(self):
        """Стоимость по формуле маршрутизатора: `1000 × число_lossy + Σ cost`."""
        return self._cost

    @property
    def lossy_links(self):
        return self._lossy

    def can_run_sync(self, preferred_execution=None):
        return all(link.can_run_sync(preferred_execution) for link in self._links)

    def __repr__(self):
        return f'EffectorChain({" → ".join(self.names)})'

    # --- синхронно ---

    def try_run(self, input=None, parameters=None, *, preferred_execution=None):
        """Попытаться выполнить синхронно: `(True, результат)` либо `(False, None)` — есть звено без синхронного тела
        или пуловое, либо какое-то звено отказало (тело чанка не в памяти). Асинхронно — `run_async`."""
        if self._output_stream:
            raise EffectorChainError(f'цепочка {self.names} отдаёт поток — try_iterate')
        ok, items = self._try_sync(input, parameters, preferred_execution)
        return (True, self._only(items)) if ok else (False, None)

    def try_iterate(self, input=None, parameters=None, *, preferred_execution=None):
        """Попытаться синхронно получить весь поток списком: отказ любого звена на любом элементе — `(False, None)`,
        целиком или ничего (попытка не бывает ленивой: половина результатов и «не удалось» — не ответ)."""
        if not self._output_stream:
            raise EffectorChainError(f'цепочка {self.names} отдаёт один результат — try_run')
        return self._try_sync(input, parameters, preferred_execution)

    def _address_parameters(self, parameters):
        if parameters is None:
            return {}
        names = self.names
        if not isinstance(parameters, dict):
            raise EffectorChainError(f'параметры цепочки {names} — словарь по именам звеньев')
        for name in parameters:
            if name not in names:
                raise EffectorChainError(f'неизвестное звено {name!r} в параметрах цепочки {names}')
        return parameters.copy()

    def _try_sync(self, input, parameters, preferred):
        parameters = self._address_parameters(parameters)
        if not self.can_run_sync(preferred):
            return False, None
        try:
            return True, list(self._iterate_sync(input, parameters, preferred))
        except SyncAttemptRefusedError:
            return False, None

    def _only(self, items):
        if len(items) != 1:
            raise EffectorExecutionError(f'цепочка {self.names}: ожидался один результат, получено {len(items)}')
        return items[0]

    def _hold(self):
        """Исполнение цепочки — одно использование каждого её звена: войти во все звенья разом (до аренды и
        первого шага) и держать их до конца или остановки. Иначе звено «элемент → элемент», в которое входят на
        время каждого вызова, между элементами свободно: асинхронное удаление снимало бы его посреди работающей
        цепочки, а звено с открытым сеансом — нет; поведение зависело бы от мощности и режима объединения."""
        manager, entered = self._manager, []
        try:
            for link in self._links:
                manager._enter(link)
                entered.append(link)
        except BaseException:
            self._release(entered)
            raise
        return entered

    def _release(self, entered):
        for link in entered:
            self._manager._leave(link)

    def _iterate_sync(self, input, parameters, preferred):
        entered = self._hold()
        try:
            stream = _one_sync(input)
            for link in self._links:
                stream = self._link_sync(link, parameters.get(link.name), preferred, stream)
            yield from stream                     # закрытие внешнего генератора `yield from` передаёт внутрь
        finally:
            self._release(entered)

    def _link_sync(self, link, parameters, preferred, upstream):
        """Звено закрывает свой источник при любом выходе (остановка, ошибка): иначе звенья выше по цепочке висят
        с открытыми сеансами, пока их не добьёт сборщик мусора (их держит, например, трассировка исключения)."""
        try:
            with _Closing(upstream):
                execution = self._manager.execution
                if link.input_stream:
                    with execution.session(link, None, parameters, preferred, held=True) as session:
                        for item in upstream:
                            yield from session.feed(item)
                        yield from session.finish()
                    return
                for item in upstream:
                    if link.output_stream:
                        with execution.session(link, item, parameters, preferred, held=True) as session:
                            yield from session
                    else:
                        ok, result = execution.try_invoke(link, item, parameters, preferred, held=True)
                        if not ok:
                            raise SyncAttemptRefusedError(f'звено «{link.name}»: синхронная попытка не удалась')
                        yield result
        except Exception as error:
            raise _note(error, link)

    # --- асинхронно ---

    async def run_async(self, input=None, parameters=None, *, preferred_execution=None, fuse=True):
        if self._output_stream:
            raise EffectorChainError(f'цепочка {self.names} отдаёт поток — iterate_async')
        async with contextlib.aclosing(self._iterate(input, self._address_parameters(parameters), preferred_execution, fuse)) as items:
            return self._only([item async for item in items])

    def iterate_async(self, input=None, parameters=None, *, preferred_execution=None, fuse=True):
        """Асинхронный генератор результатов. Прерывая итерацию раньше конца, закрой его (`aclose` или
        `contextlib.aclosing`): `async for` в Python сам генератор не закрывает, и сеансы звеньев (с объектами в
        воркере) жили бы до сборщика мусора."""
        if not self._output_stream:
            raise EffectorChainError(f'цепочка {self.names} отдаёт один результат — run_async')
        return self._iterate(input, self._address_parameters(parameters), preferred_execution, fuse)

    def _segments(self, preferred, fuse):
        """Звенья группами: объединяемый пуловый сегмент (два и больше подряд пуловых звеньев любой мощности) или
        одиночное звено."""
        groups, run = [], []
        execution = self._manager.execution
        for link in self._links:
            # Место звена вопреки желанию — одно INFO за исполнение цепочки здесь, звенья дальше молчат (MM-08).
            # Звено со своим таймаутом получает отдельный вызов на общей аренде цепочки.
            fusible = (execution.place_of(link, preferred) == EXECUTION_POOL_ONLY and fuse
                       and link.worker_task_timeout is None)
            if fusible:
                run.append(link)
                continue
            groups.extend([run] if len(run) > 1 else [[member] for member in run])
            run = []
            groups.append([link])
        groups.extend([run] if len(run) > 1 else [[member] for member in run])
        return groups

    async def _iterate(self, input, parameters, preferred, fuse):
        """Одна аренда на всё исполнение цепочки: все пуловые звенья — объединённые и нет — работают на ней.
        Аренда на звено держала бы по воркеру на каждый открытый сеанс потокового звена, и при потолке воркеров
        меньше их числа цепочка ждала бы сама себя (захват с ожиданием). Ключи лимита — всех пуловых звеньев."""
        # Ленивая цепочка — тот же дедлайн от старта, не от первого элемента; часы — рабочие: стоять на паузе на
        # границе шага цепочка может сколько угодно, дедлайн меряет её работу (ТЗ 1.15з §2.3).
        started = system_acts.work()
        groups = self._segments(preferred, fuse)
        execution = self._manager.execution
        keys = tuple(dict.fromkeys(link.name for group in groups for link in group
                                   if len(group) > 1 or execution.place_of(link, preferred, quiet=True)
                                   == EXECUTION_POOL_ONLY))
        entered = self._hold()                    # до аренды: удаляемое звено отвергается сразу, а не ждёт воркер
        try:
            if not keys:
                async with contextlib.aclosing(self._pipeline(groups, input, parameters, preferred, None)) as items:
                    async for item in items:
                        yield item
                return
            scope = self._manager.pool.lease_async(key=keys, deadline=started + self._deadline)
            try:
                own = await scope.__aenter__()
            except RemoteWorkerError as error:        # пул закрыт — ошибка исполнения с причиной, не ошибка пула
                link = next(link for link in self._links if link.name == keys[0])
                raise execution._pool_error(link, error) from error
            try:
                # Конвейер закрывается внутри аренды: сеансы звеньев освобождают объекты, пока аренда открыта.
                async with contextlib.aclosing(self._pipeline(groups, input, parameters, preferred, own)) as items:
                    async for item in items:
                        yield item
            finally:
                await scope.__aexit__(None, None, None)
        finally:
            self._release(entered)

    async def _pipeline(self, groups, input, parameters, preferred, lease):
        stream = _one(input)
        for group in groups:
            if len(group) == 1:
                stream = self._link_async(group[0], parameters.get(group[0].name), preferred, stream, lease)
            else:
                stream = self._segment_async(group, parameters, stream, lease)
        async with contextlib.aclosing(stream) as items:
            async for item in items:
                yield item

    async def _link_async(self, link, parameters, preferred, upstream, lease):
        """Звено закрывает свой источник при любом выходе — как синхронное (`_link_sync`)."""
        execution = self._manager.execution
        try:
            async with _AsyncClosing(upstream):
                if link.input_stream:
                    async with execution.session_async(link, None, parameters, preferred, lease, held=True,
                                                       quiet=True) as session:
                        async for item in upstream:
                            for produced in await session.feed_async(item):
                                yield produced
                        for produced in await session.finish_async():
                            yield produced
                    return
                async for item in upstream:
                    if link.output_stream:
                        async with execution.session_async(link, item, parameters, preferred, lease, held=True,
                                                           quiet=True) as session:
                            async for produced in session:
                                yield produced
                    else:
                        yield await execution.invoke_async(link, item, parameters, preferred, lease, held=True,
                                                           quiet=True)
        except Exception as error:
            raise _note(error, link)

    async def _segment_async(self, links, parameters, upstream, lease):
        """Объединённый сегмент на аренде цепочки: `ChainSession` в воркере. Сегмент — звено
        «поток → поток»: каждый входной элемент подаётся в воркер, результаты тянутся по одному, пока сегменту не
        понадобится следующий вход; в конце вход закрывается и тянется хвост. Вход сверяется с первым звеном,
        выход — с последним."""
        execution = self._manager.execution
        async with _AsyncClosing(upstream):                                 # источник — закрыть при любом выходе
            classes = [execution.session_path(link) for link in links]
            limits = self._manager.structure_limits()
            specs = []
            for index, link in enumerate(links):
                passport = passport_data(link, limits, check_input=index > 0, check_output=index < len(links) - 1)
                params = execution.check_parameters(link, parameters.get(link.name))
                specs.append((passport, params, link.input_stream, link.output_stream))
            first, last = links[0], links[-1]
            ref = None
            # Граница шага на паузе мира — перед каждым шагом сегмента (ТЗ 1.15з §2.5; вердикт 4).
            boundary = functools.partial(execution.step_boundary_async, *links)
            try:
                await boundary()
                ref = await lease.create_async(CallablePath.of(ChainSession), (*classes, specs, limits))
                await lease.run_async(session_open, (ref, None, None))
                ended = False
                async for item in upstream:
                    await boundary()
                    state, value = await lease.run_async(segment_push, (ref, execution.check_element(first, item)))
                    while state == SEGMENT_ITEM:
                        yield execution.finish_result(last, value)
                        await boundary()
                        state, value = await lease.run_async(segment_pull, (ref,))
                    if state == SEGMENT_END:
                        ended = True
                        break
                if not ended:
                    await boundary()
                    state, value = await lease.run_async(segment_close_input, (ref,))
                    while state == SEGMENT_ITEM:
                        yield execution.finish_result(last, value)
                        await boundary()
                        state, value = await lease.run_async(segment_pull, (ref,))
            except RemoteWorkerError as error:
                failed, contract_error = await self._failed_link(lease, ref, links)
                if failed is None:
                    failed = self._marked_link(links, getattr(error, 'last_mark', None))
                if failed is not None and contract_error:
                    failure = _note(EffectorExecutionError(error.text), failed)
                    await self._close_segment(lease, ref, failure)
                    raise failure from error
                if failed is not None and getattr(error, 'type_name', None) == SyncAttemptRefusedError.__name__:
                    failure = execution._refused_async(failed, error)
                elif failed is not None and is_input_error(error):
                    failure = input_error(failed, error)
                else:
                    failure = EffectorExecutionError(f'сегмент цепочки {tuple(link.name for link in links)}: исполнение '
                                                     f'в пуле не удалось — {error}')
                if isinstance(failure, EffectorInputError):
                    await self._close_segment(lease, ref, failure)
                    raise failure from error                  # отказ по вине входа — не поломка: доклада нет
                if failed is not None:
                    _note(failure, failed)
                # Граница тела эффектора в объединённом сегменте (080 §2 п.1; заход 1.16): виновник — упавшее звено,
                # если его удалось назвать, иначе первое звено сегмента (воркер умер, не дойдя до метки звена).
                culprit = failed if failed is not None else links[0]
                report_boundary(self._manager._kernel, failure, ErrorKind.EFFECTOR_ERROR, culprit=culprit.owner,
                                where=f'эффектор «{culprit.name}» в сегменте цепочки {tuple(link.name for link in links)}')
                await self._close_segment(lease, ref, failure)
                raise failure from error
            except BaseException as error:
                await self._close_segment(lease, ref, error)
                raise
            else:
                await self._close_segment(lease, ref, None)

    @staticmethod
    async def _close_segment(lease, ref, error):
        """Аренда — цепочки: объект сегмента освобождается здесь при любом исходе (и при досрочной остановке
        итерации), иначе на выходе из аренды он считался бы неосвобождённым. Воркер мёртв или аренда истекла —
        объекта уже нет. Сбой закрытия не затирает исходную ошибку `error`."""
        if ref is None or lease.broken is not None or lease.expired:
            return
        try:
            try:
                await lease.run_async(session_close, (ref,))
            finally:
                await lease.release_async(ref)
        except Exception as failure:
            cleanup_failed(error, failure)

    @staticmethod
    def _marked_link(links, mark):
        """Звено по последней метке хода воркера (сегмент отмечает звено перед каждым шагом его тела): воркер умер
        или убит по таймауту — спросить объект сегмента уже нельзя, метка — то знание, что успело доехать."""
        return next((link for link in links if link.name == mark), None) if mark is not None else None

    @staticmethod
    async def _failed_link(lease, ref, links):
        """Звено сегмента, в котором родилось исключение (свойство объекта сегмента в воркере), или `None`, если
        спросить не у кого (объект не создан, аренда сломана)."""
        if ref is None or lease.broken is not None or lease.expired:
            return None, False
        try:
            site = await lease.get_async(ref, 'failure_site')
        except RemoteWorkerError:
            return None, False
        if site is None:
            return None, False
        name, contract_error = site
        return next((link for link in links if link.name == name), None), contract_error


class _Closing:
    """Закрыть источник звена при любом выходе; сбой закрытия не затирает ошибку, с которой звено выходит."""

    def __init__(self, upstream):
        self._upstream = upstream

    def __enter__(self):
        return self._upstream

    def __exit__(self, kind, error, trace):
        try:
            self._upstream.close()
        except Exception as failure:
            cleanup_failed(error, failure)
        return False


class _AsyncClosing:
    """Асинхронный двойник `_Closing`."""

    def __init__(self, upstream):
        self._upstream = upstream

    async def __aenter__(self):
        return self._upstream

    async def __aexit__(self, kind, error, trace):
        try:
            await self._upstream.aclose()
        except Exception as failure:
            cleanup_failed(error, failure)
        return False


async def _one(item):
    yield item


def _one_sync(item):
    yield item
