# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Изоляция сбоя (письмо сессии модулей 10.11, трасса `shepherd`; решение владельца 10.11): исключение при разборе
или ответе одного вызова губит только этот вызов (цепочку обёртки), а не всё сообщение. На месте сломанного вызова —
отказ, остальные вызовы исполняются, секреты прячутся, сообщение помечается отсканированным, ошибка уходит ядру
(`errors.reported`). Сбой после создания инструментальной активности откатывает её: тула без места под ответ не
бывает. Сбой детектора — на всё сообщение: замечание агенту, отметка, доклад ядру.

Сбой подсовывается подменой функций распознавателя из той же копии, что загрузил стенд."""
from unittest import mock

from tests._support.waiting import wait_until_async
from tests.stand.recognizer._support import RecognizerStandCase, A

CALL = '<tool_call>{{"name": "{name}", "arguments": {args}}}</tool_call>'
SECRET = 'pw1992x0905'
BROKEN = 'boom'


def call(name, args='{"path": "a.txt"}'):
    return CALL.format(name=name, args=args)


class IsolationCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.started = []

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'
        self.register_tool('read_file', body)
        self.register_tool(BROKEN, body)
        self.register_tool('login', body, arguments=(A('user'), A('password', secret=True)))
        self.register_tool('run_later', body, arguments=(), wraps_next_call=True)
        self.agent_id = self.agent()
        for tool in ('read_file', BROKEN, 'login', 'run_later'):
            self.right(self.agent_id, tool)
        self.respond = self.code('launch.respond')

    def break_decide(self, name):
        """Разбор вызова тула `name` бросает — как `loose_json.dump` на `Ellipsis` в трассе `shepherd`."""
        original = self.respond._decide

        def decide(turn, item, exact):
            if item.name == name:
                raise TypeError('значение аргумента не переводится в текст (подсунуто тестом)')
            return original(turn, item, exact)
        return mock.patch.object(self.respond, '_decide', decide)

    def answers(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer') is True]

    def message(self, message_id):
        return next(m for m in self.feed(self.agent_id) if m.id == message_id)

    def reported(self):
        return self.notifications(self.kernel, code='errors.reported')

    def tool_children(self, tool):
        return list(self.acts.kernel_get_activities_of_tool_atomic(tool))


class OneBrokenCallTest(IsolationCase):
    async def test_the_broken_call_is_refused_and_its_neighbour_runs(self):
        with self.break_decide(BROKEN):
            message_id = self.say(self.agent_id, call(BROKEN) + '\n' + call('read_file', '{"path": "b.txt"}'))
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started, [{'path': 'b.txt'}], 'соседний вызов исполнен, сломанный — нет')
        answers = [self.meta_of(m) for m in self.answers()]
        self.assertEqual([a['recognizer.tool'] for a in answers], [BROKEN, 'read_file'], 'n вызовов — n ответов')
        self.assertTrue(answers[0].get('recognizer.refused'), 'на месте сломанного — отказ')
        self.assertFalse(answers[1].get('recognizer.refused'))
        self.assertTrue(self.meta_of(self.message(message_id)).get('recognizer.scanned'), 'сообщение отсканировано')
        self.assertTrue(self.reported(), 'ошибка — оператору через ядро')

    async def test_the_last_message_is_not_the_assistant_one(self):
        """Агент не встаёт: под сломанным вызовом стоит ответ, последнее в ленте — не сообщение ассистента."""
        with self.break_decide(BROKEN):
            message_id = self.say(self.agent_id, call(BROKEN))
        feed = self.feed(self.agent_id)
        self.assertNotEqual(feed[-1].id, message_id)
        self.assertTrue(self.answers())

    async def test_a_broken_link_refuses_the_whole_chain(self):
        """Сломанная нагрузка — обёртка не исполняется: без своей нагрузки она сделала бы другое."""
        with self.break_decide(BROKEN):
            self.say(self.agent_id, call('run_later', '{}') + '\n' + call(BROKEN) + '\n' + call('read_file'))
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started, [{'path': 'a.txt'}], 'ни обёртки, ни нагрузки; соседний — исполнен')
        answers = [self.meta_of(m) for m in self.answers()]
        self.assertEqual(len(answers), 2, 'цепочка — один ответ')
        self.assertTrue(answers[0].get('recognizer.refused'))

    async def test_a_broken_call_keeps_its_secret_hidden(self):
        with self.break_decide('login'):
            message_id = self.say(self.agent_id, call('login', '{"user": "bob", "password": "%s"}' % SECRET))
        self.assertNotIn(SECRET, self.text_of(self.message(message_id)))
        self.assertTrue(self.meta_of(self.answers()[0]).get('recognizer.refused'))


class AfterCreationTest(IsolationCase):
    async def test_a_failure_after_the_tool_is_created_rolls_it_back(self):
        original = self.respond._write_document

        def write_document(ctx, created, links):
            if self.acts.kernel_find_activity_atomic(created).tool_name == BROKEN:
                raise RuntimeError('документ ссылок не записан (подсунуто тестом)')
            return original(ctx, created, links)
        with mock.patch.object(self.respond, '_write_document', write_document):
            message_id = self.say(self.agent_id, call(BROKEN) + '\n' + call('read_file', '{"path": "b.txt"}'))
        self.assertEqual(self.tool_children(BROKEN), [], 'тул без места под ответ не живёт')
        answers = [self.meta_of(m) for m in self.answers()]
        self.assertEqual([a['recognizer.tool'] for a in answers], [BROKEN, 'read_file'])
        self.assertTrue(answers[0].get('recognizer.refused'))
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started, [{'path': 'b.txt'}])
        self.assertTrue(self.meta_of(self.message(message_id)).get('recognizer.scanned'))
        self.assertTrue(self.reported())


class DetectorFailureTest(IsolationCase):
    async def test_a_detector_failure_leaves_a_remark_and_marks_the_message(self):
        state = self.code('state')

        class Broken:
            def detect(self, *args, **kwargs):
                raise TypeError('детектор упал (подсунуто тестом)')
        with mock.patch.object(state, 'DETECTOR', Broken()):
            message_id = self.say(self.agent_id, call('read_file'))
        self.assertTrue(self.meta_of(self.message(message_id)).get('recognizer.scanned'))
        feed = self.feed(self.agent_id)
        self.assertNotEqual(feed[-1].id, message_id, 'агенту — замечание после его сообщения')
        self.assertEqual(self.started, [])
        self.assertTrue(self.reported())
