# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля базовых тулов, часть «модуль» (ТЗ 2.6 часть II §5): загрузка, 22 регистрации с флагами и таймаутами
по §1 (решения архитектора 27.10: `write_secret_setting`; тулы «написать родителю / потомку» сняты, вместо них
`get_alive_parent_id` и межкомнатный близнец), описания на двух языках, две подписки ожиданий и четыре обработчика
запросов (волн и подписок на них нет), публичные функции, выгрузка без автоснятий."""
from kernel.activities.manager import MESSAGE_ADDED_EVENTS
from kernel.channels import BROADCAST_ARRIVED
from kernel.events import FORM_SYNC
from kernel.modules import FUNCTION_ATOMIC, STATE_LOADED
from tests.stand.basic_tools._support import BEFORE_DELETE, MODULE, BasicToolsStandCase, as_module

#: Таймауты по таблице ТЗ §1 (вердикт 11: ноль — только у ожидания и комнаты).
TIMEOUTS = {
    'send_message': 95, 'send_message_interroom': 300, 'send_to_all': 95, 'send_to_all_interroom': 300,
    'cancel_wait': 95, 'get_alive_parent_id': 95, 'get_alive_parent_id_interroom': 300, 'list_descendants': 95, 'search_feed': 190, 'edit_message': 95, 'delete_message': 95,
    'edit_message_interroom': 300, 'delete_message_interroom': 300, 'wait_activity': 0, 'wait_agent': 0,
    'wait_tool': 0, 'run_in_background': 95, 'change_language': 190, 'read_settings': 190, 'write_settings': 300,
    'write_secret_setting': 190, 'tool_room': 0,
}
REQUIRED = {'send_message', 'cancel_wait', 'get_alive_parent_id', 'wait_activity', 'wait_agent', 'wait_tool', 'run_in_background', 'tool_room'}
ONLY_DIRECT = {'send_message_interroom', 'send_to_all_interroom', 'edit_message_interroom', 'delete_message_interroom',
               'get_alive_parent_id_interroom', 'change_language', 'read_settings', 'write_settings', 'write_secret_setting'}
#: Настроечные тулы — внешние до вердикта по канон-вопросу (двери настроек ядра зовут файловые акты под ограничением вызвавшего).
#: Все `_interroom` — внешнее взаимодействие (вердикт 19.10: комната бывает в другом процессе) плюс тулы настроек.
EXTERNAL = {'send_message_interroom', 'send_to_all_interroom', 'edit_message_interroom', 'delete_message_interroom',
            'get_alive_parent_id_interroom', 'change_language', 'read_settings', 'write_settings', 'write_secret_setting'}
FEED_EDITING = {'search_feed', 'edit_message', 'delete_message', 'edit_message_interroom', 'delete_message_interroom'}
WRAPS = {'run_in_background', 'tool_room'}


class ModuleLifecycleTest(BasicToolsStandCase):
    def module_tools(self):
        with as_module(MODULE):
            return {info.name: info for info in self.tools.kernel_get_tools_atomic() if info.owner == MODULE}

    async def test_loaded_critical_and_silent(self):
        info = self.kernel.modules.kernel_get_module_info_atomic(MODULE)
        self.assertEqual((info.state, info.critical), (STATE_LOADED, True))
        self.assert_no_warnings(self.kernel)

    async def test_twenty_two_registrations_with_flags_and_timeouts(self):
        tools = self.module_tools()
        self.assertEqual(set(tools), set(TIMEOUTS), 'состав — ровно 22 тула таблицы §1')
        self.assertEqual({name: info.default_timeout for name, info in tools.items()}, TIMEOUTS)
        self.assertEqual({name for name, info in tools.items() if info.required}, REQUIRED)
        self.assertEqual({name for name, info in tools.items() if dict(info.meta).get('only_direct_resolution') is True},
                         ONLY_DIRECT)
        self.assertEqual({name for name, info in tools.items() if info.external}, EXTERNAL)
        self.assertEqual({name for name, info in tools.items() if info.group == 'feed_editing'}, FEED_EDITING)
        self.assertEqual({name for name, info in tools.items() if info.wraps_next_call}, WRAPS)

    async def test_descriptions_in_two_languages_and_argument_shapes(self):
        tools = self.module_tools()
        for name, info in tools.items():
            with self.subTest(name):
                self.assertTrue(info.describe('ru').strip() and info.describe('en').strip())
                self.assertNotEqual(info.describe('ru'), info.describe('en'))
        names = lambda tool: [argument.name for argument in tools[tool].arguments]
        self.assertEqual(names('send_message_interroom'), ['target_activity_id', 'text', 'chunks', 'variants', 'wait_ack_sec'],
                         'direction, selector и to_all сняты вердиктами В18/В19')
        self.assertEqual(names('write_settings'), ['target', 'changes'], 'секретного аргумента нет (вердикт 5)')
        self.assertEqual(names('run_in_background'), [], 'нагрузка — следующий вызов под `tool`')
        self.assertEqual(names('tool_room'), ['isolation'])
        self.assertEqual({(info.name, argument.name) for info in tools.values() for argument in info.arguments
                          if argument.secret}, {('write_secret_setting', 'value')}, 'секрет — только значение секрета')

    async def test_a_tool_with_a_secret_argument_is_aborted_on_restore(self):
        """Секрет в записи активности не хранится (заглушка): рестарт такого тула записал бы заглушку — только обрыв."""
        from modules.basic_tools import snapshot
        secret = {info.name for info in self.module_tools().values() if any(a.secret for a in info.arguments)}
        self.assertEqual(secret, {'write_secret_setting'})
        self.assertLessEqual(secret, snapshot.ABORT)

    async def test_subscriptions_and_request_handlers(self):
        def mine(event):
            return [(s.form, s.priority, tuple(s.emits)) for s in self.kernel.events.kernel_get_subscriptions_atomic(event)
                    if s.owner == MODULE]
        self.assertEqual(mine(BEFORE_DELETE), [(FORM_SYNC, 0, ())])
        for event in MESSAGE_ADDED_EVENTS:
            with self.subTest(event):
                self.assertEqual(mine(event), [(FORM_SYNC, 0, ())])
        self.assertEqual(mine(BROADCAST_ARRIVED), [], 'своих волн у модуля нет — межкомнатное идёт слоем запросов')
        from kernel.channels import RequestHandlerError

        async def twin(request):
            return None
        for kind in ('basic_tools.deliver', 'basic_tools.deliver_all', 'basic_tools.find_parent', 'basic_tools.edit'):
            with self.subTest(kind), as_module(MODULE), self.assertRaises(RequestHandlerError) as caught:
                self.kernel.channels.kernel_register_request_handler_atomic(kind, twin)
            self.assertIn('уже зарегистрирован', str(caught.exception))

    async def test_public_functions(self):
        infos = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({info.name: info.function_class for info in infos}, {
            'basic_tools_protected_meta_keys': FUNCTION_ATOMIC,
            'basic_tools_read_letter': FUNCTION_ATOMIC,
            'get_tool_link_semantics': FUNCTION_ATOMIC,
            'get_active_wait_target': FUNCTION_ATOMIC,
        })
        with as_module('tester'):
            keys = self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'basic_tools_protected_meta_keys')
            link = lambda name: self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'get_tool_link_semantics', name)
        self.assertEqual(dict(keys), {'type': False, 'answer': False, 'extended_tool': False, 'who_can_launch_tools': False,
                                      'role_filepath': False, 'tool_state': False, 'inference.author_override': False,
                                      'stand_guard': True})
        self.assertEqual(link('send_message'), {'kind': 'message', 'target_argument': 'target_activity_id'})
        self.assertEqual(link('cancel_wait'), {'kind': 'message', 'target_argument': 'target_activity_id'})
        self.assertEqual(link('wait_agent'), {'kind': 'wait', 'target_argument': 'target_activity_id'})
        self.assertIsNone(link('get_alive_parent_id'), 'находит, не пишет — не связь')
        self.assertIsNone(link('send_to_all'))
        self.assertIsNone(link('search_feed'))

    async def test_public_wait_query_reports_only_live_waiting(self):
        def target_of(execution):
            with as_module('tester'):
                return self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'get_active_wait_target', execution)

        target = self.agent()
        self.assertIsNone(target_of(target))
        execution = self.start(self.root, 'wait_agent', (('target_activity_id', target.value),))
        self.assertTrue(await self.wait_for(lambda: target_of(execution) == target))
        self.delete(target)
        await self.finished(execution)
        self.assertIsNone(target_of(execution))

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())
