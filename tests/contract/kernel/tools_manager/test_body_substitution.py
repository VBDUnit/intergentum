# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Я2 ТЗ `module_compress` (решение архитектора 28.10): синхронное «перед созданием инструментальной активности»
несёт тело запуска подменяемым — подписчик отдаёт другое тело (обёртку над этим), ядро запускает то, что осталось в
нагрузке после всех подписчиков. Зачем подменяют, ядро не знает: ни регистраций, ни ключей меты."""
from kernel.activities import ToolCreatePayload
from kernel.events import HandlerResult
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase, keep

BEFORE = 'before_kernel_create_tool_activity_atomic'
AFTER = 'after_kernel_create_tool_activity_atomic'


async def echo(text=''):
    return f'echo {text}'


class BodySubstitutionTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)
        from tests.contract.kernel.tools_manager._support import A
        self.register(self.kernel, 'echo', echo, (A('text', optional=True),))

    async def answer(self, **arguments):
        feeds = {}
        from tests.contract.kernel.tools_manager._support import TOOL_FINISHED
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(feeds, 'feed', self.texts(self.kernel, p.activity_id)),
                       module=f'feeds-{len(arguments)}-{id(arguments)}')
        await self.run_tool(self.kernel, self.root, 'echo', tuple(arguments.items()))
        return feeds['feed'][-1]

    async def test_payload_carries_the_tool_body(self):
        seen = self.collect(self.kernel, BEFORE)
        after = self.collect(self.kernel, AFTER)
        self.assertEqual(await self.answer(text='hi'), 'echo hi')
        self.assertIsInstance(seen[0], ToolCreatePayload)
        self.assertIs(seen[0].body, echo)
        self.assertEqual(seen[0].params.tool_name, 'echo')
        self.assertIs(after[0].body, echo, 'во «после» — тело, которое побежало')

    async def test_subscribers_wrap_in_order_and_the_kernel_runs_the_result(self):
        def wrapper(tag):
            def handler(payload):
                original = payload.body

                async def wrapped(**arguments):
                    return f'{tag}({await original(**arguments)})'
                return HandlerResult.substitute(body=wrapped)
            return handler
        self.subscribe(self.kernel, BEFORE, wrapper('inner'), module='first', priority=10)
        self.subscribe(self.kernel, BEFORE, wrapper('outer'), module='second', priority=0)
        self.assertEqual(await self.answer(text='x'), 'outer(inner(echo x))')

    async def test_not_a_coroutine_is_the_subscriber_error_and_nothing_is_created(self):
        self.subscribe(self.kernel, BEFORE, lambda payload: HandlerResult.substitute(body='не тело'), module='bad')
        before = len(self.kernel.activities.kernel_get_child_activities_atomic(self.root))
        with self.assertRaises(TypeError):
            self.launch(self.kernel, self.root, 'echo', (('text', 'x'),))
        self.assertEqual(len(self.kernel.activities.kernel_get_child_activities_atomic(self.root)), before)

    async def test_other_fields_are_not_substitutable(self):
        from kernel.events import PayloadSubstitutionError
        self.subscribe(self.kernel, BEFORE, lambda payload: HandlerResult.substitute(params=None), module='bad')
        with self.assertRaises(PayloadSubstitutionError):
            self.launch(self.kernel, self.root, 'echo', (('text', 'x'),))
