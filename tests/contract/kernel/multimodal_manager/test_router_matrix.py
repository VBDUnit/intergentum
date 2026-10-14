# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маршрутизатор против полного перебора и под нагрузкой (ТЗ 1.11г §1 п.21, п.25, §2.6).

Сверка: на сотнях псевдослучайных малых графов (типы, конвертеры с несколькими парами, кодировщики и декодировщики с
несколькими типами входа и выхода, стоимость от нуля, потери, синхронные и асинхронные сеансы) маршрутизатор обязан
выдать ровно то, что даёт перебор всех простых путей (тип в маршруте не повторяется — защита от циклов) длиной до
`max_steps`: минимум по стоимости `1000 × lossy + Σ cost`, при равной — меньше звеньев, затем лексикографически по
именам. «Нет маршрута» — тоже сверяется. Нагрузка: тысячи маршрутизируемых эффекторов и `max_steps` до 256 — поиск
укладывается в доли секунды (не перебор путей: кратчайший путь по состояниям)."""
import itertools

from kernel.multimodal import Analyzer, Converter, Decoder, EffectorRouteError, Encoder, Field, Generator, Schema
from tests._support import world
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module


def oracle(edges, source, target, steps):
    """Перебор всех простых путей: `edges` — список `(имя, из, в, стоимость)`; лучший — по ключу маршрутизатора."""
    by_source = {}
    for edge in edges:
        by_source.setdefault(edge[1], []).append(edge)
    best = None

    def walk(node, visited, names, cost):
        nonlocal best
        if node == target and names:
            key = (cost, len(names), names)
            if best is None or key < best:
                best = key
            return
        if len(names) == steps:
            return
        for name, _, following, step in by_source.get(node, ()):
            if following not in visited:
                walk(following, visited | {following}, names + (name,), cost + step)

    walk(source, {source}, (), 0)
    return None if best is None else best[2]


class RandomGraph:
    def __init__(self, rng, types, effectors, structures=False):
        self.types = [f'test/t{i}' for i in range(types)]
        self.passports, self.edges, self.async_names = [], [], set()
        for index in range(effectors):
            kind = rng.choice(('converter', 'converter', 'encoder', 'decoder'))
            name = f'{kind}_test_e{index:02d}'
            cost, lossy = rng.choice((0, 0, 1, 2, 5, 50)), rng.random() < 0.2
            session = samples.AsyncRetype if rng.random() < 0.2 else samples.Retype
            common = dict(name=name, session=session, routable=True, lossy=lossy, cost=cost,
                          parameters=(Field('to', 'str', default='test/t0'),), max_duration=9.05)
            weight = 1000 * lossy + cost
            if kind == 'converter':
                pairs = {}
                for _ in range(rng.choice((1, 1, 2, 3))):
                    pairs[rng.choice(self.types)] = rng.choice(self.types)
                passport = Converter(pairs=pairs, **common)
                edge_pairs = list(pairs.items())
            else:
                inputs = rng.sample(self.types, rng.choice((1, 2)))
                outputs = rng.sample(self.types, rng.choice((1, 2)))
                extra = dict(lossless_compression=True, lossy_compression=False) if kind == 'encoder' else {}
                cls = Encoder if kind == 'encoder' else Decoder
                passport = cls(input_types=inputs, output_types=outputs, execution='pool_only', **common, **extra)
                edge_pairs = list(itertools.product(inputs, outputs))
                session = samples.AsyncRetype                    # пуловое — синхронно не исполняется
            if session is samples.AsyncRetype:
                self.async_names.add(name)
            self.passports.append(passport)
            self.edges.extend((name, a, b, weight) for a, b in edge_pairs if a != b)
        self.structure_edges = []
        if structures:
            self._structures(rng)

    def _structures(self, rng):
        """Анализаторы (тип → структура) и генераторы (структура → тип) со схемами двух видов: генератор, которому
        нужна ширина, годится только анализатору, который её даёт."""
        schemas = {'wide': Schema((Field('width', 'int'), Field('title', 'str'))), 'narrow': Schema((Field('title', 'str'),))}
        analyzers = []
        for index in range(rng.choice((1, 2, 3))):
            name, schema = f'analyzer_test_s{index}', rng.choice(('wide', 'narrow'))
            inputs, cost = rng.sample(self.types, rng.choice((1, 2))), rng.choice((0, 1, 5))
            self.passports.append(Analyzer(name=name, session=samples.Describe, input_types=inputs, routable=True,
                                           lossy=True, cost=cost, output_schema=schemas[schema], max_duration=9.05))
            analyzers.append((name, schema))
            self.structure_edges.extend(('a', name, t, ('structure', name), 1000 + cost) for t in inputs)
        for index in range(rng.choice((1, 2, 3))):
            name, schema = f'generator_test_g{index}', rng.choice(('wide', 'narrow'))
            outputs, cost = rng.sample(self.types, rng.choice((1, 2))), rng.choice((0, 1, 5))
            self.passports.append(Generator(name=name, session=samples.Painter, output_types=outputs, routable=True,
                                            lossy=True, cost=cost, input_schema=schemas[schema], max_duration=9.05))
            for analyzer, produced in analyzers:
                if schema == 'narrow' or produced == 'wide':
                    self.structure_edges.extend(('g', name, ('structure', analyzer), t, 1000 + cost) for t in outputs)

    def edges_for(self, use_analyzers, use_generators):
        extra = [(name, a, b, w) for role, name, a, b, w in self.structure_edges
                 if (role == 'a' and use_analyzers) or (role == 'g' and use_generators)]
        return self.edges + extra


class RouterMatrixTest(MultimodalAsyncCase):
    def install(self, kernel, graph):
        for passport in graph.passports:
            self.register(kernel, passport)

    def remove(self, kernel, graph):
        with as_module('demo'):
            for passport in graph.passports:
                kernel.multimodal.kernel_delete_effector_atomic(passport.name)

    async def test_router_equals_exhaustive_search_on_random_graphs(self):
        kernel = self.make_kernel()
        rng = world.seeded_random(4311)
        failures, total = [], 0
        for _ in range(150):
            graph = RandomGraph(rng, rng.choice((3, 4, 5, 6)), rng.choice((3, 6, 9, 12)))
            self.install(kernel, graph)
            for source, target in itertools.permutations(graph.types, 2):
                for steps in (1, 2, 3, 4):
                    for synchronous in (False, True):
                        edges = [e for e in graph.edges if not synchronous or e[0] not in graph.async_names]
                        expected = oracle(edges, source, target, steps)
                        total += 1
                        try:
                            got = kernel.multimodal.kernel_find_route_non_atomic(
                                source, target, max_steps=steps, synchronous=synchronous).names
                        except EffectorRouteError:
                            got = None
                        if got != expected:
                            failures.append((source, target, steps, synchronous, got, expected,
                                             sorted(graph.edges)))
            self.remove(kernel, graph)
        if failures:
            source, target, steps, synchronous, got, expected, edges = min(failures, key=lambda f: len(f[6]))
            self.fail(f'расхождений с перебором: {len(failures)} из {total}\n  пример: {source} → {target}, '
                      f'max_steps={steps}, synchronous={synchronous}\n  маршрутизатор: {got}\n  перебор: {expected}\n'
                      f'  рёбра (имя, из, в, стоимость): {edges}')

    async def test_analyzers_and_generators_equal_exhaustive_search(self):
        kernel = self.make_kernel()
        rng = world.seeded_random(9071)
        failures, total = [], 0
        for _ in range(100):
            graph = RandomGraph(rng, rng.choice((3, 4, 5)), rng.choice((2, 4, 6)), structures=True)
            self.install(kernel, graph)
            for source, target in itertools.permutations(graph.types, 2):
                for steps in (2, 3, 4):
                    for flags in ((False, False), (True, False), (True, True)):
                        expected = oracle(graph.edges_for(*flags), source, target, steps)
                        total += 1
                        try:
                            got = kernel.multimodal.kernel_find_route_non_atomic(
                                source, target, max_steps=steps, use_analyzers=flags[0], use_generators=flags[1]).names
                        except EffectorRouteError:
                            got = None
                        if got != expected:
                            failures.append((source, target, steps, flags, got, expected))
            self.remove(kernel, graph)
        self.assertFalse(failures, f'расхождений с перебором: {len(failures)} из {total}; пример: {failures[:1]}')

    async def test_thousands_of_routable_effectors_and_deep_steps(self):
        kernel = self.make_kernel()
        rng = world.seeded_random(77)
        types = [f'test/t{i}' for i in range(200)]
        for index in range(3000):
            pairs = {rng.choice(types): rng.choice(types) for _ in range(rng.choice((1, 2, 3)))}
            self.register(kernel, Converter(name=f'converter_test_n{index:04d}', session=samples.Retype, pairs=pairs,
                                            routable=True, lossy=rng.random() < 0.1, cost=rng.randint(0, 100),
                                            parameters=(Field('to', 'str', default='test/t0'),), max_duration=9.05))
        timings = []
        for steps in (3, 16, 256):
            for source, target in [(rng.choice(types), rng.choice(types)) for _ in range(5)]:
                kernel.multimodal.router.reset()                 # без кеша: каждый поиск — с нуля
                started = world.perf_counter()
                try:
                    kernel.multimodal.kernel_find_route_non_atomic(source, target, max_steps=steps)
                except EffectorRouteError:
                    pass
                timings.append((world.perf_counter() - started, steps))
        worst, steps = max(timings)
        self.assertLess(worst, 2.0, f'поиск маршрута по 3000 эффекторам (max_steps={steps}) — {worst:.2f} с')
