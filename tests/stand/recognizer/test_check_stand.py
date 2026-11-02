# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функция-проверка перед запуском (ТЗ 2.3 §2.12–§2.13; концепт «Этап 2», «Дополнительные переменные», «imports и
exports»): ограничения всех прав снимка разом; аргумент без ограничения невалиден; доп-переменные по `uses` (решение
архитектора 21.10, вариант (а)); провал — объяснение в ленту активности с `forward_group`; документ ссылок на права в
первом сообщении; восстановленная проверка находит права по ссылкам, сменилось поколение — честный отказ."""
import asyncio

from kernel.activities import added_messages
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.meta import AREA_GLOBAL
from kernel.events import FORM_SYNC
from kernel.tools import ToolArgument
from tests._support.waiting import wait_until_async
from tests.stand.recognizer._support import RecognizerStandCase, TESTER, A, as_module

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

    async def finished(self):
        await wait_until_async(lambda: bool(self.started) or bool(self.explained))
        await asyncio.sleep(0)


class ConstraintTest(CheckCase):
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
        self.say(self.agent_id, call('read_file', '{"path": "a.txt"}'))
        await self.finished()
        self.assertEqual(self.started, [{'path': 'a.txt'}])
        self.assertEqual(set(seen), {self.agent_id}, 'вызывающий — агент, написавший вызов')
