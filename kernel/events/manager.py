# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelEventManager` — реестр типов событий, подписки, эмит (концепт 050; арх 050; навык `events-manager`).

Догмы компонента: менеджер не знает семантики ни одного события (нагрузку собирает эмитент, реакции пишут
модули); форма подписки — свойство подписчика; синхронный обработчик исполняется в контексте эмитента
(под тем же `KernelLock` по реентерабельности либо без замка); ноль подписчиков — почти ноль цены; вето
— не тихий дроп. Эмитов два (арх 050 §1, вердикт «две отдельные функции»): `kernel_emit_atomic` берёт
замок декоратором и принимает только типы со скоупом «под замком»; `kernel_emit_non_atomic` замка не берёт,
принимает только типы «вне замка» и из-под замка не зовётся. Постфикс типа совпадает с постфиксом эмита.

Горячий путь (арх 050 §4): реестр типов публикуется неизменяемым словарём-снимком, который подменяется
целиком при каждой регистрации (регистрация — атомарная операция); эмит читает снимок без замков, а
«ноль подписчиков» — одно сравнение опубликованного счётчика. Списки подписок — кортежи, подменяемые целиком.

Шесть шагов эмита (навык §4): счётчик подписчиков → каскад (глубина, хвост, детектор повторений) →
синхронная фаза (приоритет, анти-эхо, кадр и флаг на каждый обработчик, исключения наверх) →
прерывание по критичности → вето и подмена → асинхронная фаза задачами через обёртку слоя `sync/`
со снимком контекста. До сигнала «цикл запущен» асинхронные обработчики копятся и стравливаются по
порядку (вердикт архитектора, 1.4).
"""
import asyncio
import dataclasses
import inspect
import re

from kernel import system_acts
from kernel.acts import scope as acts_scope
from kernel.action_context import (ActionFrame, FRAME_HANDLER, FRAME_TASK, KERNEL_IDENTITY, action_context_snapshot,
                                   current_identity, frame_scope, identity_of)
from kernel.atomic import (atomic_operation, current_operation_name, detached_context, in_act_body,
                           in_atomic_operation, sync_handler_scope)
from kernel.errors.names import ERROR_EVENT_NAMES
from kernel.events.cascade import cascade_step, find_cascade_ring
from kernel.events.declared import declared_event_kinds, declared_operation_events
from kernel.events.errors import (EventCascadeError, EventKindError, EventScopeError, PayloadSubstitutionError,
                                  SubscriptionError, SubscriptionRingError)
from kernel.events.model import (EMPTY_RESULT, FORM_ASYNC_TASK, FORM_SYNC, FORMS, SCOPE_UNDER_LOCK, SCOPES,
                                 EmitResult, EventKind, EventPayload, HandlerResult, Subscription, scope_of_name)
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from sync.atomic import Atomic
from kernel.registry import EntityRegistry
from sync.collections_concurrent import ConcurrentDict
from sync.collections_rw import ReadWriteDict, ReadWriteList
from kernel.tasks import schedule_or_defer_kernel_task
from sync.tasks import TaskHandle

#: Имя типа события — английский snake_case в casefold (арх 050 §2); шаблон статичный, из кода.
_NAME = re.compile(r'^[a-z][a-z0-9_]*$')
#: Владелец регистраций самого ядра (типы подсистем, подписки ядра), когда в контексте нет модуля.
#: Кадр, по которому считается эхо: обработчик модуля X этого же события уже в стеке (арх 050 §3.1);
#: форма обработчика роли не играет — асинхронный отличается кадром «задача» ниже по стеку (арх 040 §2.1).


class _KindState:
    """Тип события и его подписки: список (RW) + пересобранные отсортированные снимки + счётчик."""

    __slots__ = ('kind', 'subs', 'sync_view', 'async_view', 'total')

    def __init__(self, kind):
        self.kind = kind
        self.subs = ReadWriteList(f'events.subs:{kind.name}')
        self.sync_view = ()
        self.async_view = ()
        self.total = 0

    def rebuild(self):
        """Под `KernelLock` (мутация подписок — атомарная операция): снимки — кортежи, подмена ссылки атомарна.

        Порядок публикации — семантика: сначала кортежи, потом счётчик; читатель, увидевший ненулевой
        счётчик, видит уже новые кортежи (happens-before по присваиванию в одном потоке под замком)."""
        subs = sorted(self.subs.snapshot(), key=lambda s: (-s.priority, s.owner.casefold(), s.order))
        self.sync_view = tuple(s for s in subs if s.form == FORM_SYNC)
        self.async_view = tuple(s for s in subs if s.form == FORM_ASYNC_TASK)
        self.total = len(subs)


def _default_criticality(owner):
    return False


class KernelEventManager(KernelSubsystem):
    """Подсистема событий: типы, подписки, эмит; `KernelLock` не берёт — наследует контекст эмитента."""

    def __init__(self, kernel):
        super().__init__(kernel, 'events')
        self._kinds = EntityRegistry('events.kinds')              # имя типа → `_KindState`; снимок публикует реестр
        self._by_id = ReadWriteDict('events.subscriptions')
        self._ids = Atomic(0)
        self._criticality = _default_criticality
        self._limit = kernel.settings.event_cascade_limit
        # Счётчики диагностики (арх 050 §1): не подписки, а Interlocked-счётчики.
        self._emits = Atomic(0)
        self._vetoes = Atomic(0)
        self._stops = Atomic(0)
        self._cascades_cut = Atomic(0)
        self._substitutions = Atomic(0)
        self._echoes = Atomic(0)
        # Живые задачи асинхронных обработчиков: номер → (владелец, ручка); владельцы, чьи обработчики закрыты
        # выгрузкой (запуск 27.10: обработчик переживал выгрузку модуля и шёл через погашенный контекст).
        self._in_flight = ConcurrentDict('events.async_in_flight')
        self._in_flight_ids = Atomic(0)
        self._closed_owners = ConcurrentDict('events.closed_owners')

    def _start(self):
        # Производные типы объявленных операций: скоуп из постфикса операции, владелец — ядро.
        for name, scope, operation in declared_operation_events():
            self._kinds.try_add(name, _KindState(EventKind(name, f'производное событие операции {operation}',
                                                           KERNEL_IDENTITY, scope)))
        # Смысловые типы, объявленные на уровне процесса подсистемами, стартующими раньше (акты; арх 041 §7).
        for name, scope, description in declared_event_kinds():
            self._kinds.try_add(name, _KindState(EventKind(name, description, KERNEL_IDENTITY, scope)))

    # --- служебное ---

    def set_owner_criticality_resolver(self, resolver):
        """Источник критичности владельца подписки (табель модулей, 060) — ставит менеджер модулей в `_start()`."""
        if not callable(resolver):
            raise TypeError('resolver — вызываемый «владелец → критичен ли»')
        self._criticality = resolver

    def close_handlers_of(self, owner, spare=None):
        """Выгрузка владельца (арх 060 «Выгрузка при завершении системы»): его асинхронные обработчики закрыты —
        поставленные, но не начатые, выходят первой строкой; идущие получают отмену, кроме задачи `spare` (в ней идёт
        сама выгрузка: обработчик владельца позвал остановку системы). Вернуть ручки отменённых — дождаться их конца
        решает вызывающий (менеджер модулей)."""
        self._closed_owners.set(owner, True)
        handles = tuple(handle for (who, handle) in self._in_flight.values_snapshot()
                        if who == owner and (spare is None or handle.task is not spare))
        for handle in handles:
            handle.cancel()
        return handles

    def pending_async_count(self):
        """Сколько задач ждёт сигнала «цикл запущен» — очередь отложенных ядра (дверь `kernel/tasks.py`)."""
        return self._kernel.deferred_tasks_count()

    def has_subscribers(self, name):
        """Есть ли подписчики у типа — чтение опубликованного снимка без замков (горячий путь эмитентов)."""
        state = self._kinds.get(name)
        if state is None:
            raise KeyError(f'типа события «{name}» нет в реестре: тип регистрируют раньше подписчиков и эмитентов')
        return state.total > 0

    @staticmethod
    def _owner():
        return current_identity()

    def _state(self, name):
        state = self._kinds.get(name)
        if state is None:
            raise KeyError(f'типа события «{name}» нет в реестре: тип регистрируют раньше подписчиков и эмитентов')
        return state

    # --- реестр типов ---

    @atomic_operation('events.register_kind')
    def kernel_register_event_kind_atomic(self, name, description, scope):
        """Завести тип события: имя casefold snake_case с постфиксом скоупа; скоуп обязателен и совпадает с постфиксом."""
        if not isinstance(name, str) or not _NAME.match(name):
            raise EventKindError(f'имя типа события — английский snake_case в нижнем регистре, получено {name!r}')
        by_name = scope_of_name(name)
        if by_name is None:
            raise EventKindError(f'имя типа события «{name}» без постфикса скоупа (_atomic/_long_atomic/_non_atomic/_async)')
        if scope not in SCOPES:
            raise EventKindError(f'скоуп типа «{name}» обязателен: {SCOPES}; получено {scope!r}')
        if scope != by_name:
            raise EventKindError(f'скоуп «{scope}» не согласован с постфиксом имени «{name}» (по имени — «{by_name}»)')
        if not isinstance(description, str):
            raise EventKindError(f'описание типа «{name}» — строка')
        kind = EventKind(name, description, self._owner(), scope)
        if not self._kinds.try_add(name, _KindState(kind)):
            raise EventKindError(f'тип события «{name}» уже зарегистрирован (владелец «{self._state(name).kind.owner}»)')
        return kind

    @atomic_operation('events.delete_kind')
    def kernel_delete_event_kind_atomic(self, name):
        """Снять свой тип события (порядок `unload`: модуль снимает типы сам, навык `modules` §5): `True` — был,
        `False` — уже нет; чужой или ядерный — ошибка; подписки на него снимаются с предупреждением по каждой."""
        key = name.casefold() if isinstance(name, str) else None
        state = self._kinds.get(key) if key is not None else None
        if state is None:
            return False
        owner = self._owner()
        if state.kind.owner != owner:
            raise EventKindError(f'тип события «{name}» принадлежит «{state.kind.owner}», снимает «{owner}»: '
                                 f'чужие типы не снимают')
        return bool(self.kernel_delete_event_kinds_of_atomic(owner, (key,)))

    @atomic_operation('events.delete_kinds_of')
    def kernel_delete_event_kinds_of_atomic(self, module, names=None):
        """Снять типы событий владельца (выгрузка модуля, 060: тип живёт, пока жив владелец): все или только
        `names`; подписки на них снимаются с предупреждением по каждой; вернуть число снятых типов."""
        identity = identity_of(module)
        wanted = None if names is None else {name.casefold() for name in names}
        removed = self._kinds.remove_where(lambda name, state: state.kind.owner == identity
                                           and (wanted is None or name in wanted))
        for name, state in removed:
            for sub in state.subs.snapshot():
                self._remove(sub, state=state)          # одна дорожка снятия подписки (ТЗ 1.15ж, пакет 2.13)
                self._notify(SEVERITY_WARNING, 'events.subscription_auto_removed',
                             f'подписка {sub.id} модуля «{sub.owner}» на «{name}» снята: тип события снят вместе с '
                             f'его владельцем «{module}»')
        return len(removed)

    @atomic_operation('events.kind_exists')
    def kernel_event_kind_exists_atomic(self, name):
        return self._kinds.contains(name)

    @atomic_operation('events.get_kinds')
    def kernel_get_event_kinds_atomic(self):
        return tuple(state.kind for state in self._kinds.values())

    # --- подписки ---

    @atomic_operation('events.subscribe')
    def kernel_subscribe_atomic(self, name, handler, form, priority=0, emits=()):
        """Подписка: владелец из контекста; не идемпотентна; форма ↔ класс обработчика; `emits`-граф без синхронных колец."""
        state = self._kinds.get(name)
        if state is None:
            raise SubscriptionError(f'подписка на несуществующий тип «{name}»: тип регистрируют раньше подписчиков')
        if not callable(handler):
            raise SubscriptionError(f'обработчик события «{name}» — вызываемый, получено {type(handler).__name__}')
        if form not in FORMS:
            raise SubscriptionError(f'форма подписки — одна из {FORMS}, получено {form!r}')
        is_coroutine = inspect.iscoroutinefunction(handler)
        if form == FORM_SYNC and is_coroutine:
            raise SubscriptionError(f'синхронная подписка на «{name}» с async def обработчиком {handler.__name__}')
        if form == FORM_ASYNC_TASK and not is_coroutine:
            raise SubscriptionError(f'асинхронная подписка на «{name}» с синхронным обработчиком {handler.__name__}')
        if not isinstance(priority, int) or isinstance(priority, bool):
            raise SubscriptionError(f'приоритет — знаковое целое, получено {priority!r}')
        emits = tuple(emits)
        for emitted in emits:
            if not self._kinds.contains(emitted):
                raise SubscriptionError(f'в emits подписки на «{name}» назван несуществующий тип «{emitted}»')
        owner = self._owner()
        self._closed_owners.try_remove(owner)          # новая подписка владельца — новая жизнь его обработчиков
        if any(sub.handler is handler for sub in state.subs.snapshot()):
            raise SubscriptionError(f'обработчик {handler.__name__} уже подписан на «{name}» (владелец «{owner}»): '
                                    f'подписка не идемпотентна — двойное срабатывание не должно прятаться')
        self._check_ring(name, emits, form == FORM_SYNC, owner)
        order = self._ids.increment() + 1
        sub = Subscription(id=f'sub_{order}', event=name, form=form, priority=priority, handler=handler,
                           owner=owner, critical=bool(self._criticality(owner)), emits=emits, order=order)
        state.subs.append(sub)
        self._by_id.set(sub.id, sub)
        state.rebuild()
        return sub.id

    def _edges(self):
        """Граф `emits`: событие → ((событие, синхронное ребро?, владелец подписки), …) по всем подпискам."""
        edges = {}
        for sub in self._by_id.values_snapshot():
            for emitted in sub.emits:
                edges.setdefault(sub.event, []).append((emitted, sub.form == FORM_SYNC, sub.owner))
        return edges

    def _check_ring(self, name, emits, candidate_sync, owner):
        """Кольцо через синхронные рёбра с ребром чужого модуля → отказ с распечаткой; через асинхронные —
        предупреждение. Синхронное кольцо целиком из подписок самого `owner` проходит: в работе его обрывает анти-эхо
        (обработчик этого модуля на этом событии уже в стеке) — ТЗ `TZ_kernel_events_own_ring`."""
        if not emits:
            return
        edges = self._edges()
        ring = self._find_path(edges, emits, name, sync_only=True, foreign_to=owner) if candidate_sync else None
        if ring is not None:
            text = ' → '.join((name,) + ring)
            raise SubscriptionRingError((name,) + ring, f'подписка «{owner}» на «{name}» замыкает синхронное кольцо: {text}')
        ring = self._find_path(edges, emits, name, sync_only=False, via_async=True, candidate_sync=candidate_sync)
        if ring is not None:
            text = ' → '.join((name,) + ring)
            self._notify(SEVERITY_WARNING, 'events.emits_ring_async',
                         f'подписка «{owner}» на «{name}» замыкает кольцо через асинхронное ребро: {text} — легально, если затухает')

    @staticmethod
    def _find_path(edges, starts, target, *, sync_only, foreign_to=None, via_async=False, candidate_sync=True):
        """Путь от любого из `starts` к `target` по рёбрам (только синхронным или любым) или `None`. С `foreign_to` —
        только путь, где хотя бы одно ребро — подписка другого владельца (рёбра из `starts` — самого `foreign_to`);
        с `via_async` — только путь хотя бы через одно асинхронное ребро (ребро кандидата — по его форме)."""
        for start in starts:
            stack = [(start, (start,), foreign_to is None, not via_async or not candidate_sync)]
            seen = set()
            while stack:
                node, path, foreign, crossed = stack.pop()
                if node == target and foreign and crossed:
                    return path
                if (node, foreign, crossed) in seen:
                    continue
                seen.add((node, foreign, crossed))
                for nxt, is_sync, edge_owner in edges.get(node, ()):
                    if sync_only and not is_sync:
                        continue
                    stack.append((nxt, path + (nxt,), foreign or edge_owner != foreign_to, crossed or not is_sync))
        return None

    @atomic_operation('events.unsubscribe')
    def kernel_unsubscribe_atomic(self, subscription_id):
        """Отписка владельцем; `True` — была, `False` — уже снята (без шума); чужая — ошибка."""
        found, sub = self._by_id.try_get(subscription_id)
        if not found:
            return False
        owner = self._owner()
        if sub.owner != owner:
            raise SubscriptionError(f'подписка {subscription_id} принадлежит «{sub.owner}», снимает «{owner}»: чужие не снимают')
        self._remove(sub)
        return True

    def _remove(self, sub, *, state=None):
        """Снять подписку со всех индексов. `state` — состояние уже снятого типа (снятие типа с владельцем):
        перестраивать его порядок незачем — тип ушёл целиком."""
        removed_kind = state is not None
        state = state if removed_kind else self._state(sub.event)
        state.subs.remove_first_where(lambda s: s.id == sub.id)
        self._by_id.try_remove(sub.id)
        if not removed_kind:
            state.rebuild()

    @atomic_operation('events.unsubscribe_all_of')
    def kernel_unsubscribe_all_of_atomic(self, owner):
        """Автоснятие при выгрузке модуля (060): снять всё владельца, предупреждение по каждой; вернуть число."""
        removed = 0
        identity = identity_of(owner)
        for sub in self._by_id.values_snapshot():
            if sub.owner != identity:
                continue
            self._remove(sub)
            removed += 1
            self._notify(SEVERITY_WARNING, 'events.subscription_auto_removed',
                         f'подписка {sub.id} модуля «{owner}» на «{sub.event}» ({sub.form}) снята ядром: модуль не снял её сам')
        return removed

    @atomic_operation('events.get_subscriptions')
    def kernel_get_subscriptions_atomic(self, name):
        state = self._state(name)
        return state.sync_view + state.async_view

    # --- эмит ---

    @atomic_operation('events.emit')
    def kernel_emit_atomic(self, name, payload):
        """Эмит события «под замком»: замок берёт декоратор (из атомарной операции — реентерабельно)."""
        if not isinstance(payload, EventPayload):
            # Проверка типа не откладывается до первого подписчика: ошибка эмитента диагностируется сразу (§4).
            raise TypeError(f'нагрузка события «{name}» — EventPayload, получено {type(payload).__name__}')
        return self._emit(name, payload, None, True)

    @atomic_operation('events.emit_lazy')
    def kernel_emit_lazy_atomic(self, name, factory):
        """Эмит «под замком» с ленивой сборкой нагрузки: фабрика зовётся только при наличии подписчиков."""
        if not callable(factory):
            raise TypeError(f'фабрика нагрузки события «{name}» — вызываемая')
        return self._emit(name, None, factory, True)

    def kernel_emit_non_atomic(self, name, payload):
        """Эмит события «вне замка»: без замка, в потоке или задаче эмитента; из-под замка не зовётся."""
        if not isinstance(payload, EventPayload):
            raise TypeError(f'нагрузка события «{name}» — EventPayload, получено {type(payload).__name__}')
        return self._emit(name, payload, None, False)

    def kernel_emit_lazy_non_atomic(self, name, factory):
        """Эмит «вне замка» с ленивой сборкой нагрузки."""
        if not callable(factory):
            raise TypeError(f'фабрика нагрузки события «{name}» — вызываемая')
        return self._emit(name, None, factory, False)

    def _emit(self, name, payload, factory, locked):
        # Шаг 0 — снимок реестра без замка; постфикс типа обязан совпадать с классом эмита (арх 050 §1–§2);
        # неатомарный эмит из-под замка — нарушение класса (линтер и здесь).
        state = self._kinds.get(name)
        if state is None:
            raise KeyError(f'типа события «{name}» нет в реестре: тип регистрируют раньше подписчиков и эмитентов')
        if (state.kind.scope == SCOPE_UNDER_LOCK) != locked:
            emit = 'kernel_emit_atomic (под замком)' if locked else 'kernel_emit_non_atomic (вне замка)'
            raise EventScopeError(f'событие «{name}» со скоупом «{state.kind.scope}» эмитится через {emit}: '
                                  f'постфикс типа и класс эмита обязаны совпадать (арх 050 §1)')
        if not locked and in_atomic_operation():
            raise EventScopeError(f'kernel_emit_non_atomic(«{name}») позван из-под замка ядра (операция '
                                  f'«{current_operation_name()}»): неатомарное из атомарного не зовётся')
        body = in_act_body()
        if body is not None:
            # Тело акта общается только с аргументами, карантином и внешним миром (концепт 041): событий изнутри
            # тела не существует — одна пара на границе акта; гейт — код, не конвенция.
            raise EventScopeError(f'эмит события «{name}» из тела акта «{body}»: событий изнутри тела акта не '
                                  f'существует — одна пара «перед/после» на границе акта (арх 041 §7)')
        # Шаг 1 — счётчик подписчиков: ноль → выход без аллокаций, фабрика не вызвана.
        if state.total == 0:
            return EMPTY_RESULT
        self._emits.increment()
        if factory is not None:
            payload = factory()
            if not isinstance(payload, EventPayload):
                raise TypeError(f'фабрика нагрузки события «{name}» вернула {type(payload).__name__}, не EventPayload')
        payload = dataclasses.replace(payload, event=name, initiator=current_identity(), time=system_acts.local_datetime())
        # Шаг 2 — каскад: глубина и хвост в контексте, порог и детектор повторений; `finally` внутри `with`.
        with cascade_step(name) as step:
            # «Ошибка доложена» детектор не рвёт: доклад рождается и на обрыве каскада (глубже порога он уже), а его
            # обработчик, упав, не получит событие снова — анти-эхо (050), поэтому кольца у него нет по построению.
            exempt = name in ERROR_EVENT_NAMES
            if step.depth > self._limit and not exempt:
                self._cascades_cut.increment()
                text = (f'каскад событий глубже порога {self._limit}: глубина {step.depth}, цепочка '
                        f'{" → ".join(step.tail)}')
                self._cascade_cut(name, EventCascadeError(text, step.depth, step.tail))
            ring = None if exempt else find_cascade_ring(step.tail)
            if ring is not None:
                self._cascades_cut.increment()
                text = (f'повтор в цепочке событий: блок {" → ".join(ring.pattern)} повторился {ring.repeats} раза '
                        f'на глубине {step.depth}: {" → ".join(step.tail)} — кольцо разорвано раньше порога {self._limit}')
                self._cascade_cut(name, EventCascadeError(text, step.depth, step.tail))
            # Шаги 3–5 — синхронная фаза.
            payload, delivered, vetoes, stopped_by, substitutions, echoes = self._sync_phase(state, name, payload)
        # Шаг 6 — асинхронная фаза: задачи со снимком контекста момента эмита (вне синхронной фазы каскада).
        tasks = self._async_phase(state, name, payload, echoes)
        return EmitResult(payload=payload, delivered=tuple(delivered), vetoes=tuple(vetoes), stopped_by=stopped_by,
                          substitutions=tuple(substitutions), echoes=tuple(echoes), tasks=tasks)

    @staticmethod
    def _is_echo(owner, name):
        """Эхо — обработчик `owner` этого события в стеке текущего исполнения: от вершины до ближайшего кадра «задача».
        Ниже него — происхождение задачи (кто её поставил), не исполнение: событие из задачи, поставленной
        обработчиком, ему доставляется (навык `event-handlers` §7 — асинхронное звено рвёт стек)."""
        for frame in reversed(action_context_snapshot()):
            if frame.kind == FRAME_TASK:
                return False
            if frame.kind == FRAME_HANDLER and frame.module == owner and frame.entity == name:
                return True
        return False

    def _sync_phase(self, state, name, payload):
        delivered, vetoes, substitutions, echoes = [], [], [], []
        stopped_by = None
        noncritical_stop = False
        for sub in state.sync_view:
            if noncritical_stop and not sub.critical:
                continue
            if self._is_echo(sub.owner, name):
                echoes.append(sub.owner)
                self._echoes.increment()
                continue
            frame = ActionFrame(kind=FRAME_HANDLER, module=sub.owner, entity=name)
            handler_name = f'{sub.owner}:{getattr(sub.handler, "__name__", "?")}'
            # Антискоуп актов (приложение 1.10 §5, контракт 1.10 сохранён заходом К-4): синхронный обработчик —
            # код другого модуля, ограничение тула, чья операция родила событие, на него не распространяется.
            with frame_scope(frame), sync_handler_scope(handler_name), acts_scope.unrestricted_acts_scope():
                try:
                    result = sub.handler(payload.for_handler())
                    if result is not None and not isinstance(result, HandlerResult):
                        raise TypeError(f'синхронный обработчик «{sub.owner}» события «{name}» вернул '
                                        f'{type(result).__name__}: допустимы None или HandlerResult')
                    substituted = (self._substitute(payload, sub, name, result.substitutions)
                                   if result is not None and result.substitutions else None)
                except EventCascadeError:
                    raise                                 # детектор рвёт цепочку и докладывает сам — эмитенту всегда
                except Exception as error:
                    # Общее правило 080 §2: обработчик упал или нарушил протокол ответа — доклад с владельцем подписки,
                    # в обычном режиме он «не ответил» (без вето и подмены), событие идёт остальным; в строгом —
                    # исключение эмитенту.
                    from kernel.errors.boundary import report_boundary
                    from kernel.errors.kinds import ErrorKind
                    if report_boundary(self._kernel, error, ErrorKind.EVENT_HANDLER_ERROR, culprit=sub.owner,
                                       where=f'синхронный обработчик «{handler_name}» события «{name}»'):
                        continue
                    raise
            delivered.append(sub.owner)
            if result is None:
                continue
            if substituted is not None:
                payload = substituted
                substitutions.append((sub.owner, tuple(result.substitutions)))
                self._substitutions.increment()
            if result.veto_reason is not None:
                vetoes.append((sub.owner, result.veto_reason))
                self._vetoes.increment()
            if result.stopped:
                stopped_by = sub.owner
                self._stops.increment()
                if sub.critical:
                    break                                 # критический стоп — никого дальше
                noncritical_stop = True                   # некритический — критические вызываются всё равно
        return payload, delivered, vetoes, stopped_by, substitutions, echoes

    @staticmethod
    def _substitute(payload, sub, name, fields):
        forbidden = set(fields) - set(type(payload).SUBSTITUTABLE)
        if forbidden:
            raise PayloadSubstitutionError(
                f'обработчик «{sub.owner}» события «{name}» подменяет поля {sorted(forbidden)}, не объявленные '
                f'подменяемыми у {type(payload).__name__} (объявлены: {sorted(type(payload).SUBSTITUTABLE)})')
        return dataclasses.replace(payload, substituted_by=payload.substituted_by + (sub.owner,), **fields)

    def _async_phase(self, state, name, payload, echoes):
        if not state.async_view:
            return ()
        # Снимок контекста момента эмита — один на фазу; флаги замка и обработчика в задачу не едут: эмит из-под
        # замка или из синхронного обработчика иначе запретил бы асинхронному обработчику акты (заход 1.6).
        context = detached_context()
        tasks = []
        for sub in state.async_view:
            if self._is_echo(sub.owner, name):
                echoes.append(sub.owner)
                self._echoes.increment()
                continue
            number = self._in_flight_ids.increment()
            handle = TaskHandle(f'{sub.owner}:{getattr(sub.handler, "__name__", "?")}@{name}',
                                on_done=self._make_done_callback(sub, name, number), handles_failure=True)
            self._in_flight.set(number, (sub.owner, handle))
            # Цикла ещё нет — дверь ядра копит до сигнала «цикл запущен»; есть — ставит; работает без сигнала — прицепляет.
            schedule_or_defer_kernel_task(self._kernel, handle, self._run_handler, (sub, payload, name),
                                          context=context, reason=f'эмите «{name}»')
            tasks.append(handle)
        return tuple(tasks)

    async def _run_handler(self, sub, payload, name):
        if self._closed_owners.contains(sub.owner):
            return EMPTY_RESULT                     # владелец выгружается: работа обработчика бессмысленна
        # Кадр «задача» уже поставлен обёрткой задач ядра; здесь — кадр обработчика (форма читается по стеку).
        with frame_scope(ActionFrame(kind=FRAME_HANDLER, module=sub.owner, entity=name)):
            result = await sub.handler(payload.for_handler())
        if isinstance(result, HandlerResult) and (result.veto_reason is not None or result.substitutions):
            self._notify(SEVERITY_WARNING, 'events.async_result_ignored',
                         f'асинхронный обработчик «{sub.owner}» события «{name}» вернул '
                         f'{"вето" if result.veto_reason is not None else ""}'
                         f'{" и " if result.veto_reason is not None and result.substitutions else ""}'
                         f'{"подмену" if result.substitutions else ""} — игнорировано: из асинхронной формы нельзя')
        return result

    def _make_done_callback(self, sub, name, number):
        def on_done(handle):
            self._in_flight.try_remove(number)
            # Перехват ошибки фоновой задачи (080 слой 2): виновник — владелец подписки; вызывающего у задачи нет —
            # доклад и всё. Ядро без воронки (тесты подсистемы) — оповещение, как до неё. Отмена при выгрузке
            # владельца — не ошибка обработчика.
            if handle.error is None:
                return
            if isinstance(handle.error, asyncio.CancelledError) and self._closed_owners.contains(sub.owner):
                return
            from kernel.errors.boundary import report_boundary
            from kernel.errors.kinds import ErrorKind
            where = f'асинхронный обработчик «{handle.name}» события «{name}»'
            if self._kernel.errors_or_none is None:
                self._notify(SEVERITY_ERROR, 'events.handler_failed',
                             f'{where} упал: {type(handle.error).__name__}: {handle.error}')
                return
            report_boundary(self._kernel, handle.error, ErrorKind.EVENT_HANDLER_ERROR, culprit=sub.owner, where=where)
        return on_done

    def _cascade_cut(self, name, error):
        """Обрыв каскада (050 §5): доклад классом `event_recursion` (виновник — модуль на вершине контекста) и
        исключение эмитенту всегда — политика решает лишь, жить ли дальше (080 §4); ядро без воронки — оповещение,
        как до неё."""
        from kernel.errors.boundary import report_boundary
        from kernel.errors.kinds import ErrorKind
        if self._kernel.errors_or_none is None:
            self._notify(SEVERITY_ERROR, 'events.cascade_exceeded', str(error))
        else:
            report_boundary(self._kernel, error, ErrorKind.EVENT_RECURSION, where=f'эмит события «{name}»')
        raise error

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update({'kinds': self._kinds.size(), 'subscriptions': self._by_id.size(),
                         'pending_async': self.pending_async_count(),
                         'loop_attached': self._kernel.event_loop is not None,
                         'emits': self._emits.get(), 'vetoes': self._vetoes.get(), 'stops': self._stops.get(),
                         'cascades_cut': self._cascades_cut.get(), 'substitutions': self._substitutions.get(),
                         'echoes': self._echoes.get()})
        return snapshot
