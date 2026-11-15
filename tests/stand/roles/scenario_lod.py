# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «подбор детализации» (арх модуля, справочный блок установки, v26.53-cf; решения
архитектора 23.10 В1–В3): окно модели агента — вопросом инференсу (живому агенту — `inference_get_context_window`,
будущему ребёнку `create_agent` — `inference_get_child_context_window` с прицелом, до рождения); постоянка набора на
lod=1 влезла в `[lod].budget_fraction` окна — lod=1, нет — спуск шагом 1 / наибольшее число веток `{{#lod}}` (дверь
ядра); дно не влезло — минимум и WARNING `roles.lod_floor`. `roles.lod` и `roles.budget_left` — на сообщениях
основной пачки (едут той же заменой). Окна нет (инференса нет, провайдер не выбран) — lod=1 без остатка."""
import math

from tests.stand.roles._support import RolesStandCase, role_text

LONG = 'Read every line of the code twice, compare it with the plan, write down each doubt, and only then act. ' * 6
PROSE = '{{#lod}}' + LONG + '{{#or}}Act carefully.{{/lod}}\n'
RIGHT_LOD = 'tools:\n  - tool: shelf_lod\n'
#: Право на тул с секретным аргументом в той же роли: по нему видно, что напоминание модуля переживает спуск
#: детализации (`SecretNoticeLodTest`; ТЗ `TZ_secret_placeholder_single_source` §5).
RIGHT_SECRET = ('  - tool: shelf_secret\n    arguments:\n      path:\n        constraint: |\n'
                '          assert: const.true\n      password:\n        constraint: |\n'
                '          assert: str.length_in_range\n          min: 1\n          max: 1992\n')


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class LodCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.put_role('careful.md', role_text('careful', tools=RIGHT_LOD, prose=PROSE))
        self.fake = self.inference_code()

    def feed(self, activity_id=None):
        return self.acts.kernel_get_feed_messages_non_atomic(activity_id or self.agent_id)

    def main_pack(self, activity_id=None):
        return [message for message in self.feed(activity_id) if meta(message, 'role') == 'careful']

    async def install(self, window):
        self.fake.WINDOW[:] = [window] if window is not None else []
        await self.call_async('roles_set', self.agent_id, 'careful')
        return self.main_pack()

    def tokens(self, messages):
        return self.kernel.multimodal.kernel_get_messages_tokens_non_atomic(messages)[0]

    def fraction(self):
        return self.code('state').SETTINGS.lod.budget_fraction


class LodTest(LodCase):
    async def test_wide_window_keeps_full_detail(self):
        pack = await self.install(1_000_000)
        texts = ''.join(text(message) for message in pack)
        self.assertIn(LONG.strip(), texts)
        self.assertIn('very closely at everything', texts, 'описание тула — тоже на lod=1')
        self.assertNotIn('{{#lod}}', texts)
        self.assertTrue(all(meta(message, 'roles.lod') == 1.0 for message in pack))
        self.assertEqual(meta(pack[0], 'roles.budget_left'), int(1_000_000 * self.fraction()) - self.tokens(pack))
        self.assertEqual(self.fake.WINDOW_ASKED, [('agent', self.agent_id)])

    async def test_narrow_window_descends(self):
        full = self.tokens(await self.install(1_000_000))
        self.allow_loud('roles.lod_floor')
        short = self.tokens(await self.install(1))
        window = math.ceil((full + short) / 2 / self.fraction())
        pack = await self.install(window)
        texts = ''.join(text(message) for message in pack)
        self.assertIn('Act carefully.', texts)
        self.assertNotIn(LONG.strip(), texts)
        self.assertLess(meta(pack[0], 'roles.lod'), 1.0)
        self.assertGreaterEqual(meta(pack[0], 'roles.budget_left'), 0)

    async def test_floor_warns(self):
        self.allow_loud('roles.lod_floor')
        pack = await self.install(1)
        self.assertEqual(meta(pack[0], 'roles.lod'), 0.0)
        self.assertEqual(meta(pack[0], 'roles.budget_left'), 0)
        self.assertIn('closely', ''.join(text(message) for message in pack))
        self.assertEqual(len(self.notifications(self.kernel, code='roles.lod_floor')), 1)

    async def test_no_window_means_full_detail(self):
        pack = await self.install(None)
        self.assertEqual(meta(pack[0], 'roles.lod'), 1.0)
        self.assertIsNone(meta(pack[0], 'roles.budget_left'))
        self.assertIn(LONG.strip(), ''.join(text(message) for message in pack))

    async def test_description_without_keys_is_rendered(self):
        pack = await self.install(None)
        rights = [text(message) for message in pack if meta(message, 'type') == 'tool']
        self.assertTrue(any('very closely at everything' in item for item in rights), rights)
        self.assertFalse(any('{{' in item for item in rights))


class CreateAgentLodTest(LodCase):
    async def test_window_is_asked_for_the_child_with_the_aim(self):
        self.fake.WINDOW[:] = [1_000_000]
        outcome = await self.tool(self.root, 'create_agent', (('role', 'careful'), ('task', 'go'),
                                                              ('provider', 'big')))
        self.assertIsNone(outcome.error_text, outcome.text)
        [asked] = self.fake.WINDOW_ASKED
        self.assertEqual((asked[0], asked[2]), ('child', {'provider': 'big'}))
        self.assertEqual(asked[1], outcome.activity_id, 'родитель ребёнка — сам тул create_agent')
        [agent] = [activity_id for activity_id in self.acts.kernel_get_descendants_atomic(self.room_id)
                   if self.acts.kernel_get_activity_info_atomic(activity_id).kind == 'agent'
                   and activity_id not in (self.root, self.agent_id)]
        pack = self.main_pack(agent)
        self.assertEqual(meta(pack[0], 'roles.lod'), 1.0)
        self.assertIsNotNone(meta(pack[0], 'roles.budget_left'))


class SecretNoticeLodTest(LodCase):
    """Напоминание о секретных аргументах модуль дописывает **вне** блоков `{{#lod}}`, поэтому его не срезает спуск
    детализации: это правило для модели, а не пояснение (`architecture_040_kernel.md` §6.4; ТЗ
    `TZ_secret_placeholder_single_source` §5, решение владельца 15.11)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Та же роль, что у остальных сценариев спуска, плюс право на тул с секретным аргументом.
        self.put_role('careful.md', role_text('careful', tools=RIGHT_LOD + RIGHT_SECRET, prose=PROSE))

    def notice(self):
        notice = self.code('state').SETTINGS.descriptions.secret_notice
        self.assertTrue(notice, 'напоминание настроено: пустая строка — другой сценарий')
        return notice

    def secret_description(self, pack):
        for message in pack:
            if meta(message, 'type') != 'tool':
                continue
            document = self.kernel.kernel_parse_strict_yaml_non_atomic(text(message))[0]
            if document['tool'] == 'shelf_secret':
                return document['description']
        self.fail('права на тул с секретным аргументом в пачке нет')

    async def test_the_notice_survives_the_descent_to_the_floor(self):
        self.allow_loud('roles.lod_floor')
        self.assertIn(self.notice(), self.secret_description(await self.install(1_000_000)))
        pack = await self.install(1)
        self.assertEqual(meta(pack[0], 'roles.lod'), 0.0, 'детализация на дне')
        description = self.secret_description(pack)
        self.assertIn(self.notice(), description, 'напоминание — вне lod-блоков')
        self.assertIn('vault file', description, 'описание тула тоже без lod-блоков')
