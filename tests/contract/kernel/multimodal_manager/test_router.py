# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.25, §2.6: маршрутизатор — кратчайший путь в графе типов по `1000 × lossy + Σ cost`; маршрут с
потерями — только без пути без потерь и с WARNING; равная стоимость — лексикографически по именам, независимо от
порядка регистрации; синхронный поиск — только синхронные рёбра; закрепление и его невозможность; анализаторы и
генераторы — только по флагам и при совместимых схемах; автоконверт; лимит шагов; кеш сбрасывается регистрацией."""
from kernel.multimodal import (EXECUTION_POOL_ONLY, Analyzer, Converter, EffectorRouteError, Field, Generator,
                               Processor, Schema)
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within


class RouterTest(MultimodalAsyncCase):
    def converter(self, kernel, name, source, target, *, cost=100, lossy=False, routable=True, session=None, **kwargs):
        return self.register(kernel, Converter(name=name, session=session or samples.Retype, pairs={source: target},
                                               parameters=(Field('to', 'str', default=target),), routable=routable,
                                               lossy=lossy, cost=cost, **kwargs, max_duration=9.05))

    def route(self, kernel, source, target, **kwargs):
        return kernel.multimodal.kernel_find_route_non_atomic(source, target, **kwargs)

    async def test_a_route_from_a_type_to_itself_is_an_error(self):
        """Вердикт 4.6 (а), ТЗ 1.15ж, пакет 4.13 (MM-12.1): маршрут «тип → тот же тип» не ищется — петля a→b→a не
        «маршрут», а ошибка вызывающего."""
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b')
        self.converter(kernel, 'converter_test_ba', 'test/b', 'test/a')
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'TEST/A')

    async def test_chain_of_registered_converters(self):
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b')
        self.converter(kernel, 'converter_test_bc', 'test/b', 'test/c')
        route = self.route(kernel, 'test/a', 'test/c')
        self.assertEqual(route.names, ('converter_test_ab', 'converter_test_bc'))
        self.assertEqual((await within(route.run_async(self.text('x', 'test/a')))).text, 'x>test/b>test/c')
        infos = [n for n in kernel.notifications.ring_snapshot() if n.code == 'multimodal.route_built'
                 and n.severity == SEVERITY_INFO]
        self.assertTrue(infos)

    async def test_lossy_only_without_lossless_and_with_warning(self):
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_ac', 'test/a', 'test/c', cost=1, lossy=True)
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b')
        self.converter(kernel, 'converter_test_bc', 'test/b', 'test/c')
        self.assertEqual(self.route(kernel, 'test/a', 'test/c').names, ('converter_test_ab', 'converter_test_bc'))
        with as_module('demo'):
            kernel.multimodal.kernel_delete_effector_atomic('converter_test_bc')
        self.assertEqual(self.route(kernel, 'test/a', 'test/c').names, ('converter_test_ac',))
        warnings = [n for n in kernel.notifications.ring_snapshot() if n.code == 'multimodal.lossy_route'
                    and n.severity == SEVERITY_WARNING]
        self.assertEqual(len(warnings), 1)

    async def test_equal_cost_is_broken_by_names_not_by_registration_order(self):
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_zz', 'test/a', 'test/b')
        self.converter(kernel, 'converter_test_aa', 'test/a', 'test/b')
        self.assertEqual(self.route(kernel, 'test/a', 'test/b').names, ('converter_test_aa',))

    async def test_synchronous_search_uses_only_sync_edges(self):
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_fast', 'test/a', 'test/b', cost=1, session=samples.AsyncRetype)
        self.converter(kernel, 'converter_test_slow', 'test/a', 'test/b', cost=50)
        self.assertEqual(self.route(kernel, 'test/a', 'test/b').names, ('converter_test_fast',))
        sync_route = self.route(kernel, 'test/a', 'test/b', synchronous=True)
        self.assertEqual(sync_route.names, ('converter_test_slow',))
        self.assertTrue(sync_route.can_run_sync())

    async def test_pin_is_used_without_search_and_impossible_pin_is_an_error(self):
        kernel = self.make_kernel(multimodal_route_pins=('test/a|test/c|converter_test_ab,converter_test_bc',))
        self.converter(kernel, 'converter_test_ac', 'test/a', 'test/c', cost=1)
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b')
        self.converter(kernel, 'converter_test_bc', 'test/b', 'test/c')
        self.assertEqual(self.route(kernel, 'test/a', 'test/c').names, ('converter_test_ab', 'converter_test_bc'))
        with as_module('demo'):
            kernel.multimodal.kernel_delete_effector_atomic('converter_test_bc')
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/c')                    # не тихий пересчёт через converter_test_ac

    async def test_excluded_effector_is_not_used(self):
        kernel = self.make_kernel(multimodal_route_excluded=('converter_test_ab',))
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b')
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/b')

    async def test_not_routable_effectors_are_invisible(self):
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b', routable=False)
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/b')

    async def test_analyzers_and_generators_only_by_flags_and_compatible_schemas(self):
        kernel = self.make_kernel()
        self.register(kernel, Analyzer(name='analyzer_test_describe', session=samples.Describe, input_types=('test/a',),
                                       output_schema=Schema((Field('title', 'str'), Field('width', 'int'))),
                                       routable=True, lossy=True, max_duration=9.05))
        self.register(kernel, Generator(name='generator_test_painter', session=samples.Painter,
                                        output_types=('test/z',), routable=True, lossy=True,
                                        input_schema=Schema((Field('title', 'str'), Field('width', 'float'))),
                                        max_duration=9.05))
        self.register(kernel, Generator(name='generator_test_mismatch', session=samples.Painter,
                                        output_types=('test/y',), routable=True, lossy=True,
                                        input_schema=Schema((Field('colour', 'str'),)), max_duration=9.05))
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/z')
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/z', use_analyzers=True)
        route = self.route(kernel, 'test/a', 'test/z', use_analyzers=True, use_generators=True)
        self.assertEqual(route.names, ('analyzer_test_describe', 'generator_test_painter'))
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/y', use_analyzers=True, use_generators=True)   # схемы не сходятся

    async def test_step_limit(self):
        kernel = self.make_kernel()
        for index, (source, target) in enumerate((('a', 'b'), ('b', 'c'), ('c', 'd'), ('d', 'e'))):
            self.converter(kernel, f'converter_test_{source}{target}', f'test/{source}', f'test/{target}')
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/e')                      # умолчание — 3 звена
        self.assertEqual(len(self.route(kernel, 'test/a', 'test/e', max_steps=4).names), 4)
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/e', max_steps=0)

    async def test_cache_is_reset_by_registration(self):
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b', cost=50)
        self.assertEqual(self.route(kernel, 'test/a', 'test/b').names, ('converter_test_ab',))
        self.converter(kernel, 'converter_test_cheap', 'test/a', 'test/b', cost=1)
        self.assertEqual(self.route(kernel, 'test/a', 'test/b').names, ('converter_test_cheap',))

    async def test_effector_never_routes_by_itself_the_caller_builds_the_route(self):
        """Вердикт архитектора 1.11г: эффектор — исполнитель, маршрутизатор — планировщик, и зовут его явно.
        Флага автоконверта нет; чужой тип — ошибка эффектора, маршрутизатор при этом не вызывается ни разу; нужная
        автоматика — явная сборка «маршрут + эффектор» одной цепочкой."""
        kernel = self.make_kernel()
        self.converter(kernel, 'converter_test_ap', 'test/a', 'text/plain')
        with self.assertRaises(TypeError):
            self.processor('processor_text_auto', autoconvert=True)
        with self.assertRaises(TypeError):
            self.analyzer('analyzer_text_auto', input_types=('text/plain',), autoconvert=True)
        upper = self.register(kernel, self.processor())
        size = self.register(kernel, self.analyzer('analyzer_text_size2', session=samples.TextLength,
                                                   input_types=('text/plain',)))
        router = kernel.multimodal.router
        calls = []
        original = router.find
        router.find = lambda *args, **kwargs: calls.append(args) or original(*args, **kwargs)
        try:
            from kernel.multimodal import EffectorExecutionError
            with self.assertRaises(EffectorExecutionError):
                await within(upper.invoke_async(self.text('x', 'test/a')))
            with self.assertRaises(EffectorExecutionError):
                upper.try_invoke(self.text('x', 'test/a'))
            with self.assertRaises(EffectorExecutionError):
                size.try_invoke(self.text('xy', 'test/a'))
            self.assertEqual(calls, [], 'эффектор сам маршрутизатор не зовёт')
        finally:
            router.find = original
        route = self.route(kernel, 'test/a', 'text/plain')
        chain = kernel.multimodal.kernel_build_chain_atomic(route.names + ('processor_text_upper',))
        self.assertEqual((await within(chain.run_async(self.text('x', 'test/a')))).text, 'X>TEXT/PLAIN')
        self.assertEqual(chain.try_run(self.text('x', 'test/a'))[1].text, 'X>TEXT/PLAIN')

    async def test_pool_edges_in_async_routes(self):
        kernel = self.make_kernel()
        self.register(kernel, self.decoder(routable=True, lossy=False))
        route = self.route(kernel, 'test/packed', 'test/raw')
        self.assertFalse(route.can_run_sync())
        result = await within(route.run_async(self.hot_chunk(kernel, b'abc', type_hint='test/packed')))
        self.assertEqual(bytes(result.try_read_all_atomic()), b'cba')


class RegistryGenerationTest(RouterTest):
    """ТЗ 1.15ж, пакет 2.2 (MM-02): кеш маршрутов хранит поколение реестра, при котором маршрут искали, и отдаёт
    запись только при совпадении с текущим — регистрация или снятие между поиском и записью в кеш не теряются."""

    async def test_registration_between_search_and_cache_write_is_not_lost(self):
        kernel = self.make_kernel()
        router = kernel.multimodal.router
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b', cost=50)
        original = router._search
        tripped = []

        def search_then_register(*args):
            names = original(*args)
            if not tripped:
                tripped.append(True)
                self.converter(kernel, 'converter_test_cheap', 'test/a', 'test/b', cost=1)   # между поиском и записью
            return names
        router._search = search_then_register
        self.assertEqual(self.route(kernel, 'test/a', 'test/b').names, ('converter_test_ab',))
        self.assertEqual(self.route(kernel, 'test/a', 'test/b').names, ('converter_test_cheap',),
                         'запись устаревшего поколения не отдаётся: маршрут пересчитан по новому реестру')

    async def test_deletion_between_search_and_cache_write_recomputes_instead_of_a_missing_link(self):
        kernel = self.make_kernel()
        router = kernel.multimodal.router
        self.converter(kernel, 'converter_test_ab', 'test/a', 'test/b', cost=1)
        self.converter(kernel, 'converter_test_ab2', 'test/a', 'test/b', cost=50)
        original = router._search
        tripped = []

        def search_then_delete(*args):
            names = original(*args)
            if not tripped:
                tripped.append(True)
                with as_module('demo'):
                    kernel.multimodal.kernel_delete_effector_atomic('converter_test_ab')
            return names
        router._search = search_then_delete
        with self.assertRaises(EffectorRouteError):
            self.route(kernel, 'test/a', 'test/b')                     # звено снято ровно в этом поиске — честно
        self.assertEqual(self.route(kernel, 'test/a', 'test/b').names, ('converter_test_ab2',),
                         'следующий поиск — пересчёт, а не кешированное «звено снято»')
