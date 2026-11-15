# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «create_agent» (ТЗ 2.5 §2.8–§2.9; решения 22.10 Ро6; концепт 110 §5): агент рождается
сразу с набором роли (одна операция ядра, эмиттер — инструментальная активность тула), затем регулировка инференса по
процедуре 060 (нет инференса — ответ называет, что прицел не применён), затем задача сообщением (по ссылке на вложения);
без задачи агент молчит. Тул не ждёт агента. `create_agent_extended` — плюс слабые права (`extended_tool`) без меты роли;
тул с `only_direct_resolution` — в ответе «раздача бесполезна». Рестарт из снимка — сверка: потомок есть — второго
не создавать."""
from kernel.entities.chunks import TextChunk
from kernel.tools.model import OUTCOME_RESULT, OUTCOME_VOID
from tests.stand.roles._support import MODULE, RolesStandCase, role_text

RIGHT_PLAIN = 'tools:\n  - tool: shelf_plain\n'


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class CreateAgentCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.coding = self.put_role('coding.md', role_text('coding', tools=RIGHT_PLAIN, prose='You code: {{task|?}}.\n'))
        self.put_role('inprose.md', role_text('inprose', extra='task_in_prose: true', prose='Your task: {{task}}.\n'))
        self.inference_code().ADJUSTED.clear()

    async def create(self, *arguments, tool='create_agent'):
        """Вызов тула → исход. Создание отвечает сообщением в своей ленте и завершается без значения (`void`, 110 §5:
        ответ ложится до задачи субагенту); отказы — значением (`result`)."""
        outcome = await self.tool(self.root, tool, arguments)
        self.assertIn(outcome.outcome, (OUTCOME_RESULT, OUTCOME_VOID), outcome.text)
        self.assertIsNone(outcome.error_text)
        return outcome

    def agents_created(self):
        """Агенты комнаты, рождённые не тестом (эмиттер — инструментальная активность тула)."""
        out = []
        for activity_id in self.acts.kernel_get_descendants_atomic(self.room_id):
            info = self.acts.kernel_get_activity_info_atomic(activity_id)
            if info.kind == 'agent' and activity_id != self.root:
                out.append(activity_id)
        return out

    def feed(self, activity_id):
        return self.acts.kernel_get_feed_messages_non_atomic(activity_id)


class CreateTest(CreateAgentCase):
    async def test_agent_is_born_with_the_set_then_the_task(self):
        outcome = await self.create(('role', 'coding'), ('task', 'fix the bug'))
        [agent] = self.agents_created()
        self.assertIn(agent.value, outcome.text, 'ответ — id агента')
        self.assertIn('coding', outcome.text)
        feed = self.feed(agent)
        self.assertEqual([meta(message, 'type') for message in feed], ['tool', 'system', None])
        self.assertEqual(text(feed[1]), 'You code: fix the bug.\n')
        self.assertEqual(text(feed[2]), 'fix the bug')
        self.assertEqual(self.call_atomic('roles_identify', agent), ('coding', self.coding))
        info = self.acts.kernel_get_activity_info_atomic(agent)
        self.assertEqual(info.emitter_id, outcome.activity_id, 'эмиттер агента — активность create_agent (110 §5)')

    async def test_task_is_signed_by_the_caller_not_by_the_tool(self):
        """ТЗ контракта вызова §3.1: автор задачи — тул `create_agent` (умирает сразу), подпись отправителя для модели —
        тот, кто его вызвал (`inference.from`); вызвало окно (`inference.hide_from` на нём) — подписи нет."""
        await self.create(('role', 'coding'), ('task', 'fix the bug'))
        [agent] = self.agents_created()
        task = self.feed(agent)[-1]
        self.assertEqual(meta(task, 'inference.from'), self.root.value)
        self.assertIsNone(meta(task, 'inference.hide_from'))

    async def test_task_from_the_window_is_not_signed(self):
        from kernel.entities.meta import AREA_GLOBAL
        from tests.stand.roles._support import as_module
        with as_module('tester'):
            self.acts.kernel_get_activity_atomic(self.root).meta.set(AREA_GLOBAL, 'inference.hide_from', True)
        await self.create(('role', 'coding'), ('task', 'fix the bug'))
        [agent] = self.agents_created()
        task = self.feed(agent)[-1]
        self.assertTrue(meta(task, 'inference.hide_from'))
        self.assertIsNone(meta(task, 'inference.from'))

    async def test_without_task_the_agent_is_silent(self):
        await self.create(('role', 'coding'))
        [agent] = self.agents_created()
        self.assertEqual([meta(message, 'type') for message in self.feed(agent)], ['tool', 'system'])

    async def test_task_in_prose_gives_a_neutral_start(self):
        await self.create(('role', 'inprose'), ('task', 'count stars'))
        [agent] = self.agents_created()
        feed = self.feed(agent)
        self.assertEqual(text(feed[0]), 'Your task: count stars.\n')
        self.assertEqual(len(feed), 2, 'проза + нейтральное стартовое')
        self.assertNotIn('count stars', text(feed[-1]), 'задача только в прозе')
        self.assertTrue(text(feed[-1]))

    async def test_attachments_go_by_reference_into_the_task(self):
        chunk = TextChunk('attached data')
        outcome = await self.create(('role', 'coding'), ('task', 'read it'), ('attachments', (chunk,)))
        [agent] = self.agents_created()
        task = self.feed(agent)[-1]
        self.assertIs(task.chunks_non_atomic()[1], chunk, 'чанк по ссылке, не копией')
        self.assertTrue(outcome.text)

    async def test_aim_goes_to_inference_adjust(self):
        outcome = await self.create(('role', 'coding'), ('task', 't'), ('provider', 'main'), ('model', 'big'),
                                    ('generation_params', 'temperature=0.3\nmax_tokens=900'))
        [agent] = self.agents_created()
        self.assertEqual(self.inference_code().ADJUSTED, [(agent, {'provider': 'main', 'target_model': 'big',
                                                                    'temperature': 0.3, 'max_tokens': 900})])
        self.assertNotIn('not applied', outcome.text)

    async def test_refused_aim_is_named_in_the_answer(self):
        outcome = await self.create(('role', 'coding'), ('task', 't'), ('generation_params', 'bad=1'))
        self.assertIn('not applied', outcome.text)
        self.assertEqual(len(self.agents_created()), 1, 'агент всё равно создан')

    async def test_bad_generation_params_syntax_creates_nothing(self):
        outcome = await self.create(('role', 'coding'), ('generation_params', 'no equals sign'))
        self.assertIn('generation_params', outcome.text)
        self.assertEqual(self.agents_created(), [])

    async def test_unknown_role_creates_nothing(self):
        self.allow_loud('roles.role_not_found')
        outcome = await self.create(('role', 'nobody'), ('task', 't'))
        self.assertIn('nobody', outcome.text)
        self.assertEqual(self.agents_created(), [])

    async def test_answer_lies_in_the_tool_feed_before_the_task_wakes_the_subagent(self):
        """110 §5, решение архитектора 23.10: всё, что субагент пришлёт, пока тул жив, ляжет ПОСЛЕ «агент создан» —
        значит, в момент, когда задача ложится субагенту, ответ уже последний в ленте тула."""
        from kernel.entities.activity import AgentActivity, ToolActivity
        seen = []

        def on_task(payload):
            activity = self.acts.kernel_find_activity_atomic(payload.activity_id)
            if isinstance(activity, AgentActivity) and payload.message is not None \
                    and payload.message.meta.find_visible('roles.task')[0]:
                tool = self.acts.kernel_find_activity_atomic(activity.emitter_id)
                if isinstance(tool, ToolActivity):
                    seen.append(text(tool.feed.messages_non_atomic()[-1]))
            return None
        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', on_task, module='gate')
        outcome = await self.create(('role', 'coding'), ('task', 'go'))
        self.assertEqual(len(seen), 1)
        self.assertIn('with the role coding', seen[0])
        self.assertEqual(seen[0], outcome.text, 'ответ тула — то самое сообщение, его же получает вызвавший')

    async def test_alias_spawn_agent(self):
        info, by_alias = self.tools.kernel_find_tool_atomic('spawn_agent', True)
        self.assertEqual((info.name, by_alias), ('create_agent', True))
        self.assertEqual((info.owner, info.default_timeout, info.required), (MODULE, 600, True))

    async def test_restart_does_not_create_a_second_agent(self):
        """Сверка снапшот-контракта: тело воскрешённой активности находит рождённого потомка и доделывает задачу."""
        main = self.code('tools.agents')
        first = await self.create(('role', 'coding'), ('task', 'once'))
        [agent] = self.agents_created()
        self.assertTrue(first.text)
        again = await main.finish_existing(self.code('state').CTX, agent, 'once', ())
        self.assertIs(again, False, 'задача уже есть — второй не слать')
        self.assertEqual([text(m) for m in self.feed(agent)].count('once'), 1)


class ExtendedTest(CreateAgentCase):
    async def test_extra_rights_are_weak_and_without_role_meta(self):
        self.allow_loud('roles.duplicate_tool_right')        # роль coding тоже даёт shelf_plain
        rights = '- tool: shelf_plain\n'
        outcome = await self.create(('role', 'coding'), ('task', 't'), ('extra_rights', rights),
                                    tool='create_agent_extended')
        [agent] = self.agents_created()
        extended = [m for m in self.feed(agent) if meta(m, 'extended_tool') is True]
        self.assertEqual(len(extended), 1)
        self.assertEqual(meta(extended[0], 'type'), 'tool')
        self.assertIsNone(meta(extended[0], 'role_filepath'), 'переживает смену роли')
        self.assertTrue(outcome.text)

    async def test_extra_rights_of_a_secret_tool_carry_the_notice(self):
        """Доп-право строится тем же `right_async`, что и право роли, — напоминание о секретном аргументе доезжает
        и до него (ТЗ `TZ_secret_placeholder_single_source` §5)."""
        rights = ('- tool: shelf_secret\n  arguments:\n    path:\n      constraint: |\n        assert: const.true\n'
                  '    password:\n      constraint: |\n        assert: str.length_in_range\n        min: 1\n'
                  '        max: 1992\n')
        outcome = await self.create(('role', 'coding'), ('task', 't'), ('extra_rights', rights),
                                    tool='create_agent_extended')
        agents = self.agents_created()
        self.assertEqual(len(agents), 1, outcome.text)
        [agent] = agents
        rights = [self.kernel.kernel_parse_strict_yaml_non_atomic(text(message))[0]
                  for message in self.feed(agent) if meta(message, 'type') == 'tool']
        [secret] = [item for item in rights if item['tool'] == 'shelf_secret']
        self.assertIn(self.code('state').SETTINGS.descriptions.secret_notice, secret['description'])

    async def test_extra_rights_repeating_a_role_tool_are_a_warning(self):
        """ТЗ «Пачки прав» §4.4: доп-право на тул, который даёт роль, сужает право — WARNING."""
        self.allow_loud('roles.duplicate_tool_right')
        await self.create(('role', 'coding'), ('task', 't'), ('extra_rights', '- tool: shelf_plain\n'),
                          tool='create_agent_extended')
        [warning] = self.notifications(self.kernel, code='roles.duplicate_tool_right')
        self.assertIn('shelf_plain', str(warning.payload))

    async def test_only_direct_tool_is_reported_useless(self):
        rights = ('- tool: assign_role\n  arguments:\n    target_activity_id:\n      constraint: |\n        assert: const.true\n'
                  '    role:\n      constraint: |\n        assert: const.true\n')
        outcome = await self.create(('role', 'coding'), ('extra_rights', rights), tool='create_agent_extended')
        self.assertIn('assign_role', outcome.text)
        self.assertIn('useless', outcome.text)

    async def test_bad_extra_rights_create_nothing(self):
        outcome = await self.create(('role', 'coding'), ('extra_rights', 'tool: not a list'), tool='create_agent_extended')
        self.assertIn('extra_rights', outcome.text)
        self.assertEqual(self.agents_created(), [])

    async def test_registration(self):
        info, _ = self.tools.kernel_find_tool_atomic('create_agent_extended', False)
        self.assertIn(('only_direct_resolution', True), info.meta)

