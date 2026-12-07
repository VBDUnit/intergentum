# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функция-проверка перед запуском (ТЗ 2.3 §2.12–§2.13; концепт «Этап 2», «Дополнительные переменные», «imports и
exports»): ограничения всех прав снимка разом; аргумент без ограничения невалиден; доп-переменные по `uses` (решение
архитектора 21.10, вариант (а)); провал — объяснение в ленту активности с `forward_group`; документ ссылок на права в
первом сообщении; восстановленная проверка находит права по ссылкам, сменилось поколение — честный отказ."""
import asyncio

from kernel.activities import added_messages
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.events import FORM_SYNC
from kernel.tools import ToolArgument
from tests._support.waiting import wait_until_async
from tests.stand.recognizer._support import RecognizerStandCase, TESTER, A, as_activity, as_module

CALL = '<tool_call>{{"name": "{name}", "arguments": {args}}}</tool_call>'
STARTS = 'constraint: |\n      assert: str.starts_with\n      prefix: {prefix}\n'


def call(name, args):
    return CALL.format(name=name, args=args)


def argument(name, body):
    """Описание одного аргумента в праве (формат ТЗ §3): тело — строки с отступом в четыре пробела."""
    return f'  {name}:\n    ' + body


class CheckCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.started = []
        self.explained = []
        self.release = asyncio.Event()

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'

        async def held(**kwargs):
            self.started.append(kwargs)
            await self.release.wait()
            return 'done'
        self.register_tool('read_file', body)
        self.register_tool('hold_file', held)
        self.register_tool('copy', body, arguments=(A('src'), A('dst')))
        self.agent_id = self.agent()

        def explained(payload):
            for _activity, message in added_messages(payload):
                if message.meta.find_visible('forward_group')[0]:
                    self.explained.append(''.join(chunk.text for chunk in message.chunks_non_atomic()))
        with as_module(TESTER):
            self.kernel.events.kernel_subscribe_atomic('after_kernel_add_message_atomic', explained, FORM_SYNC)

    def grant(self, activity_id, tool, *arguments):
        return self.right(activity_id, tool, extra='arguments:\n' + ''.join(arguments))

    async def probe(self, caller, tool, args):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(
                'recognizer', 'recognizer_check_tool_call_async', caller, tool, args)

    async def finished(self):
        await wait_until_async(lambda: bool(self.started) or bool(self.explained))
        await asyncio.sleep(0)


class ConstraintTest(CheckCase):
    async def test_probe_uses_immediate_caller_rights_at_each_door(self):
        self.grant(self.agent_id, 'hold_file', argument('path', STARTS.format(prefix='outer')))
        self.grant(self.agent_id, 'read_file', argument('path', STARTS.format(prefix='wide')))
        denied = await self.probe(self.agent_id, 'hold_file', {'path': 'inner'})
        self.assertEqual((denied['allowed'], denied['reason']), (False, 'constraint'))
        self.say(self.agent_id, call('hold_file', '{"path":"outer"}'))
        await self.finished()
        child, = self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()
        try:
            self.grant(child, 'read_file', argument('path', STARTS.format(prefix='wide/narrow')))
            wide = {'path': 'wide/file'}
            self.assertTrue((await self.probe(self.agent_id, 'read_file', wide))['allowed'])
            self.assertFalse((await self.probe(child, 'read_file', wide))['allowed'])
            self.say(child, call('read_file', '{"path":"wide/file"}'))
            self.assertTrue(await self.wait_for(lambda: bool(self.explained)))
            self.assertEqual(self.started, [{'path': 'outer'}])
            self.assertTrue((await self.probe(child, 'read_file', {'path': 'wide/narrow/file'}))['allowed'])
            self.say(child, call('read_file', '{"path":"wide/narrow/file"}'))
            self.assertTrue(await self.wait_for(lambda: len(self.started) == 2))
        finally:
            self.release.set()

    async def test_probe_denials_and_schema(self):
        for tool, reason in [('nonexistent_tool', 'unknown'), ('read_file', 'no_right')]:
            result = await self.probe(self.agent_id, tool, {'path': 'x'})
            self.assertEqual((result['checked'], result['allowed'], result['reason']), (True, False, reason))
        self.right(self.agent_id, 'read_file')
        self.assertEqual((await self.probe(self.agent_id, 'read_file', {}))['reason'], 'arguments')
        self.right(self.agent_id, 'read_file', deny=True)
        self.assertEqual((await self.probe(self.agent_id, 'read_file', {'path': 'x'}))['reason'], 'denied')

    async def test_passing_constraint_starts_the_body(self):
        self.grant(self.agent_id, 'read_file', argument('path', STARTS.format(prefix='a')))
        self.say(self.agent_id, call('read_file', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': 'a.txt'}])

    async def test_failing_constraint_explains_and_does_not_start(self):
        self.grant(self.agent_id, 'read_file', argument('path', STARTS.format(prefix='a')))
        self.say(self.agent_id, call('read_file', '{"path": "b.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [])
        self.assertIn('path', self.explained[0])

    async def test_argument_without_constraint_is_invalid(self):
        self.right(self.agent_id, 'read_file', extra='')
        self.say(self.agent_id, call('read_file', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [])
        self.assertIn('path', self.explained[0])

    async def test_every_right_narrows(self):
        self.grant(self.agent_id, 'read_file', argument('path', STARTS.format(prefix='a')))
        self.grant(self.agent_id, 'read_file', argument('path', 'constraint: |\n      assert: str.ends_with\n'
                                                                 '      suffix: .txt\n'))
        self.say(self.agent_id, call('read_file', '{"path": "a.md"}'))
        await self.finished()
        self.assertEqual(self.started, [])
        self.assertIn('2', self.explained[0], 'объяснение говорит, что ограничений несколько')

    async def test_global_in_a_parameter_by_block_literal(self):
        # Значение с «{{» в начале строгий YAML принимает только блок-литералом (навык `tool-rights` §2).
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('working_dir', '/w1992')
        self.grant(self.agent_id, 'read_file', argument('path', 'constraint: |\n      assert: str.starts_with\n'
                                                                 '      prefix: |-\n        {{global.working_dir}}\n'))
        self.say(self.agent_id, call('read_file', '{"path": "/w1992/a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': '/w1992/a.txt'}])

    async def test_broken_right_refuses(self):
        self.grant(self.agent_id, 'read_file', argument('path', 'constraint: |\n      assert: no.such_assertion\n'))
        self.say(self.agent_id, call('read_file', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [])


class EmptyChunksTest(CheckCase):
    async def check_files(self, *, optional, minimum):
        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'

        self.register_tool('read_many', body, arguments=(A('files', 'chunks', optional=optional), A('label')))
        size = f'constraint: |\n      assert: list.size_in_range\n      min: {minimum}\n      max: 1\n'
        self.grant(self.agent_id, 'read_many', argument('files', size),
                   argument('label', STARTS.format(prefix='after')))
        self.say(self.agent_id, 'tool: read_many\nfiles: |-\n\nlabel: after')
        await self.finished()

    async def test_required_empty_chunks_reach_the_body(self):
        await self.check_files(optional=False, minimum=0)
        self.assertEqual(self.started, [{'files': (), 'label': 'after'}])

    async def test_optional_empty_chunks_reach_the_body(self):
        await self.check_files(optional=True, minimum=0)
        self.assertEqual(self.started, [{'files': (), 'label': 'after'}])

    async def test_broken_constraint_on_optional_empty_is_still_checked(self):
        async def body(**kwargs):
            self.started.append(kwargs)

        self.register_tool('collect_files', body, arguments=(A('files', 'chunks', optional=True),))
        self.grant(self.agent_id, 'collect_files', argument('files', 'constraint: |\n      assert: no.such_assertion\n'))
        self.say(self.agent_id, 'tool: collect_files\nfiles: []')
        await self.finished()
        self.assertFalse(self.started)
        self.assertIn('no.such_assertion', self.explained[0])

    async def test_constraint_can_reject_empty_chunks(self):
        await self.check_files(optional=True, minimum=1)
        self.assertFalse(self.started)
        self.assertIn('files', self.explained[0])


class VariablesTest(CheckCase):
    DST = 'uses:\n      - src\n    constraint: |\n      assert: dict.value_asserts\n      key: value\n' \
          '      inner:\n        assert: str.starts_with\n        prefix:\n          ref: src\n'
    SRC = STARTS.format(prefix='')

    async def test_other_argument_by_uses(self):
        self.grant(self.agent_id, 'copy', argument('src', self.SRC), argument('dst', self.DST))
        self.say(self.agent_id, call('copy', '{"src": "a", "dst": "a/x"}'))
        await self.finished()
        self.assertEqual(self.started, [{'src': 'a', 'dst': 'a/x'}])

    async def test_other_argument_constraint_fails(self):
        self.grant(self.agent_id, 'copy', argument('src', self.SRC), argument('dst', self.DST))
        self.say(self.agent_id, call('copy', '{"src": "a", "dst": "b"}'))
        await self.finished()
        self.assertEqual(self.started, [])

    async def test_imports_are_counted_by_declaration(self):
        no_url = 'uses:\n      - imports\n    constraint: |\n      assert: dict.value_asserts\n      key: imports\n' \
                 '      inner:\n        assert: bool.not\n        inner:\n          assert: dict.has_key\n          key: url\n'
        self.grant(self.agent_id, 'read_file', argument('path', no_url))
        self.say(self.agent_id, 'страница из сети', author=self.root, meta=((AREA_GLOBAL, 'import', 'url'),))
        self.say(self.agent_id, call('read_file', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [], 'в родословной был импорт из сети — ограничение не пропустило')

    async def test_archive_and_source_account_for_one_import(self):
        source = self.say(self.agent_id, 'visible result', meta=((AREA_GLOBAL, 'import', ['url', 'url']),))
        for text in ('original', 'previous original'):
            self.say(self.agent_id, text, meta=(
                (AREA_GLOBAL, 'import', ['url']),
            ))
            message = self.acts.kernel_get_feed_messages_non_atomic(self.agent_id)[-1]
            with as_module('compress'):
                message.meta.set(AREA_SEMILOCAL, 'compress.old_chunks.info', {'source': source.value})
        check = self.code('launch.check')
        ctx = self.code('state').CTX
        self.assertEqual(check._flows(ctx, self.agent_id)[0], {'url': 2})
        self.acts.kernel_remove_message_atomic(self.agent_id, source)
        self.assertEqual(check._flows(ctx, self.agent_id)[0], {'url': 1})

    async def test_unknown_variable_refuses(self):
        self.grant(self.agent_id, 'read_file', argument('path', 'uses:\n      - nothing\n    ' + STARTS.format(
            prefix='a')))
        self.say(self.agent_id, call('read_file', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [])
        self.assertIn('nothing', self.explained[0])


class DefaultsTest(CheckCase):
    """Проверяется значение, которое в итоге получит тул (концепт распознавателя «Этап 2»; арх модуля §8, умолчание у
    `recognizer_tool_targets`; решение владельца 02.11): переданное плюс умолчание неуказанного необязательного.
    Умолчание без ограничения в праве — можно (оно и есть «если не указывать»); с ограничением — его проходит или
    нет; доп-переменная по `uses` берёт умолчание; право, которое умолчание не проходит, — предупреждение."""
    MODE = 'constraint: |\n      assert: str.value_in\n      values: [{value}]\n'

    async def asyncSetUp(self):
        await super().asyncSetUp()

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'
        words = {'ru': 'аргумент', 'en': 'argument'}
        self.register_tool('peek', body, arguments=(ToolArgument('path', description=words),
                                                    ToolArgument('mode', description=words, optional=True,
                                                                 default='fast')))

    async def test_a_default_without_a_constraint_is_allowed(self):
        self.grant(self.agent_id, 'peek', argument('path', STARTS.format(prefix='a')))
        self.say(self.agent_id, call('peek', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': 'a.txt', 'mode': 'fast'}])

    async def test_a_default_passing_its_constraint_starts(self):
        self.grant(self.agent_id, 'peek', argument('path', STARTS.format(prefix='a')),
                   argument('mode', self.MODE.format(value='fast')))
        self.say(self.agent_id, call('peek', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': 'a.txt', 'mode': 'fast'}])

    async def test_a_default_failing_its_constraint_refuses(self):
        self.grant(self.agent_id, 'peek', argument('path', STARTS.format(prefix='a')),
                   argument('mode', self.MODE.format(value='slow')))
        result = await self.probe(self.agent_id, 'peek', {'path': 'a.txt'})
        self.assertIs(result['allowed'], False, result)
        self.say(self.agent_id, call('peek', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [], 'тул получил бы mode=fast, а право его не пропускает')
        self.assertIn('mode', self.explained[0])

    async def test_a_passed_value_is_still_checked(self):
        self.grant(self.agent_id, 'peek', argument('path', STARTS.format(prefix='a')),
                   argument('mode', self.MODE.format(value='slow')))
        self.say(self.agent_id, call('peek', '{"path": "a.txt", "mode": "slow"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': 'a.txt', 'mode': 'slow'}])

    async def test_uses_takes_the_default_of_an_unpassed_argument(self):
        by_mode = ('uses:\n      - mode\n    constraint: |\n      assert: dict.value_asserts\n      key: mode\n'
                   '      inner:\n        assert: str.value_in\n        values: [fast]\n')
        self.grant(self.agent_id, 'peek', argument('path', by_mode), argument('mode', self.MODE.format(value='fast')))
        result = await self.probe(self.agent_id, 'peek', {'path': 'a.txt'})
        self.assertIs(result['allowed'], True, result)
        self.say(self.agent_id, call('peek', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': 'a.txt', 'mode': 'fast'}], self.explained)

    async def test_a_right_its_default_fails_is_a_warning(self):
        self.grant(self.agent_id, 'peek', argument('path', STARTS.format(prefix='a')),
                   argument('mode', self.MODE.format(value='slow')))
        self.say(self.agent_id, call('peek', '{"path": "a.txt", "mode": "slow"}'))
        await self.finished()
        warned = self.notifications(self.kernel, 'recognizer.default_fails_constraint')
        self.assertEqual(len(warned), 1, 'право разобрано — предупреждение одно')
        self.assertIn('peek', str(warned[0].payload))
        self.assertIn('mode', str(warned[0].payload))
        self.assertNotIn('fast', str(warned[0].payload), 'значений аргументов в оповещениях нет (арх §14а, Redaction)')


class DocumentTest(CheckCase):
    async def test_first_message_carries_the_rights_document(self):
        self.grant(self.agent_id, 'hold_file', argument('path', STARTS.format(prefix='a')))
        self.say(self.agent_id, call('hold_file', '{"path": "a.txt"}'))
        await wait_until_async(lambda: bool(self.started))
        child = self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()[0]
        first = self.text_of(self.feed(child)[0])
        self.assertIn('recognizer.deferred_checks:', first)
        self.assertIn('tool: hold_file', first)
        self.release.set()

    async def test_restored_check_finds_rights_by_references(self):
        right_id = self.grant(self.agent_id, 'hold_file', argument('path', STARTS.format(prefix='a')))
        self.say(self.agent_id, call('hold_file', '{"path": "a.txt"}'))
        await wait_until_async(lambda: bool(self.started))
        child = self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()[0]
        check = self.code('launch.check')
        state = self.code('state')
        self.assertTrue(check.is_mine(state.CTX, child))
        results = []

        async def probe(**kwargs):
            results.append(await check.restored(state.CTX, child, 'hold_file', (('path', 'a.txt'),))())
            return 'probed'
        self.register_tool('probe', probe, arguments=(), external=True)   # ядро зовёт проверку без ограничения актов
        self.run_probe()
        await wait_until_async(lambda: len(results) == 1)
        self.assertEqual(results, [True])
        with as_module(TESTER):
            self.acts.kernel_get_message_atomic(self.agent_id, right_id).meta.set(AREA_GLOBAL, 'note', 1)
        self.run_probe()
        await wait_until_async(lambda: len(results) == 2)
        self.assertEqual(results[1], False, 'право изменилось после вызова — проверить нельзя')
        self.release.set()

    def run_probe(self):
        with as_module(TESTER):
            self.acts.kernel_create_tool_activity_atomic(self.root, ToolLaunchParams('probe', ()))

    async def test_restoring_handler_gives_the_check_only_to_its_own(self):
        from kernel.snapshots.model import ToolRestoringPayload
        self.grant(self.agent_id, 'hold_file', argument('path', STARTS.format(prefix='a')))
        self.say(self.agent_id, call('hold_file', '{"path": "a.txt"}'))
        await wait_until_async(lambda: bool(self.started))
        child = self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()[0]
        handler = self.code('handlers.restore')
        mine = handler.on_tool_restoring(ToolRestoringPayload(activity_id=child, tool_name='hold_file',
                                                              arguments=(('path', 'a.txt'),)))
        self.assertTrue(callable(dict(mine.substitutions)['launch_check']))
        other = handler.on_tool_restoring(ToolRestoringPayload(activity_id=self.agent_id, tool_name='x'))
        self.assertIsNone(other)
        self.release.set()



SEEN = 'constraint: |\n      assert: stand.caller_seen\n'


class CallerTest(CheckCase):
    """Канон v26.116 (арх 042 §5): распознаватель кладёт в контекст проверки вызвавшую активность
    (`CheckContext.caller`) — её читают утверждения, которым нужен вызывающий (`roles.activity_id_is`)."""

    async def test_the_caller_of_the_call_reaches_the_assertion(self):
        seen = []

        def body(argument, ctx):
            seen.append(ctx.caller)
            return True
        with as_module(TESTER):
            self.kernel.rules.kernel_register_assertion_atomic(
                'stand.caller_seen', body, (), True, 'запомнить вызывающего',
                prose={'ru': lambda params: 'вызывающий', 'en': lambda params: 'caller'})
        self.grant(self.agent_id, 'read_file', argument('path', SEEN))
        result = await self.probe(self.agent_id, 'read_file', {'path': 'a.txt'})
        self.assertTrue(result['allowed'], result)
        self.assertEqual(seen, [self.agent_id])
        self.say(self.agent_id, call('read_file', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': 'a.txt'}])
        self.assertEqual(set(seen), {self.agent_id}, 'вызывающий — агент, написавший вызов')


class TextNamesAttachedTest(CheckCase):
    """Утверждение `recognizer.text_names_attached` (канон v26.177, арх модуля §11; ТЗ «finish_task возвращает
    вложения» §1а): имя вложения в тексте — только вместе с ним в `attachments`. Ищется тем же поиском по видимому
    имени, что у аргументов-вложений: лента вызывающего и родословная в пределах комнаты; чужая комната — не вложение.
    `uses: [attachments]` при непереданном необязательном аргументе без умолчания — не отказ: ключа в корне нет."""
    ANSWER = ('uses:\n      - attachments\n    constraint: |\n      assert: bool.all\n      inners:\n'
              '        - assert: recognizer.text_names_attached\n        - assert: dict.value_asserts\n'
              '          key: value\n          inner:\n            assert: str.length_in_range\n            min: 1\n            max: 1992\n')
    FILES = 'constraint: |\n      assert: chunk.each_asserts\n      min: 1\n      max: 9\n      inner:\n' \
            '        assert: const.true\n'

    async def asyncSetUp(self):
        await super().asyncSetUp()

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'
        self.register_tool('deliver', body, arguments=(A('answer', optional=True),
                                                       A('attachments', 'chunks', optional=True)))
        self.grant(self.agent_id, 'deliver', argument('answer', self.ANSWER), argument('attachments', self.FILES))

    def attach(self, activity_id, text='отчёт'):
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        message = Message((TextChunk(text, extension='txt'),), author=self.root)
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(activity_id, message)
        return message.chunks_non_atomic()[0].visible_name

    async def deliver(self, args):
        self.say(self.agent_id, call('deliver', args))
        await self.finished()

    async def test_full_reference_in_answer_requires_the_identified_binary(self):
        from kernel.entities.activity import AgentActivityParams
        from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
        from kernel.entities.message import Message
        parent = self.agent_id
        with as_activity(TESTER, parent, self.room_id):
            self.agent_id = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams(()))
        self.grant(self.agent_id, 'deliver', argument('answer', self.ANSWER), argument('attachments', self.FILES))
        with as_module(TESTER):
            first, second = [self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='jpg', identifier=new_identifier_with_custom_tail(ChunkId, 'photo'))
                for data in (b'first', b'second')]
            self.acts.kernel_add_message_atomic(parent, Message((first,), author=self.root))
            self.acts.kernel_add_message_atomic(self.agent_id, Message((second,), author=self.root))
        first_id = f'{first.id.value}.jpg'
        second_id = f'{second.id.value}.jpg'
        answer = f'Output: «attachment id={first_id.swapcase()}».'
        await self.deliver('{"answer": "%s", "attachments": "%s"}' % (answer, second_id))
        self.assertFalse(self.started)
        self.assertIn('not attached', self.explained[0])
        await self.deliver('{"answer": "%s", "attachments": "%s"}' % (answer, first_id))
        self.assertEqual(self.started[0]['attachments'], (first,))
        # У короткого имени в старом тексте достаточно присутствия файла с таким именем в приложенном наборе.
        await self.deliver('{"answer": "Here is photo.jpg", "attachments": "%s"}' % first_id)
        self.assertEqual(self.started[1]['attachments'], (first,))

    async def test_named_and_attached_passes(self):
        name = self.attach(self.agent_id)
        await self.deliver('{"answer": "готово: %s", "attachments": "%s"}' % (name, name))
        self.assertEqual(len(self.started), 1, self.explained)
        self.assertEqual(self.started[0]['answer'], f'готово: {name}')

    async def test_named_but_not_attached_refuses(self):
        name = self.attach(self.agent_id)
        await self.deliver('{"answer": "готово: %s"}' % name)
        self.assertEqual(self.started, [])
        self.assertIn(name, self.explained[0])
        self.assertIn('attachments', self.explained[0])

    async def test_one_attached_another_named_refuses(self):
        first, second = self.attach(self.agent_id, 'один'), self.attach(self.agent_id, 'два')
        await self.deliver('{"answer": "%s и %s", "attachments": "%s"}' % (first, second, first))
        self.assertEqual(self.started, [])
        self.assertIn(second, self.explained[0])

    async def test_an_ancestor_attachment_is_found(self):
        from kernel.entities.activity import AgentActivityParams
        with as_activity(TESTER, self.agent_id, self.room_id):
            child = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams(()))
        self.grant(child, 'deliver', argument('answer', self.ANSWER), argument('attachments', self.FILES))
        name = self.attach(self.agent_id)
        self.say(child, call('deliver', '{"answer": "вот %s"}' % name))
        await self.finished()
        self.assertEqual(self.started, [], 'вложение предка в пределах комнаты — вложение')
        self.assertIn(name, self.explained[0])

    async def test_a_name_from_another_room_is_not_an_attachment(self):
        other_room, _other_root = self.room(self.kernel)
        name = self.attach(self.agent(other_room))
        await self.deliver('{"answer": "вот %s"}' % name)
        self.assertEqual(len(self.started), 1, self.explained)

    async def test_file_like_words_without_attachments_pass(self):
        await self.deliver('{"answer": "поправил file.py до v1.2, см. docs/readme.md."}')
        self.assertEqual(len(self.started), 1, self.explained)
        self.assertNotIn('attachments', self.started[0], 'непереданный аргумент тело не получает')

    async def test_backticks_and_a_sentence_end_are_cut(self):
        for wrap in ('`{}`', '{}.', '«{}»,'):
            with self.subTest(wrap=wrap):
                self.started.clear()
                self.explained.clear()
                name = self.attach(self.agent_id)
                await self.deliver('{"answer": "файл %s"}' % wrap.format(name))
                self.assertEqual(self.started, [])
                self.assertIn(name, self.explained[0])

    async def test_registered_as_sync(self):
        [found] = [item for item in self.kernel.rules.kernel_get_assertions_atomic()
                   if item.name == 'recognizer.text_names_attached']
        self.assertTrue(found.sync_allowed)
