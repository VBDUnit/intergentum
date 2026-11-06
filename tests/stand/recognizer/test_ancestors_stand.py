# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограничения предков — только для слабых прав (решение владельца 05.11–06.11). Запрет — по всей родословной.
Сильное право в своей ленте: ограничения аргументов — только права своей ленты. Только слабое: свои слабые, права
лент выше до ближайшей ленты с сильным правом на тул включительно; выше — нет. Тем же набором — смертельная триада,
копии прав у обёрток и `recognizer_get_tool_grants_chain`."""
from tests._support.waiting import wait_until_async
from tests.stand.recognizer.test_chains_stand import READ, ChainCase, call as chain_call
from tests.stand.recognizer.test_check_stand import STARTS, CheckCase, argument, call


def starts(prefix):
    return 'arguments:\n' + argument('path', STARTS.format(prefix=prefix))


class StrongRightTest(CheckCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('sub_agent', arguments=())

    async def test_a_strong_right_of_the_child_is_not_narrowed_by_the_parent(self):
        self.right(self.agent_id, 'read_file', extra=starts('a'))
        child = self.child(self.agent_id)
        self.right(child, 'read_file', extra=starts('c'))
        self.say(child, call('read_file', '{"path": "c.txt"}'), author=child)
        await self.finished()
        self.assertEqual(self.started, [{'path': 'c.txt'}], self.explained)

    async def test_strong_rights_of_one_feed_still_narrow_each_other(self):
        child = self.child(self.agent_id)
        self.right(child, 'read_file', extra=starts('c'))
        self.right(child, 'read_file', extra=starts('cd'))
        self.say(child, call('read_file', '{"path": "c.txt"}'), author=child)
        await self.finished()
        self.assertEqual(self.started, [])

    async def test_a_deny_of_an_ancestor_beats_a_strong_right(self):
        """Страж: запрет — по всей родословной, как было."""
        self.right(self.agent_id, 'read_file', deny=True)
        child = self.child(self.agent_id)
        grandchild = self.child(child)
        self.right(grandchild, 'read_file', extra=starts('c'))
        self.say(grandchild, call('read_file', '{"path": "c.txt"}'), author=grandchild)
        await self.finished()
        self.assertEqual(self.started, [])

    async def test_the_triad_counts_the_rights_of_the_own_feed_only(self):
        triad = self.code('state').SETTINGS.triad
        old = triad.deny_lethal_triad
        triad.deny_lethal_triad = True
        self.addCleanup(setattr, triad, 'deny_lethal_triad', old)
        self.right(self.agent_id, 'read_file', extra=starts('a'))                 # нарушает все три табу
        child = self.child(self.agent_id)
        self.right(child, 'read_file', extra='taboo_kept:\n  - external\n' + starts('c'))
        self.say(child, call('read_file', '{"path": "c.txt"}'), author=child)
        await self.finished()
        self.assertEqual(self.started, [{'path': 'c.txt'}], self.explained)


class WeakRightTest(CheckCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('sub_agent', arguments=())

    async def test_a_weak_right_is_narrowed_by_the_strong_one_above(self):
        """Страж: слабое шире сильного выше — сужается, как было."""
        self.right(self.agent_id, 'read_file', extra=starts('a'))
        child = self.child(self.agent_id)
        self.right(child, 'read_file', extended=True)
        self.say(child, call('read_file', '{"path": "b.txt"}'), author=child)
        await self.finished()
        self.assertEqual(self.started, [])

    async def test_feeds_above_the_nearest_strong_right_do_not_count(self):
        """Дед — `a`, отец — сильное «любое», ребёнок — слабое `b`: ребёнок читает `b`, как может отец."""
        self.right(self.agent_id, 'read_file', extra=starts('a'))
        father = self.child(self.agent_id)
        self.right(father, 'read_file')
        child = self.child(father)
        self.right(child, 'read_file', extended=True, extra=starts('b'))
        self.say(child, call('read_file', '{"path": "b.txt"}'), author=child)
        await self.finished()
        self.assertEqual(self.started, [{'path': 'b.txt'}], self.explained)

    async def test_weak_rights_on_the_way_up_count(self):
        """Дед — сильное «любое», отец — слабое `b`, ребёнок — слабое «любое»: путь до сильного включает отца."""
        self.right(self.agent_id, 'read_file')
        father = self.child(self.agent_id)
        self.right(father, 'read_file', extended=True, extra=starts('b'))
        child = self.child(father)
        self.right(child, 'read_file', extended=True)
        self.say(child, call('read_file', '{"path": "c.txt"}'), author=child)
        await self.finished()
        self.assertEqual(self.started, [])


class GrantsChainTest(CheckCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('sub_agent', arguments=())

    def chain(self, activity_id):
        api = self.code('public.api')
        return [(item['activity'], item['extended']) for item in
                api.recognizer_get_tool_grants_chain(activity_id, 'read_file')]

    async def test_a_strong_right_shows_only_the_own_feed(self):
        self.right(self.agent_id, 'read_file', extra=starts('a'))
        child = self.child(self.agent_id)
        self.right(child, 'read_file', extra=starts('c'))
        self.assertEqual(self.chain(child), [(child, False)])

    async def test_a_weak_right_shows_the_way_up_to_the_nearest_strong(self):
        self.right(self.agent_id, 'read_file', extra=starts('a'))
        father = self.child(self.agent_id)
        self.right(father, 'read_file')
        child = self.child(father)
        self.right(child, 'read_file', extended=True)
        self.assertEqual(self.chain(child), [(father, False), (child, True)])


class CopiesTest(ChainCase):
    async def test_a_strong_right_is_copied_alone(self):
        self.register_tool('sub_agent', arguments=())
        self.right(self.agent_id, 'read_file', extra=starts('a'))
        child = self.child(self.agent_id)
        self.right(child, 'run_later')
        self.right(child, 'read_file')
        self.say(child, chain_call('run_later') + '\n' + READ, author=child)
        await wait_until_async(lambda: bool(self.wrapped))
        _payload, inner_answers, copies, _texts = self.wrapped[0]
        self.assertEqual(len(copies), 1, 'в обёртку — только право своей ленты')
        self.assertNotIn('recognizer.refused', inner_answers[0])
