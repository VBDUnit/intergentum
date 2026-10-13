# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маршрутизатор эффекторов (концепт и арх 043 §5; ТЗ 1.11г §1 п.21, п.25, §2.6; записка §5).

Строит цепочку, не исполняет её. Маршрутизатор — планировщик, и зовут его только явно (`kernel_find_route_non_atomic`):
эффектор — исполнитель, сам маршрут не строит (вердикт архитектора 1.11г: неявный маршрут мог бы молча запустить
долгую операцию). Граф: узлы — типы контента (и состояния «структура после анализатора»), рёбра —
маршрутизируемые эффекторы: кодировщики, декодировщики, конвертеры; анализаторы (тип → структура) и генераторы
(структура → тип) — только при флагах построения и совместимых схемах. Обработчик ребром не бывает (тип в тот же тип).
Поиск — кратчайший путь (Дейкстра) по ключу `(1000 × число_lossy + Σ cost, число звеньев, кортеж имён)`: при
равной стоимости — меньше звеньев, затем лексикографически по именам; одинаковый вызов на одинаковом реестре даёт
один маршрут независимо от порядка регистрации. Защита от циклов — по построению: путь с повтором типа строго хуже
того же пути без цикла (стоимость не больше, звеньев меньше), поэтому выбран быть не может; один эффектор с
несколькими парами в маршруте может стоять не раз (a → b, затем b → c). Отсечение — доминированием: тип, уже
достигнутый не большим числом звеньев с не большим ключом, дальше не разворачивается (любое продолжение лучше через
прежний путь); поэтому работа — порядка числа рёбер, а не путей, и не растёт квадратично с `max_steps`. Максимум
звеньев — параметр (1–256). Синхронный поиск идёт только по рёбрам, которые могут синхронно.

Закреплённый маршрут (настройка) используется без поиска; невозможен — ошибка, не тихий пересчёт. Исключённые
эффекторы в автомаршрутах невидимы. Маршрут с потерями — WARNING с маршрутом; построенный — INFO. Кеш маршрутов —
словарь слоя `sync/`; запись хранит поколение реестра, снятое ДО поиска, и отдаётся только при совпадении с текущим
(ТЗ 1.15ж, пакет 2.2: MM-02): регистрация или снятие между поиском и записью не теряются — устаревшая запись
безвредна, окна «проверил — записал» нет.
"""
import heapq

from kernel.multimodal.chain import EffectorChain, schemas_compatible
from kernel.multimodal.effectors import KIND_ANALYZER, KIND_CONVERTER, KIND_DECODER, KIND_ENCODER, KIND_GENERATOR
from kernel.multimodal.errors import EffectorChainError, EffectorRouteError
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from sync.collections_concurrent import ConcurrentDict

MAX_STEPS_LIMIT = 256
_STRUCTURE = 'structure'


def parse_pins(entries):
    """Закрепления из настройки: `тип_из|тип_в|эффектор,эффектор` → {(из, в): (имена)}; негодная строка — ошибка."""
    pins = {}
    for entry in entries:
        parts = entry.split('|')
        names = tuple(name.strip().casefold() for name in parts[-1].split(',')) if len(parts) == 3 else ()
        if len(parts) != 3 or not parts[0].strip() or not parts[1].strip() or not all(names):
            raise ValueError(f'закреплённый маршрут {entry!r}: формат «тип_из|тип_в|эффектор,эффектор»')
        pins[(parts[0].strip().casefold(), parts[1].strip().casefold())] = names
    return pins


class EffectorRouter:
    """Маршрутизатор менеджера: `find(...)` → `EffectorChain`; `reset()` — сброс кеша."""

    def __init__(self, manager, settings):
        self._manager = manager
        self._default_steps = settings.multimodal_route_max_steps
        self._pins = parse_pins(settings.multimodal_route_pins)
        self._excluded = frozenset(name.casefold() for name in settings.multimodal_route_excluded)
        self._cache = ConcurrentDict('multimodal.routes')

    def reset(self):
        """Сбросить кеш маршрутов (диагностика и тесты): поиск по текущему реестру и так не видит чужих поколений."""
        self._cache.clear()

    def find(self, source, target, *, max_steps=None, use_analyzers=False, use_generators=False, synchronous=False,
             preferred_execution=None):
        if not isinstance(source, str) or not isinstance(target, str) or not source or not target:
            raise EffectorRouteError('маршрут ищется между подсказками типов — непустыми строками')
        source, target = source.casefold(), target.casefold()
        if source == target:
            # Вердикт 4.6 (а), ТЗ 1.15ж, пакет 4.13 (MM-12.1): преобразовывать нечего — петля a→b→a маршрутом не
            # считается, вызывающему — ошибка, а не цепочка.
            raise EffectorRouteError(f'маршрут {source} → {target}: тип источника и цели один — преобразовывать нечего')
        steps = self._default_steps if max_steps is None else max_steps
        if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= MAX_STEPS_LIMIT:
            raise EffectorRouteError(f'максимум звеньев маршрута — 1..{MAX_STEPS_LIMIT}, получено {steps!r}')
        pinned = self._pins.get((source, target))
        if pinned is not None:
            return self._pinned(source, target, pinned, synchronous, preferred_execution)
        key = (source, target, steps, bool(use_analyzers), bool(use_generators), bool(synchronous), preferred_execution)
        generation = self._manager.generation.get()
        found, entry = self._cache.try_get(key)
        if found and entry[0] == generation:
            names = entry[1]
        else:
            names = self._search(source, target, steps, use_analyzers, use_generators, synchronous, preferred_execution)
            self._cache.set(key, (generation, names))
            self._announce(source, target, names)
        return self._chain(names)

    def _chain(self, names):
        links = []
        for name in names:
            effector = self._manager.kernel_get_effector_atomic(name)
            if effector is None:
                raise EffectorRouteError(f'звено маршрута «{name}» снято')
            links.append(effector)
        try:
            return EffectorChain(self._manager, links)
        except EffectorChainError as error:
            raise EffectorRouteError(str(error)) from error

    def _pinned(self, source, target, names, synchronous, preferred):
        try:
            chain = self._chain(names)
        except EffectorRouteError as error:
            raise EffectorRouteError(f'закреплённый маршрут {source} → {target} ({", ".join(names)}) невозможен: '
                                     f'{error} — тихого пересчёта нет') from error
        if synchronous and not chain.can_run_sync(preferred):
            raise EffectorRouteError(f'закреплённый маршрут {source} → {target} синхронно не исполняется')
        return chain

    def _announce(self, source, target, names):
        effectors = [self._manager.kernel_get_effector_atomic(name) for name in names]
        lossy = [effector.name for effector in effectors if effector is not None and effector.lossy]
        text = f'{source} → {target}: {" → ".join(names)}'
        self._manager._notify(SEVERITY_INFO, 'multimodal.route_built', text)
        if lossy:
            self._manager._notify(SEVERITY_WARNING, 'multimodal.lossy_route',
                                  f'маршрут с потерями (пути без потерь нет): {text}; с потерями — {", ".join(lossy)}')

    # --- граф и поиск ---

    def _edges(self, use_analyzers, use_generators, synchronous, preferred):
        """Рёбра графа: `{узел: [(узел_назначения, эффектор), …]}` по снимку реестра."""
        kinds = {KIND_ENCODER, KIND_DECODER, KIND_CONVERTER}
        if use_analyzers:
            kinds.add(KIND_ANALYZER)
        if use_generators:
            kinds.add(KIND_GENERATOR)
        effectors = [e for e in self._manager.kernel_get_effectors_atomic()
                     if e.routable and e.KIND in kinds and e.name not in self._excluded and e.is_alive
                     and (not synchronous or e.can_run_sync(preferred))]
        analyzers = [e for e in effectors if e.KIND == KIND_ANALYZER]
        edges = {}
        for effector in effectors:
            if effector.KIND == KIND_CONVERTER:
                pairs = effector.pairs.items()
            elif effector.KIND == KIND_ANALYZER:
                pairs = [(source, (_STRUCTURE, effector.name)) for source in effector.input_types]
            elif effector.KIND == KIND_GENERATOR:
                pairs = [((_STRUCTURE, analyzer.name), target) for analyzer in analyzers
                         if schemas_compatible(analyzer.output_schema, effector.input_schema)
                         for target in effector.output_types]
            else:
                pairs = [(source, target) for source in effector.input_types for target in effector.output_types]
            for source, target in pairs:
                edges.setdefault(source, []).append((target, effector))
        return edges

    def _search(self, source, target, steps, use_analyzers, use_generators, synchronous, preferred):
        edges = self._edges(use_analyzers, use_generators, synchronous, preferred)
        heap = [(0, 0, (), source)]
        reached = {}                              # тип → наименьшее число звеньев, с которым он развёрнут
        while heap:
            cost, hops, names, node = heapq.heappop(heap)
            if node == target and names:
                return names
            known = reached.get(node)
            if known is not None and known <= hops:
                continue                          # доминирован: тот же тип раньше — дешевле или равно и короче
            reached[node] = hops
            if hops >= steps:
                continue
            for following, effector in edges.get(node, ()):
                if following != node:             # пара «тип → тот же тип» маршруту ничего не даёт
                    step = 1000 * bool(effector.lossy) + effector.cost
                    heapq.heappush(heap, (cost + step, hops + 1, names + (effector.name,), following))
        raise EffectorRouteError(f'маршрута {source} → {target} нет (не больше {steps} звеньев'
                                 f'{", синхронно" if synchronous else ""}'
                                 f'{", с анализаторами" if use_analyzers else ""}'
                                 f'{", с генераторами" if use_generators else ""})')
