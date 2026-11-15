# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «сборка прав без установки» (решение архитектора 23.10 по письму GUI §3): публичная
функция `roles_build_rights(rights, strong)` превращает список прав в формате секции `tools:` файла роли в свободные
сообщения-права — правильный формат, описания тулов, ограничения прозой — и никуда их не ставит. Кладёт их в свою
ленту сам вызывающий (доверенный код инструментальной активности пишет себе права — 110 §4); тула раздачи прав нет.
Сильное право — без `extended_tool`, слабое — с ним; меты роли нет (права переживают смену роли)."""
from kernel.modules import FUNCTION_ASYNC, FUNCTION_NON_ATOMIC
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module

READ = {'tool': 'shelf_read', 'arguments': {'path': {'constraint': 'assert: const.true\n'}}}


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class BuildRightsTest(RolesStandCase):
    async def build(self, rights, strong=True):
        return await self.call_async('roles_build_rights', rights, strong)

    async def test_strong_rights(self):
        [message] = await self.build([READ])
        self.assertEqual(meta(message, 'type'), 'tool')
        self.assertIsNone(meta(message, 'extended_tool'))
        self.assertIsNone(meta(message, 'role_filepath'), 'не роль: переживает смену роли')
        document = self.kernel.kernel_parse_strict_yaml_non_atomic(text(message))[0]
        self.assertEqual(document['tool'], 'shelf_read')
        self.assertIn('Known files: 7', document['description'], 'описание с подстановкой владельца')

    async def test_a_silent_constraint_has_no_tail(self):
        """ТЗ «Порядок 04.11» §7: у «всегда верно» проза пуста — хвоста «Constraint:» в описании аргумента нет; у
        настоящего ограничения он есть."""
        [silent] = await self.build([READ])
        arguments = self.kernel.kernel_parse_strict_yaml_non_atomic(text(silent))[0]['arguments']
        self.assertNotIn('Constraint:', arguments['path']['description'])
        bounded = {'tool': 'shelf_read', 'arguments': {'path': {
            'constraint': 'assert: str.length_in_range\nmin: 1\nmax: 1992\n'}}}
        [spoken] = await self.build([bounded])
        arguments = self.kernel.kernel_parse_strict_yaml_non_atomic(text(spoken))[0]['arguments']
        self.assertIn('Constraint:', arguments['path']['description'])

    async def test_weak_rights(self):
        [message] = await self.build([READ], False)
        self.assertIs(meta(message, 'extended_tool'), True)

    async def test_several_in_order(self):
        messages = await self.build([{'tool': 'shelf_plain'}, READ])
        self.assertEqual([self.kernel.kernel_parse_strict_yaml_non_atomic(text(item))[0]['tool'] for item in messages],
                         ['shelf_plain', 'shelf_read'])

    async def test_bad_right_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            await self.build([{'tool': 'shelf_read', 'description': 'mine'}])
        self.assertIn('description', str(caught.exception))
        with self.assertRaises(ValueError):
            await self.build({'tool': 'shelf_read'})

    async def test_unknown_tool_is_a_note(self):
        self.allow_loud('roles.unknown_tool_in_role')
        [message] = await self.build([{'tool': 'ghost'}])
        self.assertIn('ghost', text(message))

    async def test_registered_as_async(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['roles_build_rights'].function_class, FUNCTION_ASYNC)


class CheckRightsTest(RolesStandCase):
    """`roles_check_rights(rights, deny)` — та же проверка, что при сборке роли, но изъяны списком, без сообщений и без
    оповещений: автор навыка или роли видит, что право ничего не даст, до того как его кто-то поставит."""

    def problems(self, rights, deny=()):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'roles_check_rights', rights, deny)

    async def test_good_rights_have_no_problems(self):
        self.assertEqual(self.problems([READ, {'tool': 'shelf_plain'}], ['shelf_plain']), ())

    async def test_required_argument_without_constraint(self):
        [problem] = self.problems([{'tool': 'shelf_read'}])
        self.assertIn('path', problem)

    async def test_unknown_tool_and_unknown_denial(self):
        problems = self.problems([{'tool': 'ghost'}], ['phantom'])
        self.assertEqual(len(problems), 2)
        self.assertIn('ghost', problems[0])
        self.assertIn('phantom', problems[1])

    async def test_tree_that_does_not_load(self):
        [problem] = self.problems([{'tool': 'shelf_read', 'arguments': {'path': {'constraint': 'assert: no.such\n'}}}])
        self.assertIn('path', problem)

    async def test_bad_format_is_a_problem_not_an_exception(self):
        [problem] = self.problems([{'tool': 'shelf_read', 'description': 'mine'}])
        self.assertIn('description', problem)
        self.assertEqual(len(self.problems('not a list')), 1)

    async def test_registered_as_non_atomic(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['roles_check_rights'].function_class, FUNCTION_NON_ATOMIC)


class SecretNoticeTest(RolesStandCase):
    """Напоминание о секретных аргументах дописывает **модуль** в описание права (`build/rights.py`; концепт
    «Секретные аргументы тулов», ТЗ `TZ_secret_placeholder_single_source` §5, решение владельца 15.11): модель
    видит его ровно там, где читает про тул, и в следующий раз несёт настоящее значение, а не текст заглушки из
    собственной истории. Через `right_async` проходят все источники прав, поэтому здесь — Grant-API навыка, а
    роль, доп-право и пересборка проверяются в своих сценариях."""

    #: Оба обязательных аргумента ограничены: обязательный аргумент без ограничения сделал бы право
    #: «ничего не дающим», и вместо проверки напоминания тест проверял бы пометку о мёртвом праве.
    SECRET = {'tool': 'shelf_secret', 'arguments': {
        'path': {'constraint': 'assert: const.true\n'},
        'password': {'constraint': 'assert: str.length_in_range\nmin: 1\nmax: 1992\n'}}}

    async def build(self, rights, strong=True):
        return await self.call_async('roles_build_rights', rights, strong)

    def notice(self):
        """Текст напоминания — из настроек модуля, а не из головы теста: иначе тест скреплён с кодом только словом."""
        notice = self.code('state').SETTINGS.descriptions.secret_notice
        self.assertTrue(notice, 'напоминание настроено: пустая строка — другой сценарий')
        return notice

    def description(self, message):
        return self.kernel.kernel_parse_strict_yaml_non_atomic(text(message))[0]['description']

    async def test_a_tool_with_a_secret_argument_carries_the_notice(self):
        [message] = await self.build([self.SECRET])
        description = self.description(message)
        self.assertIn('vault file', description, 'описание тула на месте')
        self.assertIn(self.notice(), description)

    async def test_a_tool_without_secrets_carries_nothing(self):
        for right in (READ, {'tool': 'shelf_plain'}, {'tool': 'shelf_net',
                                                      'arguments': {'url': {'constraint': 'assert: const.true\n'}}}):
            with self.subTest(tool=right['tool']):
                [message] = await self.build([right])
                self.assertNotIn(self.notice(), self.description(message))

    async def test_a_weak_right_carries_it_too(self):
        """Сила права на текст напоминания не влияет: слабое право читается моделью так же."""
        [message] = await self.build([self.SECRET], strong=False)
        self.assertIn(self.notice(), self.description(message))

    async def test_an_empty_setting_switches_the_notice_off(self):
        """Пустая строка в `[descriptions].secret_notice` — дописки нет (оператор вправе выключить напоминание);
        иначе в каждом описании с секретным тулом висели бы пустые скобки."""
        notice = self.notice()
        [with_notice] = await self.build([self.SECRET])
        full = self.description(with_notice)
        self.assertIn(f'\n[{notice}]', full, 'до очистки напоминание дописано')
        settings = self.code('state').SETTINGS.descriptions
        self.addCleanup(setattr, settings, 'secret_notice', settings.secret_notice)
        settings.secret_notice = ''
        [without] = await self.build([self.SECRET])
        self.assertEqual(self.description(without), full.replace(f'\n[{notice}]', ''))

    async def test_a_broken_right_keeps_both_tails(self):
        """Пометка о мёртвом праве дописывается после напоминания, а не вместо него: модель должна видеть и запрет
        вызывать тул, и то, как система обращается с секретами."""
        self.allow_loud('roles.role_file_invalid')
        broken = {'tool': 'shelf_secret', 'arguments': {'path': {'constraint': 'assert: no.such\n'},
                                                        'password': {'constraint': 'assert: const.true\n'}}}
        [message] = await self.build([broken])
        description = self.description(message)
        self.assertIn(self.notice(), description)
        self.assertIn('This grant is broken', description)
