# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер мультимодального контента — `KernelMultimodalManager` (концепт и арх 043; ТЗ 1.11г §2.5; записка §4).

Шасси для типов контента: сам с контентом не работает и форматов не знает. Реестр эффекторов с гейтами и событиями
«перед/после», владение регистрацией (удаляет только зарегистрировавший), удаление во время работы (атомарное —
отказ «занят», асинхронное — запрет новых запусков и ожидание работающих), один экземпляр пула воркеров (ленивый;
процессы — при первой задаче), исполнитель эффекторов, стоковые эффекторы ядра, каноническая нормализация подсказки
типа. Исполнение — методами самих эффекторов; работу делает исполнитель менеджера (`execution`).

Счётчик работающих и флаг «удаляется» живут в одной атомарной ячейке эффектора (2 × работающие + флаг): вход —
сравнение-с-обменом, выход — вычитание и побудка ждущего удаления; удаляющий ждёт без замков (Правило 3 квантами).
Пул гасит его владелец — менеджер (`shutdown_pool_async`; с 1.13 её зовёт `kernel_shutdown_async`); синхронная
остановка подсистемы пул не трогает: воркеры выходят со смертью родителя.
"""
import asyncio
import dataclasses

from kernel import system_acts
from kernel.action_context import (FRAME_EFFECTOR, KERNEL_IDENTITY, acting_as_kernel_scope, action_context_snapshot,
                                   current_identity, identity_of)
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.atomic import atomic_operation
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.events import EventPayload, declare_operation_events
from kernel.lib import wildcards
from kernel.lib.type_hints import normalize_type_hint
from kernel.multimodal.chain import EffectorChain
from kernel.multimodal.detection import ContentTypeDetector
from kernel.multimodal.errors import (EffectorChainError, EffectorExecutionError, EffectorInUseError,
                                      EffectorNotRegisteredError, EffectorRegistrationError)
from kernel.multimodal.execution import EffectorExecution
from kernel.multimodal.gates import check_effector
from kernel.multimodal.router import EffectorRouter
from kernel.multimodal.stock import stock_effectors
from kernel.multimodal.tokens import UNCOUNTED, TokenCounter
from kernel.notifications import SEVERITY_WARNING
from kernel.registry import EntityRegistry, emit_registry_after, emit_registry_before, wait_idle_async
from kernel.subsystem import KernelSubsystem
from kernel.workers import RemoteWorkerPool
from sync import settings as sync_settings
from sync.async_floor import AsyncAutoResetEvent
from sync.atomic import Atomic
from sync.busy_cell import CLOSE_BUSY, BusyCell

BEFORE_REGISTER, AFTER_REGISTER = declare_operation_events('kernel_register_effector_atomic')
BEFORE_DELETE, AFTER_DELETE = declare_operation_events('kernel_delete_effector_atomic')
BEFORE_DELETE_ASYNC, AFTER_DELETE_ASYNC = declare_operation_events('kernel_delete_effector_async')
#: Имя экземпляра пула воркеров менеджера.
POOL_NAME = 'multimodal'


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class EffectorRegistryPayload(EventPayload):
    """Событие реестра эффекторов: имя, владелец, операция."""

    effector: str = ''
    owner: str = ''
    operation: str = ''


class KernelMultimodalManager(KernelSubsystem):
    """Подсистема мультимодального контента: реестр эффекторов, пул воркеров, исполнитель, стоковые эффекторы."""

    def __init__(self, kernel):
        super().__init__(kernel, 'multimodal')
        settings = kernel.settings
        self._registry = EntityRegistry('multimodal.registry')
        self._settings = settings
        self._changes = AsyncAutoResetEvent(name='multimodal.changes')
        self._events = None
        self._pool = None
        self.execution = EffectorExecution(self)
        self.router = EffectorRouter(self, settings)
        #: Поколение реестра эффекторов (ТЗ 1.15ж, пакет 2.2: MM-02, MM-09б): растёт на каждой регистрации и снятии под
        #: `KernelLock`; кеш маршрутов и бинарный кеш токенов принимают запись только своего поколения.
        self.generation = Atomic(0)
        self.tokens = TokenCounter(self)
        self.detection = ContentTypeDetector(self)

    # --- сборка ---

    def _start(self):
        self._events = self._kernel.events
        settings = self._settings
        self._pool = RemoteWorkerPool(self._kernel, name=POOL_NAME, mode=settings.multimodal_pool_mode,
                                      max_workers=settings.multimodal_pool_max_workers,
                                      max_free=settings.multimodal_pool_max_free,
                                      task_timeout=settings.multimodal_pool_task_timeout,
                                      max_per_key=settings.multimodal_pool_max_per_effector,
                                      clock=system_acts.work)
        for effector in stock_effectors():
            self.kernel_register_effector_atomic(effector)

    async def _shutdown_async(self):
        """Штатное завершение (070 §6): пул гасит его владелец."""
        await self.shutdown_pool_async()

    async def shutdown_pool_async(self, emergency=False, timeout=None):
        """Погасить пул менеджера (выгрузка менеджера; с 1.13 — из `kernel_shutdown_async`). Повтор — без эффекта."""
        if self._pool is not None:
            await self._pool.close_async(emergency=emergency, timeout=timeout)

    # --- служебное ---

    @property
    def pool(self):
        return self._pool

    async def wait_world_resumed_async(self, abort):
        """Граница шага эффектора на паузе мира (ТЗ 1.15з §2.5): дождаться снятия; `abort` прерывает ожидание
        отказом (эффектор снят). Горячий путь — шаг: пауза не замечена — сразу, без чтения общей памяти (пауза соседа
        видна не позже периода опроса — гранулярность «ближайшей границы»)."""
        globals_ = self._kernel.globals
        if globals_.pause_seen:
            await globals_.kernel_wait_world_resumed_async(abort=abort)

    def chain_deadline(self, links):
        """Дедлайн цепочки из звеньев `links`, секунды от старта (арх 043 «Предел времени»; ТЗ 1.15ж, пакет 6.4):
        Σ пределов звеньев × `multimodal_chain_deadline_factor` + `multimodal_chain_deadline_extra`."""
        settings = self._settings
        return (sum(link.max_duration for link in links) * settings.multimodal_chain_deadline_factor
                + settings.multimodal_chain_deadline_extra)

    def structure_limits(self):
        return {'max_bytes': self._settings.multimodal_structure_max_bytes,
                'max_depth': self._settings.multimodal_structure_max_depth}

    def make_binary_chunk(self, detached, owner=None):
        """Бинарный чанк стороны без ядра (тело — байты) → чанк ядра с теми же подсказкой, расширением и метой.
        `owner` — модуль-владелец эффектора, родившего чанк: он писатель меты результата (решение владельца 26.10)."""
        if not isinstance(detached, DetachedBinaryChunk):
            raise TypeError(f'ожидается чанк стороны без ядра, получено {type(detached).__name__}')
        data = bytes(detached.try_read(0, detached.size))
        chunk = self._kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint=detached.type_hint, extension=detached.extension, id_tail=detached.custom_tail)
        pairs = self._owned_pairs(detached, owner)
        if pairs:
            self._initialize(chunk, pairs)
        return chunk

    def adopt_result_chunk(self, chunk, owner):
        """Результат эффектора с метой (текстовый, или бинарный, приехавший из воркера) → свежий чанк над тем же
        содержимым с той же метой от имени владельца эффектора. Тело в воркере пишет мету под ядром, в процессе — под
        кадром вызывающего: ни то, ни другое не писатель. Переписываются только такие ключи; чанк, у которого их нет
        (вход, возвращённый как есть, чужая мета), отдаётся как есть. Бинарный — второй чанк над тем же блоком."""
        if chunk._id is not None:
            return chunk                  # уже адресованный чанк (вход, возвращённый как есть) — не результат
        pairs = self._owned_pairs(chunk, owner)
        if pairs is None:
            return chunk
        if isinstance(chunk, TextChunk):
            fresh = TextChunk(chunk.text, type_hint=chunk.type_hint, extension=chunk.extension, id_tail=chunk.custom_tail)
        else:
            fresh = BinaryChunk(chunk._block, chunk._blocks, type_hint=chunk.type_hint, extension=chunk.extension, id_tail=chunk.custom_tail)
        self._initialize(fresh, pairs)
        return fresh

    @staticmethod
    def _owned_pairs(source, owner):
        """Записи меты результата (сырьё несёт в мете ширину, высоту, кадры — навык effectors §5) с владельцем
        `owner` у ключей, записанных телом эффектора (под ядром или под вызывающим); `None` — таких ключей нет."""
        writers = (KERNEL_IDENTITY, current_identity())
        pairs, changed = [], False
        with acting_as_kernel_scope('multimodal.result_values'):
            entries = source.meta._value_entries_raw()
        for key, value, inherited in entries:
            key_owner = key.owner
            if (not inherited and owner is not None and key.area != AREA_GLOBAL
                    and key_owner in writers and key_owner != owner):
                key_owner, changed = owner, True
            pairs.append((key.area, key.name, key_owner, value))
        return tuple(pairs) if changed or isinstance(source, DetachedBinaryChunk) else None

    @staticmethod
    def _initialize(chunk, pairs):
        if pairs:
            with acting_as_kernel_scope('multimodal.adopt_result'):
                chunk.meta.initialize_raw(pairs)

    def _quantum(self):
        return sync_settings.current().quantum

    def _poke(self):
        """Разбудить ждущего удаления (из любого потока — переходом в поток цикла; цикла нет — ждать некому)."""
        loop = self._kernel.event_loop
        if loop is not None:
            self._changes.set_from_thread(loop)

    def _registry_event(self, event, effector, owner, operation, *, after=False):
        def payload():
            return EffectorRegistryPayload(effector=effector, owner=owner, operation=operation)
        if after:
            return emit_registry_after(self._events, event, payload, self._notify, 'multimodal.veto_ignored')
        return emit_registry_before(self._events, event, payload, EffectorRegistrationError,
                                    f'{operation} эффектора «{effector}»')

    def _require(self, name, *, for_owner):
        key = name.casefold() if isinstance(name, str) else name
        effector = self._registry.get(key)
        if effector is None:
            raise EffectorNotRegisteredError(f'эффектор «{name}» не зарегистрирован')
        identity = current_identity()
        if for_owner and effector.owner != identity:
            raise EffectorRegistrationError(f'эффектор «{key}» принадлежит «{effector.owner}»: удаляет только '
                                            f'владелец, а не «{identity}»')
        return effector

    # --- вход и выход исполнения: ячейка занятости эффектора (`sync/busy_cell.py`; ТЗ 1.15ж, пакет 2.1) ---

    def _enter(self, effector):
        if not effector._state.try_enter():
            raise EffectorExecutionError(f'эффектор «{effector.name}» удаляется или снят: новые запуски запрещены')

    def _leave(self, effector):
        if effector._state.leave():
            self._poke()                       # последний работающий ушёл, а эффектор ждёт снятия

    @staticmethod
    def _running(effector):
        return effector._state.entries

    # --- реестр (атомарные, через ctx) ---

    @atomic_operation('multimodal.register_effector')
    def kernel_register_effector_atomic(self, effector):
        """Зарегистрировать эффектор от имени вызывающего (идентичность из контекста); гейты — `gates`."""
        key = check_effector(effector)
        owner = current_identity()
        if self._registry.contains(key):
            raise EffectorRegistrationError(f'имя эффектора «{key}» занято')
        self._registry_event(BEFORE_REGISTER, key, owner, 'регистрация')
        effector._manager = self
        effector._owner = owner
        effector._state = BusyCell()
        effector._deleters = 0
        effector._alive = True
        if not self._registry.try_add(key, effector):
            effector._alive = False
            raise EffectorRegistrationError(f'имя эффектора «{key}» занято')
        self.generation.increment()
        self._registry_event(AFTER_REGISTER, key, owner, 'регистрация', after=True)
        return effector

    @atomic_operation('multimodal.delete_effector')
    def kernel_delete_effector_atomic(self, name):
        """Удалить сейчас — только владелец; эффектор работает (или открыт его сеанс) → `EffectorInUseError`. Ячейка
        закрывается до снятия (MM-01: вход, начатый до закрытия, либо успел и удаление отказано, либо отвергнут);
        закрытая пустая (выгрузкой или удалением с ожиданием) снимается без ошибки."""
        effector = self._require(name, for_owner=True)
        if effector._state.try_close() == CLOSE_BUSY:
            raise EffectorInUseError(f'эффектор «{effector.name}» работает ({self._running(effector)} '
                                     f'исполнений): удаление с ожиданием — kernel_delete_effector_async')
        self._registry_event(BEFORE_DELETE, effector.name, effector.owner, 'удаление')
        self._remove(effector)
        self._registry_event(AFTER_DELETE, effector.name, effector.owner, 'удаление', after=True)

    def _remove(self, effector):
        effector._state.close()                # снятого не впускать, кем бы он ни был снят
        effector._alive = False
        self._registry.try_remove(effector.name)
        self.generation.increment()

    @atomic_operation('multimodal.mark_deleting')
    def _mark_deleting_atomic(self, name):
        effector = self._require(name, for_owner=True)
        for frame in action_context_snapshot():
            if frame.kind == FRAME_EFFECTOR and frame.entity == effector.name:
                raise EffectorRegistrationError(f'эффектор «{effector.name}» удаляет себя изнутри своего исполнения: '
                                                f'ожидание самого себя не кончится никогда')
        # Закрытая ячейка (чужое удаление с ожиданием или выгрузка владельца) — не ошибка: это удаление
        # присоединяется к ожиданию (вердикт 4.3 к MM-05а); бит снимает отмена последнего из присоединившихся.
        effector._state.close()
        effector._deleters += 1
        return effector

    @atomic_operation('multimodal.unmark_deleting')
    def _unmark_deleting_atomic(self, effector):
        """Удаление отменено: ячейка открывается, когда отменено последнее из присоединившихся; закрытую выгрузкой
        владельца не открывает никто (MM-05б)."""
        effector._deleters -= 1
        if effector._deleters == 0:
            effector._state.reopen()

    @atomic_operation('multimodal.finish_delete')
    def _finish_delete_atomic(self, effector):
        """Снять, когда закрытая ячейка пуста; уже снятый (чужим удалением, выгрузкой) — готово."""
        if not effector.is_alive:
            return True
        if not effector._state.idle_closed:
            return False
        self._remove(effector)
        return True

    async def kernel_delete_effector_async(self, name):
        """С момента вызова новые запуски запрещены; ожидание окончания работающих (открытые сеансы, задачи в пуле) —
        по Правилу 3 квантами; затем снятие. Эффектор уже закрыт (чужим удалением с ожиданием, выгрузкой владельца)
        — присоединение к ожиданию, не ошибка. Отмена ожидания возвращает эффектор в строй, если не осталось других
        ждущих и его не закрыла выгрузка."""
        effector = self._mark_deleting_atomic(name)
        owner = effector.owner
        before = self._events.kernel_emit_non_atomic(BEFORE_DELETE_ASYNC, EffectorRegistryPayload(
            effector=effector.name, owner=owner, operation='асинхронное удаление'))
        if before.vetoed:                       # вето «перед» отменяет удаление (арх 043 §1; ТЗ 1.15ж, пакет 2.3: MM-06)
            self._unmark_deleting_atomic(effector)
            before.raise_if_vetoed(EffectorRegistrationError, f'асинхронное удаление эффектора «{effector.name}»')
        try:
            if not await wait_idle_async(self._kernel, self._changes,
                                         lambda: not self._finish_delete_atomic(effector), quantum=self._quantum()):
                raise RuntimeError(f'ядро завершено во время удаления эффектора «{effector.name}»')
        except asyncio.CancelledError:
            self._unmark_deleting_atomic(effector)
            raise
        self._events.kernel_emit_non_atomic(AFTER_DELETE_ASYNC, EffectorRegistryPayload(
            effector=effector.name, owner=owner, operation='асинхронное удаление'))

    @atomic_operation('multimodal.retire_of')
    def _retire_effectors_of_atomic(self, module):
        """Закрыть выгрузкой ячейки всех эффекторов владельца: новые запуски отклонены, отмена чужого удаления их не
        откроет; вернуть их."""
        identity = identity_of(module)
        retired = []
        for effector in self._registry.values():
            if effector.owner != identity:
                continue
            effector._state.retire()
            retired.append(effector)
        return tuple(retired)

    async def kernel_retire_effectors_of_async(self, module, deadline=None):
        """Выгрузка модуля (ТЗ 1.13 §1 п.9): новые запуски эффекторов владельца запрещены, ожидание окончания
        работающих по Правилу 3 — до `deadline` (момент монотонных часов `sys.time.monotonic`; `None` — пока ядро
        живо). Вернуть, дождались ли: дедлайн вышел или ядро умерло — `False`, двери остаются закрытыми. Эффекторы
        остаются в реестре — их снимает `unload` модуля или менеджер модулей."""
        retired = self._retire_effectors_of_atomic(module)
        return await wait_idle_async(self._kernel, self._changes,
                                     lambda: any(self._running(effector) for effector in retired), deadline,
                                     self._quantum())

    @atomic_operation('multimodal.discard_effector')
    def kernel_discard_effector_atomic(self, name):
        """Снять эффектор владельца несмотря на работающие — только при завершении системы после дедлайна
        ожидания (ТЗ 1.13 §1 п.9)."""
        effector = self._require(name, for_owner=True)
        self._registry_event(BEFORE_DELETE, effector.name, effector.owner, 'принудительное снятие')
        self._remove(effector)
        self._registry_event(AFTER_DELETE, effector.name, effector.owner, 'принудительное снятие', after=True)

    @atomic_operation('multimodal.delete_all_of')
    def kernel_delete_all_effectors_of_atomic(self, module):
        """Страховочная зачистка при выгрузке модуля (зовёт менеджер модулей); вернуть кортеж имён снятых."""
        identity = identity_of(module)
        removed = []
        for effector in self._registry.values():
            if effector.owner == identity:
                self._remove(effector)
                removed.append(effector.name)
                self._notify(SEVERITY_WARNING, 'multimodal.effector_auto_removed',
                             f'эффектор «{effector.name}» модуля «{module}» снят при выгрузке: модуль не снял его сам')
        return tuple(removed)

    @atomic_operation('multimodal.effector_exists')
    def kernel_effector_exists_atomic(self, name):
        return isinstance(name, str) and self._registry.contains(name.casefold())

    @atomic_operation('multimodal.find_effectors')
    def kernel_find_effectors_atomic(self, pattern, max_results=1):
        """Эффекторы по шаблону `?`/`*` (как у актов), не больше `max_results`, в порядке имён."""
        if not isinstance(pattern, str) or not pattern:
            raise ValueError('шаблон поиска эффекторов — непустая строка')
        if isinstance(max_results, bool) or not isinstance(max_results, int) or max_results < 1:
            raise ValueError(f'max_results — целое ≥ 1, получено {max_results!r}')
        pattern = pattern.casefold()
        found = []
        for key, effector in self._registry.items():
            if wildcards.matches(pattern, key):
                found.append(effector)
                if len(found) >= max_results:
                    break
        return tuple(found)

    @atomic_operation('multimodal.get_effectors')
    def kernel_get_effectors_atomic(self):
        return tuple(self._registry.values())

    @atomic_operation('multimodal.get_effector')
    def kernel_get_effector_atomic(self, name):
        """Эффектор по имени (регистр не важен) или `None` — не зарегистрирован. Дверь и для вспомогательных объектов
        подсистемы (маршрутизатор, функции токенов): приватный реестр менеджера они не читают (ТЗ 1.15ж, пакет 4.13:
        MM-12.5)."""
        return self._registry.get(name.casefold()) if isinstance(name, str) else None

    @atomic_operation('multimodal.build_chain')
    def kernel_build_chain_atomic(self, names):
        """Цепочка руками из имён эффекторов — с проверкой совместимости звеньев (как у маршрутизатора)."""
        if isinstance(names, str) or not isinstance(names, (list, tuple)):
            raise EffectorChainError('звенья цепочки — список или кортеж имён эффекторов')
        links = []
        for name in names:
            effector = self.kernel_get_effector_atomic(name)
            if effector is None:
                raise EffectorChainError(f'звено «{name}» не зарегистрировано')
            links.append(effector)
        return EffectorChain(self, links)

    def kernel_find_route_non_atomic(self, source, target, *, max_steps=None, use_analyzers=False,
                                     use_generators=False, synchronous=False, preferred_execution=None):
        """Маршрут преобразования типа `source` в `target` — цепочка (не исполняется). Поиск по графу, кеш, закрепления;
        исполнение — методами цепочки."""
        return self.router.find(source, target, max_steps=max_steps, use_analyzers=use_analyzers,
                                use_generators=use_generators, synchronous=synchronous,
                                preferred_execution=preferred_execution)

    # --- функции токенов (неатомарные: могут дёргать анализаторы произвольной цены) ---

    def kernel_get_chunk_tokens_non_atomic(self, chunk, unknown=UNCOUNTED, *, estimator=None, upper_bound=False):
        """Примерные токены чанка любого типа; не посчитать — `unknown` (по умолчанию −1)."""
        return self.tokens.chunk(chunk, unknown, estimator=estimator, upper_bound=upper_bound)

    def kernel_get_chunks_tokens_non_atomic(self, chunks, fallback=None, *, estimator=None, upper_bound=False):
        """`(сумма посчитанного, кортеж непосчитанных)`; с лямбдой — непосчитанные добираются ею."""
        return self.tokens.chunks(chunks, fallback, estimator=estimator, upper_bound=upper_bound)

    def kernel_get_message_tokens_non_atomic(self, message, fallback=None, *, estimator=None, upper_bound=False):
        return self.tokens.message(message, fallback, estimator=estimator, upper_bound=upper_bound)

    def kernel_get_messages_tokens_non_atomic(self, messages, fallback=None, *, estimator=None, upper_bound=False):
        return self.tokens.messages(messages, fallback, estimator=estimator, upper_bound=upper_bound)

    def cached_chunk_tokens(self, chunk, *, estimator=None, upper_bound=False):
        """Токены чанка из его кеша или `None` — для мгновенного ответа токен-утверждений (ничего не считает)."""
        return self.tokens.cached(chunk, estimator=estimator, upper_bound=upper_bound)

    def estimate_text_tokens(self, text, *, estimator=None, upper_bound=False):
        """Примерные токены строки оценщиком менеджера."""
        return self.tokens.estimate_text(text, estimator=estimator, upper_bound=upper_bound)

    # --- распознавание типа (арх 043 §7а; неатомарная и асинхронная: опрашивают анализаторы) ---

    def kernel_detect_content_type_or_ambiguity_non_atomic(self, chunk, extension=None):
        """Тип бинарного чанка по анализаторам `analyzer_*_is_content`, отвечающим синхронно; `extension` решает спор
        форматов. → `ContentTypeDetection` (подсказка или `None`, кандидаты, неоднозначность)."""
        return self.detection.detect(chunk, extension)

    async def kernel_detect_content_type_or_ambiguity_async(self, chunk, extension=None):
        """То же всеми анализаторами распознавания — синхронными и асинхронными."""
        return await self.detection.detect_async(chunk, extension)

    @atomic_operation('multimodal.normalize_type_hint')
    def kernel_normalize_type_hint_atomic(self, hint):
        """Каноническая нормализация «подсказка типа → фрагмент имени эффектора» (одна на систему)."""
        return normalize_type_hint(hint)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['effectors'] = self._registry.size()
        snapshot['pool'] = self._pool.debug_snapshot() if self._pool is not None else None
        return snapshot
