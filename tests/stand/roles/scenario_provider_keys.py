# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «ключи провайдеров» (арх ролей, каркас описания `create_agent`; арх 060 «Функция-резолвер»;
решение архитектора 23.10 «всегда владелец тула»): на `{{inference.provider_count}}` и `{{inference.provider_list}}`
отвечает резолвер модуля ролей. Данные у инференса собирает сборка набора заранее — по процедуре 060; резолвер за ними
не ходит. Нет данных (сборки не было, инференса или его функций нет) — безопасное умолчание: «провайдер один», и блок
методологии под `{{#iif count > 1}}` не рисуется. Число — числом (060: значение попадает в условие)."""
from tests.stand.roles._support import MODULE, RolesStandCase, role_text

RESOLVER = 'get_tool_description_variable_value'
COUNT = 'inference.provider_count'
LIST = 'inference.provider_list'
CLOUD = {'name': 'cloud', 'family': 'ANTHROPIC', 'placement': 'cloud', 'default_model': 'big',
         'models': ['big', 'small'], 'default': True}
LOCAL = {'name': 'home', 'family': 'OPENAI_CHAT', 'placement': 'local', 'default_model': '', 'models': ['*'],
         'default': False}


class ProviderKeysTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.put_role('coding.md', role_text('coding'))

    def resolve(self, keys=(COUNT, LIST)):
        return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, RESOLVER, keys, 'create_agent',
                                                                          None, None)

    async def build(self, providers):
        self.inference_code().PROVIDERS[:] = providers
        await self.call_async('roles_build', 'coding')

    async def test_before_any_build_one_provider(self):
        values = self.resolve()
        self.assertIs(type(values[COUNT]), int)
        self.assertEqual(values[COUNT], 1, 'данных нет — «провайдер один», методология не рисуется')
        self.assertNotIn('{{', values[LIST])

    async def test_build_collects_providers(self):
        await self.build([CLOUD, LOCAL])
        values = self.resolve()
        self.assertIs(type(values[COUNT]), int)
        self.assertEqual(values[COUNT], 2)
        lines = values[LIST].splitlines()
        self.assertEqual(len(lines), 2, values[LIST])
        self.assertIn('cloud', lines[0])
        self.assertIn('ANTHROPIC', lines[0])
        self.assertIn('big, small', lines[0])
        self.assertIn('system default', lines[0])
        self.assertIn('home', lines[1])
        self.assertIn('local', lines[1])
        self.assertNotIn('system default', lines[1])
        self.assertNotIn('default model', lines[1], 'модели по умолчанию нет — и строки о ней нет')

    async def test_fresh_on_every_build(self):
        await self.build([CLOUD, LOCAL])
        await self.build([LOCAL])
        values = self.resolve()
        self.assertEqual(values[COUNT], 1)
        self.assertNotIn('cloud', values[LIST])

    async def test_no_providers_announced(self):
        await self.build([])
        values = self.resolve()
        self.assertEqual(values[COUNT], 0)
        self.assertTrue(values[LIST])

    async def test_inference_without_provider_functions(self):
        await self.build([CLOUD, LOCAL])
        self.inference_code().drop_provider_functions()
        await self.call_async('roles_build', 'coding')
        values = self.resolve()
        self.assertEqual(values[COUNT], 1, 'функций нет — умолчание, не данные прошлой сборки')
        self.assertNotIn('cloud', values[LIST])
        self.assert_no_warnings(self.kernel, tuple(self._loud_allowed))

    async def test_only_own_keys(self):
        values = self.resolve((COUNT, 'inference.other', 'role_announces'))
        self.assertEqual(set(values), {COUNT, 'role_announces'})
