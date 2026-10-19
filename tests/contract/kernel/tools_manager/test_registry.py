# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.1, п.9, п.10, п.15: гейты регистрации, изменение и удаление тула, включённость, упрощённая
регистрация, описания, чтения по видимости и группам, поиск по шаблону (концепт 044; арх 044 §1–§2, §4–§6;
приложение §1–§2)."""
from kernel.acts.model import PRIVATE
from kernel.tools import (ADDITIONAL_TOOLS_GROUP, KernelToolManager, ToolChanges, ToolDeletingError, ToolInUseError,
                          ToolNotFoundError, ToolRegistrationError)
from tests.contract.kernel.tools_manager._support import (A, DESCRIPTION, ToolsAsyncContractCase, ToolsContractCase,
                                                          as_module, noop_body)


def sync_body(**kwargs):
    return None


class RegistrationGatesTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()

    def test_manager_starts_right_before_multimodal_and_reachable_as_kernel_tools(self):
        # Тулы были последней подсистемой до захода 1.11г; мультимодальность встаёт после них (ТЗ 1.11г §2.5), снимки —
        # после мультимодальности (заход 1.15б, навык `kernel` §3), а менеджер модулей — последним (заход 1.13: загрузка
        # модулей дёргает всё остальное).
        self.assertIsInstance(self.kernel.tools, KernelToolManager)
        self.assertEqual(self.kernel.debug_snapshot()['started'][-4:], ('tools', 'multimodal', 'snapshots', 'modules'))

    def test_sync_body_is_refused(self):
        with self.assertRaises(ToolRegistrationError) as caught:
            self.register(self.kernel, 'read_file', sync_body)
        self.assertIn('async def', str(caught.exception))

    def test_tool_name_and_alias_are_at_most_64_chars(self):
        # Канон v26.55 (арх 044 §2): пересечение лимитов провайдеров (OpenAI — 64); адаптеры имена не переименовывают.
        self.register(self.kernel, 'a' * 64, aliases=('b' * 64,))
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'c' * 65)
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'short_one', aliases=('d' * 65,))
        self.register(self.kernel, 'long_argument', arguments=(A('e' * 92),))

    def test_reserved_argument_name_tool_is_refused(self):
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'read_file', arguments=(A('tool'),))

    def test_kernel_prefix_is_refused_case_insensitively(self):
        for name in ('kernel_read', 'Kernel_Read', 'KERNEL_x'):
            with self.subTest(name=name), self.assertRaises(ToolRegistrationError):
                self.register(self.kernel, name)
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'read_file', aliases=('kernel_alias',))

    def test_descriptions_need_ru_and_en_for_tool_and_every_argument(self):
        for description in ({'ru': 'только русский'}, {'en': 'only english'}, {'ru': '', 'en': 'x'}, 'строка'):
            with self.subTest(description=description), self.assertRaises(ToolRegistrationError):
                self.register(self.kernel, 'read_file', description=description)
        from kernel.tools import ToolArgument
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'read_file', arguments=(ToolArgument('path', 'text', {'en': 'path'}),))
        info = self.register(self.kernel, 'read_file', description={'ru': 'чтение', 'en': 'read', 'de': 'lesen'})
        self.assertEqual(info.describe('de'), 'lesen')
        self.assertEqual(info.describe('fr'), 'read', 'нет языка — откат на английский')
        self.assertEqual(info.describe(), 'read', 'язык не указан — язык системы (en в тестах)')

    def test_every_collision_in_the_single_namespace_is_refused(self):
        self.register(self.kernel, 'read_file', aliases=('open_file',))
        cases = {'имя-имя': dict(name='Read_File'), 'алиас-имя': dict(name='open_file'),
                 'имя-алиас': dict(name='cat', aliases=('READ_FILE',)), 'алиас-алиас': dict(name='cat', aliases=('open_file',))}
        for label, spec in cases.items():
            with self.subTest(label), self.assertRaises(ToolRegistrationError):
                self.register(self.kernel, spec['name'], aliases=spec.get('aliases', ()))
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'cat', aliases=('a', 'A'))          # алиасы попарно различны
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'cat', aliases=('cat',))            # алиас равен имени

    def test_optional_without_group_gets_additional_tools(self):
        info = self.register(self.kernel, 'rare', required=False)
        self.assertEqual(info.group, ADDITIONAL_TOOLS_GROUP)
        self.assertEqual(self.register(self.kernel, 'must').group, None)

    def test_argument_kinds_and_names(self):
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'x', arguments=(A('a', 'binary'),))
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'x', arguments=(A('a'), A('A')))
        info = self.register(self.kernel, 'x', arguments=(A('a'), A('files', 'chunks', optional=True, secret=True)))
        self.assertEqual([(arg.name, arg.kind, arg.optional, arg.secret) for arg in info.arguments],
                         [('a', 'text', False, False), ('files', 'chunks', True, True)])

    def test_timeout_is_declared_and_clamped(self):
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'x', default_timeout=-1)
        with self.assertRaises(ToolRegistrationError):
            self.register(self.kernel, 'x', default_timeout=1.5)
        self.assertEqual(self.register(self.kernel, 'x', default_timeout=2 ** 70).default_timeout, 2 ** 64 - 1)
        self.assertEqual(self.register(self.kernel, 'y').default_timeout, 0)


class ReadsTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()
        self.tools = self.kernel.tools
        self.register(self.kernel, 'read_file', aliases=('open_file', 'cat'), group='files')
        self.register(self.kernel, 'write_file', group='files', required=False)
        self.register(self.kernel, 'secret_tool', visible=False, module='owner')
        self.register(self.kernel, 'send_message')

    def test_find_by_name_first_then_by_alias(self):
        info, by_alias = self.tools.kernel_find_tool_atomic('READ_FILE')
        self.assertEqual((info.name, by_alias), ('read_file', False))
        self.assertIsNone(self.tools.kernel_find_tool_atomic('cat'))
        info, by_alias = self.tools.kernel_find_tool_atomic('cat', include_aliases=True)
        self.assertEqual((info.name, by_alias), ('read_file', True))
        self.assertIsNone(self.tools.kernel_find_tool_atomic('nope', include_aliases=True))

    def test_hidden_tool_is_visible_only_to_its_owner(self):
        names = {info.name for info in self.tools.kernel_get_tools_atomic()}
        self.assertNotIn('secret_tool', names)
        self.assertFalse(self.tools.kernel_tool_exists_atomic('secret_tool'))
        with as_module('owner'):
            self.assertTrue(self.tools.kernel_tool_exists_atomic('secret_tool'))
            self.assertIn('secret_tool', {info.name for info in self.tools.kernel_get_tools_atomic()})

    def test_groups_and_group_info(self):
        self.assertEqual({i.name for i in self.tools.kernel_get_tools_in_group_atomic('files')},
                         {'read_file', 'write_file'})
        group = self.tools.kernel_get_group_info_atomic('files')
        self.assertEqual(group.name, 'files')
        self.assertEqual([i.name for i in group.optional_tools], ['write_file'])
        with self.assertRaises(ToolNotFoundError):
            self.tools.kernel_get_group_info_atomic('nope')

    def test_find_by_wildcard_pattern_not_regex(self):
        self.assertEqual({i.name for i in self.tools.kernel_find_tools_atomic('*_file')}, {'read_file', 'write_file'})
        self.assertEqual({i.name for i in self.tools.kernel_find_tools_atomic('?end_message')}, {'send_message'})
        self.assertEqual(self.tools.kernel_find_tools_atomic('[a-z]*'), ())
        self.assertEqual(len(self.tools.kernel_find_tools_atomic('*', max_results=2)), 2)

    def test_tool_info_hides_the_body_and_is_a_snapshot(self):
        info = self.tools.kernel_get_tool_info_atomic('read_file')
        self.assertFalse(hasattr(info, 'body'))
        self.assertEqual(info.aliases, ('open_file', 'cat'))
        self.assertEqual(info.description, DESCRIPTION)
        with self.assertRaises(ToolNotFoundError):
            self.tools.kernel_get_tool_info_atomic('nope')


class UpdateAndDeleteTest(ToolsAsyncContractCase):
    async def test_update_is_atomic_and_visible_to_new_calls_only(self):
        kernel = self.make_tools_kernel()
        tools = kernel.tools
        seen = []

        async def slow(**kwargs):
            seen.append(tools.kernel_get_tool_info_atomic('slow').describe('en'))
            return 'done'

        self.register(kernel, 'slow', slow)
        room_id, root = self.room(kernel)
        finished = self.collect(kernel, 'tool_activity_finished_atomic')
        activity_id = self.launch(kernel, root, 'slow')
        with as_module('tester'):
            tools.kernel_update_tool_atomic('slow', ToolChanges(description={'ru': 'новое', 'en': 'new'}))
        self.assertEqual(tools.kernel_get_tool_info_atomic('slow').describe('en'), 'new')
        await self.wait_gone(kernel, activity_id)
        self.assertEqual(len(finished), 1, 'тело доработало со старой регистрацией и штатно завершилось')
        for changes in (ToolChanges(name='other'), ToolChanges(aliases=('x',)), ToolChanges(external=True)):
            with self.subTest(changes=changes), self.assertRaises(ToolRegistrationError):
                with as_module('tester'):
                    tools.kernel_update_tool_atomic('slow', changes)
        with as_module('someone_else'), self.assertRaises(ToolRegistrationError):
            tools.kernel_update_tool_atomic('slow', ToolChanges(group='g'))

    async def test_atomic_delete_refuses_while_activities_live_and_lists_them(self):
        kernel = self.make_tools_kernel()
        gate = []

        async def waiting(**kwargs):
            while not gate:
                await self.wait_for(lambda: gate, 0.05)
            return 'ok'

        self.register(kernel, 'waiting', waiting)
        room_id, root = self.room(kernel)
        activity_id = self.launch(kernel, root, 'waiting')
        with as_module('tester'), self.assertRaises(ToolInUseError) as caught:
            kernel.tools.kernel_delete_tool_atomic('waiting')
        self.assertEqual(caught.exception.activity_ids, (activity_id,))
        gate.append(True)
        await self.wait_gone(kernel, activity_id)
        with as_module('tester'):
            kernel.tools.kernel_delete_tool_atomic('waiting')
        self.assertFalse(kernel.tools.kernel_tool_exists_atomic('waiting'))
        with as_module('tester'), self.assertRaises(ToolNotFoundError):
            kernel.tools.kernel_delete_tool_atomic('waiting')

    async def test_async_delete_hides_the_tool_waits_and_can_be_cancelled(self):
        kernel = self.make_tools_kernel()
        tools = kernel.tools
        gate = []

        async def waiting(**kwargs):
            while not gate:
                await self.wait_for(lambda: gate, 0.05)

        self.register(kernel, 'waiting', waiting, aliases=('w',))
        room_id, root = self.room(kernel)
        activity_id = self.launch(kernel, root, 'waiting')
        import asyncio
        with as_module('tester'):
            deleting = asyncio.ensure_future(tools.kernel_delete_tool_async('waiting'))
        await self.wait_for(lambda: not tools.kernel_tool_exists_atomic('waiting'))
        self.assertNotIn('waiting', {i.name for i in tools.kernel_get_tools_atomic()})
        self.assertIsNone(tools.kernel_find_tool_atomic('w', include_aliases=True))
        with self.assertRaises(ToolDeletingError):
            self.launch(kernel, root, 'waiting')
        with self.assertRaises(ToolRegistrationError):
            self.register(kernel, 'w')                     # строки заняты до конца удаления
        with as_module('tester'), self.assertRaises(ToolDeletingError):
            await tools.kernel_delete_tool_async('waiting')
        deleting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await deleting
        self.assertTrue(tools.kernel_tool_exists_atomic('waiting'), 'отмена ожидания возвращает тул в строй')
        with as_module('tester'):
            deleting = asyncio.ensure_future(tools.kernel_delete_tool_async('waiting'))
        gate.append(True)
        await self.wait_gone(kernel, activity_id)
        await deleting
        self.assertFalse(tools.kernel_tool_exists_atomic('waiting'))
        self.register(kernel, 'w')                         # строки свободны

    async def test_cancel_of_a_deletion_does_not_reopen_a_tool_retired_by_unload(self):
        """ТЗ 1.15ж, пакет 2.1 (аналог MM-05б у тулов): ячейка занятости тула, закрытая выгрузкой владельца, не
        открывается отменой начатого раньше удаления с ожиданием."""
        kernel = self.make_tools_kernel()
        tools = kernel.tools
        gate = []

        async def waiting(**kwargs):
            while not gate:
                await self.wait_for(lambda: gate, 0.05)

        self.register(kernel, 'waiting', waiting)
        room_id, root = self.room(kernel)
        activity_id = self.launch(kernel, root, 'waiting')
        import asyncio
        with as_module('tester'):
            deleting = asyncio.ensure_future(tools.kernel_delete_tool_async('waiting'))
        await self.wait_for(lambda: not tools.kernel_tool_exists_atomic('waiting'))
        retiring = asyncio.ensure_future(tools.kernel_retire_tools_of_async('tester', tools.STOP_UNLOADED))
        await asyncio.sleep(0)                              # выгрузка закрыла двери и послала телу отмену
        deleting.cancel()                                   # отмена удаления — раньше, чем тело успело кончиться
        with self.assertRaises(asyncio.CancelledError):
            await deleting
        self.assertFalse(tools.kernel_tool_exists_atomic('waiting'), 'выгрузка закрыла — отмена удаления не открыла')
        with self.assertRaises(ToolDeletingError):
            self.launch(kernel, root, 'waiting')
        gate.append(True)
        await self.wait_gone(kernel, activity_id)
        self.assertTrue(await retiring)

    async def test_veto_before_async_delete_keeps_the_tool(self):
        """ТЗ 1.15ж, пакет 2.3 (аналог MM-06): вето «перед асинхронным удалением» — ошибка, тул в строю."""
        from kernel.events import HandlerResult
        kernel = self.make_tools_kernel()
        self.register(kernel, 'kept')
        self.subscribe(kernel, 'before_kernel_delete_tool_async', lambda payload: HandlerResult.veto('нельзя 1992'))
        with as_module('tester'), self.assertRaises(ToolRegistrationError) as caught:
            await kernel.tools.kernel_delete_tool_async('kept')
        self.assertIn('нельзя 1992', str(caught.exception))
        self.assertTrue(kernel.tools.kernel_tool_exists_atomic('kept'))
        room_id, root = self.room(kernel)
        self.launch(kernel, root, 'kept')

    async def test_disabled_tool_is_visible_but_not_callable(self):
        kernel = self.make_tools_kernel()
        self.register(kernel, 'x')
        room_id, root = self.room(kernel)
        with as_module('tester'):
            kernel.tools.kernel_set_tool_enabled_atomic('x', False)
        self.assertTrue(kernel.tools.kernel_tool_exists_atomic('x'))
        from kernel.tools import ToolDisabledError
        with self.assertRaises(ToolDisabledError):
            self.launch(kernel, root, 'x')
        with as_module('tester'):
            kernel.tools.kernel_set_tool_enabled_atomic('x', True)
        await self.run_tool(kernel, root, 'x')


class SimpleRegistrationTest(ToolsAsyncContractCase):
    async def test_internal_simple_tool_registers_only_the_tool(self):
        kernel = self.make_tools_kernel()

        async def add(a, b):
            return str(int(a) + int(b))

        with as_module('m'):
            registration = kernel.tools.kernel_register_simple_tool_atomic(
                'add', add, DESCRIPTION, (A('a'), A('b')), ('math',), external=False, default_timeout=5)
        self.assertIsNone(registration.act_name)
        meta = dict(registration.tool.meta)
        self.assertNotIn('simple_category', meta)
        room_id, root = self.room(kernel)
        payload = await self.run_tool(kernel, root, 'add', (('a', '2'), ('b', '3')))
        self.assertEqual(payload.outcome, 'result')
        self.assertEqual(len(kernel.acts.kernel_find_acts_atomic('act_for_tool.*', 10)), 0)

    async def test_external_simple_tool_registers_a_private_act_and_marks(self):
        kernel = self.make_tools_kernel()

        async def fetch(url):
            return 'fetched:' + url

        with as_module('m'):
            registration = kernel.tools.kernel_register_simple_tool_atomic(
                'fetch', fetch, DESCRIPTION, (A('url'),), ('net', 'http'), external=True, default_timeout=5,
                compress_prompt='Keep what matters for: {{context}}')
        # Имя авто-акта — по канону имён актов 041 §9 (сегменты через точку; вопрос архитектору: 044 §5 пишет
        # `act_for_tool_<имя>_<суффикс>`, что гейт 041 отвергает).
        self.assertTrue(registration.act_name.startswith('act_for_tool.fetch.'))
        self.assertEqual(len(registration.act_name), len('act_for_tool.fetch.') + 6)
        meta = dict(registration.tool.meta)
        self.assertEqual(meta['simple_category'], ('net', 'http'))
        self.assertEqual(meta['auto_export_mark'], ('net', 'http'))
        self.assertEqual(meta['auto_import_mark'], ('net', 'http'))
        self.assertEqual(meta['compress.result_prompt'], 'Keep what matters for: {{context}}')
        with as_module('m'):
            act = kernel.acts.kernel_get_act_atomic(registration.act_name)
        self.assertEqual(act.visibility, PRIVATE)
        self.assertTrue(registration.tool.external)
        room_id, root = self.room(kernel)
        payload = await self.run_tool(kernel, root, 'fetch', (('url', 'http://x'),))
        self.assertEqual(payload.outcome, 'result')

    def test_act_gate_failure_rolls_the_tool_back(self):
        kernel = self.make_tools_kernel()
        captured = []

        async def closure_body(url):
            return captured

        with as_module('m'), self.assertRaises(ToolRegistrationError):
            kernel.tools.kernel_register_simple_tool_atomic('bad', closure_body, DESCRIPTION, (A('url'),), ('net',),
                                                            external=True, default_timeout=1)
        self.assertFalse(kernel.tools.kernel_tool_exists_atomic('bad'))
        with as_module('m'):
            self.assertEqual(kernel.acts.kernel_find_acts_atomic('act_for_tool.*', 10), ())

    def test_categories_are_required_even_for_internal(self):
        kernel = self.make_tools_kernel()
        with as_module('m'), self.assertRaises(ToolRegistrationError):
            kernel.tools.kernel_register_simple_tool_atomic('x', noop_body, DESCRIPTION, (), (), external=False,
                                                            default_timeout=1)
