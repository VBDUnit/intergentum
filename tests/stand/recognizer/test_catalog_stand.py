# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы каталога, публичные функции и утверждения (ТЗ 2.3 §2.15–§2.17; арх модуля §7.0, §8, §11).

Каталог — под общими правилами прав (вердикт Р16): без права на `list_tools` его не позвать; показывает только
доступное вызывающему той же машиной прав; `describe_tool` недоступного и несуществующего — одинаковый текст;
`list_all_tools` — только по прямому сильному праву. Публичные функции — та же машина и та же проверка аргументов,
что у функции-проверки; утверждения над сообщением — тот же детектор в режиме «только найти»."""
import asyncio

from kernel.entities.activity import ToolLaunchParams
from kernel.events import FORM_SYNC
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.tools import TOOL_FINISHED, ToolArgument
from tests._support.waiting import wait_until_async
from tests.stand.recognizer._support import MODULE, TESTER, A, RecognizerStandCase, as_module

CALL = '<tool_call>{{"name": "{name}", "arguments": {args}}}</tool_call>'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
STARTS = 'arguments:\n  path:\n    constraint: |\n      assert: str.starts_with\n      prefix: {prefix}\n'
GROUP_ANY = 'arguments:\n  group:\n    constraint: |\n      assert: const.true\n'
NAME_ANY = 'arguments:\n  name:\n    constraint: |\n      assert: const.true\n'


def call(name, args='{}'):
    return CALL.format(name=name, args=args)


def texts_pieces(template):
    """Шаблон банка → куски: постоянный текст — один вариант, `{a|b}` — список вариантов, `{имя}` — как есть."""
    pieces = []
    rest = template
    while '{' in rest:
        head, _, tail = rest.partition('{')
        body, _, rest = tail.partition('}')
        pieces.append([head])
        pieces.append(body.split('|') if '|' in body else ['{' + body + '}'])
    pieces.append([rest])
    return pieces


class CatalogCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('read_file', group='files', required=False)
        self.register_tool('write_file', group='files', required=False)
        self.register_tool('delete_file', group='files', required=False)
        self.register_tool('send_mail', group='mail', required=False)
        self.register_tool('always_here')
        self.agent_id = self.agent()
        self.answers = {}
        self.finished = []

        def last(payload):
            if payload.last_message is not None:
                message = payload.last_message
                self.answers[payload.activity_id] = ''.join(chunk.text for chunk in message.chunks_non_atomic()
                                                            if hasattr(chunk, 'text'))

        def finished(payload):
            self.finished.append(payload)
        with as_module(TESTER):
            self.kernel.events.kernel_subscribe_atomic(BEFORE_DELETE, last, FORM_SYNC)
            self.kernel.events.kernel_subscribe_atomic(TOOL_FINISHED, finished, FORM_SYNC)

    async def ask(self, name, args='{}'):
        """Вызов тула каталога агентом → текст ответа тела (последнее сообщение ленты активности)."""
        before = len(self.finished)
        self.say(self.agent_id, call(name, args))
        self.assertTrue(await wait_until_async(lambda: len(self.finished) > before and self.finished[-1].activity_id in self.answers))
        return self.answers[self.finished[-1].activity_id]

    def variants(self, key, **values):
        """Все тексты шаблона банка (варианты `{a|b}` перебором) с подставленными параметрами."""
        texts = self.code('texts')
        out = ['']
        for piece in texts_pieces(self.code('state').BANKS[texts.language()][key]):
            out = [head + tail for head in out for tail in piece]
        for name, value in values.items():
            out = [line.replace('{' + name + '}', value) for line in out]
        return out

    def children(self):
        return self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()

    def refused(self):
        """Последний ответ под вызовом — отказ распознавателя, активности нет."""
        answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer') is True]
        return bool(answers) and self.meta_of(answers[-1]).get('recognizer.refused') is not None


class ListToolsTest(CatalogCase):
    async def test_without_a_right_the_catalog_is_refused(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('list_tools'))
        self.assertTrue(self.refused(), 'тулы каталога — под общими правилами прав, исключений нет')
        self.assertEqual(self.children(), ())

    async def test_groups_with_available_tools_and_counts_only(self):
        self.right(self.agent_id, 'list_tools')
        self.right(self.agent_id, 'read_file')
        self.right(self.agent_id, 'write_file')
        self.right(self.agent_id, 'always_here')
        text = await self.ask('list_tools')
        self.assertIn('files', text)
        self.assertIn('2', text, 'число доступных, «из N» не пишется')
        self.assertNotIn('3', text)
        self.assertNotIn('mail', text, 'группа без доступных не показывается вовсе')
        self.assertNotIn('always_here', text, 'обязательные не повторяются')

    async def test_group_lists_available_names_only(self):
        self.right(self.agent_id, 'list_tools', extra=GROUP_ANY)
        self.right(self.agent_id, 'read_file')
        self.right(self.agent_id, 'write_file')
        self.right(self.agent_id, 'delete_file', deny=True)
        text = await self.ask('list_tools', '{"group": "files"}')
        self.assertIn('read_file', text)
        self.assertIn('write_file', text)
        self.assertNotIn('delete_file', text, 'запрещённый — недоступен')

    async def test_alias_help_reaches_the_same_tool(self):
        self.right(self.agent_id, 'list_tools')
        self.right(self.agent_id, 'send_mail')
        self.assertIn('mail', await self.ask('help'))


class DescribeToolTest(CatalogCase):
    async def test_available_tool_is_described_with_arguments(self):
        self.right(self.agent_id, 'describe_tool', extra=NAME_ANY)
        self.right(self.agent_id, 'read_file')
        text = await self.ask('describe_tool', '{"name": "read_file"}')
        self.assertIn('read_file', text)
        self.assertIn('tool read_file', text)
        self.assertIn('path', text)

    async def test_unavailable_and_missing_read_the_same(self):
        self.right(self.agent_id, 'describe_tool', extra=NAME_ANY)
        hidden = await self.ask('describe_tool', '{"name": "send_mail"}')
        missing = await self.ask('describe_tool', '{"name": "no_such_tool"}')
        same = self.variants('catalog.no_tool', name='X')
        self.assertIn(hidden.replace('send_mail', 'X'), same, 'невидимость, не запрет: недоступный — «нет такого тула»')
        self.assertIn(missing.replace('no_such_tool', 'X'), same)


class ListAllToolsTest(CatalogCase):
    async def test_strong_right_lists_everything_with_marks(self):
        self.right(self.agent_id, 'list_all_tools')
        self.right(self.agent_id, 'read_file')
        text = await self.ask('list_all_tools')
        for name in ('read_file', 'write_file', 'send_mail', 'always_here'):
            self.assertIn(name, text)
        lines = {line.split(' ')[0]: line for line in text.split('\n')}
        self.assertNotEqual(lines['read_file'].split(' ', 1)[1], lines['send_mail'].split(' ', 1)[1])

    async def test_weak_right_is_not_enough(self):
        parent = self.agent_id
        self.register_tool('sub_agent', arguments=())
        self.right(parent, 'list_all_tools')
        child = self.child(parent)
        self.right(child, 'list_all_tools', extended=True)
        self.say(child, call('list_all_tools'))
        answers = [m for m in self.feed(child) if self.meta_of(m).get('answer') is True]
        self.assertIsNotNone(self.meta_of(answers[-1]).get('recognizer.refused'), 'only_direct_resolution')


QUERY_ANY = 'arguments:\n  query:\n    constraint: |\n      assert: const.true\n'


class FindToolsTest(CatalogCase):
    async def test_finds_by_words_of_name_and_description_including_unavailable(self):
        self.right(self.agent_id, 'find_tools', extra=QUERY_ANY)
        text = await self.ask('find_tools', '{"query": "mail"}')
        self.assertIn('send_mail', text, 'справочник автора прав — вся поверхность, не только доступное')
        self.assertNotIn('read_file', text)

    async def test_every_word_counts_and_better_matches_go_first(self):
        self.right(self.agent_id, 'find_tools', extra=QUERY_ANY)
        text = await self.ask('find_tools', '{"query": "write tool"}')
        lines = [line for line in text.split('\n') if line.split(' ')[0] in ('write_file', 'read_file')]
        self.assertEqual(lines[0].split(' ')[0], 'write_file', 'два слова из двух — выше одного')

    async def test_nothing_found_reads_so(self):
        self.right(self.agent_id, 'find_tools', extra=QUERY_ANY)
        text = await self.ask('find_tools', '{"query": "zzqx"}')
        self.assertIn('zzqx', text)
        self.assertNotIn('send_mail', text)


class DescribeAnyToolTest(CatalogCase):
    async def test_unavailable_tool_is_described_with_arguments_and_mark(self):
        self.right(self.agent_id, 'describe_any_tool', extra=NAME_ANY)
        text = await self.ask('describe_any_tool', '{"name": "send_mail"}')
        self.assertIn('tool send_mail', text)
        self.assertIn('path', text)
        self.assertIn(self.code('texts').text('catalog.unavailable'), text)

    async def test_missing_tool(self):
        self.right(self.agent_id, 'describe_any_tool', extra=NAME_ANY)
        text = await self.ask('describe_any_tool', '{"name": "no_such_tool"}')
        self.assertIn('no_such_tool', text)
        self.assertNotIn('path', text)


class AssertionsCatalogTest(CatalogCase):
    async def test_list_filters_by_words(self):
        self.right(self.agent_id, 'list_assertions', extra=QUERY_ANY)
        text = await self.ask('list_assertions', '{"query": "starts"}')
        self.assertIn('str.starts_with', text)
        self.assertNotIn('const.true', text)

    async def test_list_without_query_lists_everything(self):
        self.right(self.agent_id, 'list_assertions')
        text = await self.ask('list_assertions')
        self.assertIn('const.true', text)
        limit = self.code('state').SETTINGS.catalog.max_found
        total = len(self.kernel.rules.kernel_get_assertions_atomic())
        self.assertGreater(total, limit, 'утверждений на стенде больше предела выдачи — проверка хвоста осмысленна')
        self.assertEqual(len(text.split('\n')[1:-1]), limit, 'заголовок, предел строк, строка «и ещё»')
        self.assertIn(str(total - limit), text.split('\n')[-1], 'сколько не вошло — последней строкой')

    async def test_describe_gives_parameters_and_a_tree_skeleton(self):
        self.right(self.agent_id, 'describe_assertion', extra=NAME_ANY)
        text = await self.ask('describe_assertion', '{"name": "str.starts_with"}')
        self.assertIn('assert: str.starts_with', text)
        self.assertIn('prefix', text)

    async def test_describe_missing(self):
        self.right(self.agent_id, 'describe_assertion', extra=NAME_ANY)
        text = await self.ask('describe_assertion', '{"name": "no.such"}')
        self.assertIn('no.such', text)
        self.assertNotIn('assert:', text)


class RestoreTest(CatalogCase):
    async def test_catalog_restarts_with_the_recorded_arguments(self):
        self.right(self.agent_id, 'list_tools')
        self.right(self.agent_id, 'read_file')
        main = self.code('main')

        class Record:
            tool_name = 'list_tools'
            arguments = ()
        body = main.restore_tool_state(self.code('state').CTX, Record(), None, (), None)
        self.assertTrue(asyncio.iscoroutinefunction(body), 'снапшот-контракт РЕСТАРТ: тело без аргументов')


class PublicFunctionsCase(CatalogCase):
    def atomic(self, name, *args, **kwargs):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, name, *args, **kwargs)

    def long(self, name, *args, **kwargs):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, name, *args, **kwargs)


class DeclarationTest(PublicFunctionsCase):
    async def test_classes_are_declared_honestly(self):
        declared = {info.name: info.function_class
                    for info in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(declared, {
            'recognizer_is_tool_allowed': FUNCTION_ATOMIC,
            'recognizer_try_check_tool_call': FUNCTION_ATOMIC,
            'recognizer_check_tool_call': FUNCTION_NON_ATOMIC,
            'recognizer_check_tool_call_async': FUNCTION_ASYNC,
            'recognizer_historical_tool_targets': FUNCTION_NON_ATOMIC,
            'recognizer_list_allowed_tools': FUNCTION_ATOMIC,
            'recognizer_get_tool_grants_chain': FUNCTION_ATOMIC,
            'recognizer_tool_targets': FUNCTION_NON_ATOMIC,
            'recognizer_help_outlines': FUNCTION_NON_ATOMIC,
            'recognizer_tool_presentations': FUNCTION_NON_ATOMIC,
            'recognizer_parse_right': FUNCTION_NON_ATOMIC,
            'recognizer_find_call_start': FUNCTION_NON_ATOMIC,
        })

    async def test_catalog_tools_are_registered(self):
        for name, required, only_direct in (('list_tools', True, False), ('describe_tool', True, False),
                                            ('list_all_tools', False, True), ('find_tools', False, True),
                                            ('describe_any_tool', False, True), ('list_assertions', False, True),
                                            ('describe_assertion', False, True)):
            with self.subTest(name):
                tool = self.tools.kernel_get_tool_info_atomic(name)
                self.assertEqual((tool.owner, tool.required, tool.external), (MODULE, required, False))
                self.assertEqual(dict(tool.meta).get('only_direct_resolution') is True, only_direct)
                self.assertEqual(tool.default_timeout, 60)
        self.assertEqual(self.tools.kernel_find_tool_atomic('help', True)[0].name, 'list_tools')
        self.assertEqual(self.tools.kernel_find_tool_atomic('help_tool', True)[0].name, 'describe_tool')


class AllowedTest(PublicFunctionsCase):
    async def test_is_tool_allowed_by_the_same_machine(self):
        self.right(self.agent_id, 'read_file')
        self.right(self.agent_id, 'delete_file', deny=True)
        self.assertTrue(self.atomic('recognizer_is_tool_allowed', self.agent_id, 'read_file')['allowed'])
        denied = self.atomic('recognizer_is_tool_allowed', self.agent_id, 'delete_file')
        self.assertEqual((denied['allowed'], denied['reason']), (False, 'denied'))
        self.assertEqual(self.atomic('recognizer_is_tool_allowed', self.agent_id, 'send_mail')['reason'], 'no_right')
        self.assertEqual(self.atomic('recognizer_is_tool_allowed', self.agent_id, 'no_such')['reason'], 'unknown')

    async def test_list_allowed_tools(self):
        self.right(self.agent_id, 'read_file')
        self.right(self.agent_id, 'send_mail')
        self.right(self.agent_id, 'delete_file', deny=True)
        self.assertEqual(self.atomic('recognizer_list_allowed_tools', self.agent_id), ['read_file', 'send_mail'])

    async def test_grants_chain_from_root_to_activity(self):
        self.register_tool('sub_agent', arguments=())
        self.right(self.agent_id, 'read_file')
        child = self.child(self.agent_id)
        self.right(child, 'read_file', extended=True, extra=STARTS.format(prefix='a'))
        chain = self.atomic('recognizer_get_tool_grants_chain', child, 'read_file')
        self.assertEqual([item['activity'] for item in chain], [self.agent_id, child])
        self.assertEqual([item['extended'] for item in chain], [False, True])
        self.assertEqual([item['own'] for item in chain], [False, True])
        self.assertIn('str.starts_with', chain[1]['text'])
        self.assertEqual(len(self.atomic('recognizer_get_tool_grants_chain', child, 'read_file', max_results=1)), 1)


class CheckCallTest(PublicFunctionsCase):
    async def test_long_check_runs_the_constraints(self):
        self.right(self.agent_id, 'read_file', extra=STARTS.format(prefix='a'))
        good = self.long('recognizer_check_tool_call', self.agent_id, 'read_file', {'path': 'a.txt'})
        self.assertEqual((good['checked'], good['allowed']), (True, True))
        bad = self.long('recognizer_check_tool_call', self.agent_id, 'read_file', {'path': 'b.txt'})
        self.assertEqual((bad['checked'], bad['allowed']), (True, False))
        self.assertIn('path', bad['text'])

    async def test_no_right_is_a_checked_refusal(self):
        verdict = self.long('recognizer_check_tool_call', self.agent_id, 'read_file', {'path': 'a.txt'})
        self.assertEqual((verdict['checked'], verdict['allowed'], verdict['reason']), (True, False, 'no_right'))

    async def test_atomic_attempt_needs_the_parsed_right(self):
        self.right(self.agent_id, 'read_file', extra=STARTS.format(prefix='a'))
        first = self.atomic('recognizer_try_check_tool_call', self.agent_id, 'read_file', {'path': 'a.txt'})
        self.assertFalse(first['checked'], 'под замком право не разбирается')
        self.long('recognizer_check_tool_call', self.agent_id, 'read_file', {'path': 'a.txt'})
        second = self.atomic('recognizer_try_check_tool_call', self.agent_id, 'read_file', {'path': 'b.txt'})
        self.assertEqual((second['checked'], second['allowed']), (True, False))


class TargetsTest(PublicFunctionsCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('send_message', arguments=(A('target'), A('text')))

    def targets(self, *args, **kwargs):
        return self.long('recognizer_tool_targets', self.agent_id, 'send_message', *args, **kwargs)

    async def test_no_right_means_no_targets(self):
        self.assertEqual(self.targets('target', ['a1', 'b1']), [])

    async def test_constraint_filters_candidates(self):
        extra = ('arguments:\n  target:\n    constraint: |\n      assert: str.starts_with\n      prefix: a\n'
                 '  text:\n    constraint: |\n      assert: const.true\n')
        self.right(self.agent_id, 'send_message', extra=extra)
        self.assertEqual(self.targets('target', ['a1', 'b1', 'a2']), ['a1', 'a2'])

    async def test_required_argument_without_constraint_reaches_nobody(self):
        """Нет ограничения — нельзя ничего (решение архитектора 21.10): обязательный аргумент без ограничения
        невалиден при любом значении."""
        self.right(self.agent_id, 'send_message', extra='arguments:\n  text:\n    constraint: |\n      assert: const.true\n')
        self.assertEqual(self.targets('target', ['a1', 'b1']), [])

    async def test_optional_argument_without_constraint_reaches_only_its_default(self):
        """Необязательный без ограничения: передать нельзя, подходит только то, что получит тело, если не указывать, —
        умолчание из `ToolInfo`."""
        self.register_tool('ping', arguments=(A('text'), ToolArgument(
            'target', 'text', {'ru': 'цель', 'en': 'target'}, optional=True, default='a2')))
        self.right(self.agent_id, 'ping', extra='arguments:\n  text:\n    constraint: |\n      assert: const.true\n')
        self.assertEqual(self.long('recognizer_tool_targets', self.agent_id, 'ping', 'target', ['a1', 'a2']), ['a2'])

    async def test_optional_argument_without_constraint_and_default_reaches_nobody(self):
        self.register_tool('ping', arguments=(A('text'), A('target', optional=True)))
        self.right(self.agent_id, 'ping', extra='arguments:\n  text:\n    constraint: |\n      assert: const.true\n')
        self.assertEqual(self.long('recognizer_tool_targets', self.agent_id, 'ping', 'target', ['a1', 'a2']), [])


class CalendarTimeTest(PublicFunctionsCase):
    async def test_check_from_a_tool_without_external_flag_needs_no_time_act(self):
        """Публичные функции берут «сейчас» из грубых часов ядра (`CoarseTime.local`), не актом: тул без флага
        внешнего взаимодействия зовёт проверку и получает вердикт, а не отказ акта времени."""
        self.right(self.agent_id, 'read_file', extra=STARTS.format(prefix='a'))
        seen = []

        async def body(**kwargs):
            with as_module(TESTER):
                seen.append(self.kernel.modules.kernel_call_module_function_non_atomic(
                    MODULE, 'recognizer_check_tool_call', self.agent_id, 'read_file', {'path': 'a.txt'}))
            return 'done'
        self.register_tool('probe', body, arguments=())
        with as_module(TESTER):
            self.acts.kernel_create_tool_activity_atomic(self.agent_id, ToolLaunchParams('probe', ()))
        self.assertTrue(await wait_until_async(lambda: seen))
        self.assertEqual((seen[0]['checked'], seen[0]['allowed']), (True, True))


class AssertionsTest(CatalogCase):
    def tree(self, assertion, **params):
        structure = {'assert': assertion, **params}
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(structure, 'structure', strict=True)

    def message(self, text, author=None):
        message_id = self.say(self.agent_id, text, author=author)
        return self.acts.kernel_get_message_atomic(self.agent_id, message_id)

    async def test_registered_not_sync(self):
        for name in ('recognizer.is_tool_call', 'recognizer.is_tool_call_allowed'):
            with self.subTest(name):
                self.assertFalse(self.tree(name, name='read_file').is_sync_allowed)

    async def test_is_tool_call(self):
        self.right(self.agent_id, 'read_file')
        message = self.message(call('read_file', '{"path": "a.txt"}'))
        self.assertIs(await self.tree('recognizer.is_tool_call').check_async(message), True)
        self.assertIs(await self.tree('recognizer.is_tool_call', name='read_file').check_async(message), True)
        self.assertIsNot(await self.tree('recognizer.is_tool_call', name='send_mail').check_async(message), True)
        plain = self.message('Просто текст.')
        self.assertIsNot(await self.tree('recognizer.is_tool_call').check_async(plain), True)

    async def test_is_tool_call_allowed_by_the_author_rights(self):
        self.right(self.agent_id, 'read_file')
        allowed = self.message(call('read_file', '{"path": "a.txt"}'))
        denied = self.message(call('send_mail', '{"path": "a.txt"}'))
        self.assertIs(await self.tree('recognizer.is_tool_call_allowed', name='read_file').check_async(allowed), True)
        self.assertIsNot(await self.tree('recognizer.is_tool_call_allowed', name='send_mail').check_async(denied),
                         True)

    async def test_detection_does_not_launch(self):
        """Режим «только найти»: утверждение не создаёт активностей и не пишет ответов (сообщение уже отсканировано
        распознавателем при добавлении — но и повторный прогон ничего не меняет)."""
        self.right(self.agent_id, 'read_file')
        message = self.message(call('read_file', '{"path": "a.txt"}'))
        self.assertTrue(await wait_until_async(lambda: len(self.finished) == 1))
        before = len(self.feed(self.agent_id))
        await self.tree('recognizer.is_tool_call').check_async(message)
        self.assertEqual(len(self.feed(self.agent_id)), before)

