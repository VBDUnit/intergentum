# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы высшего порядка (ТЗ 2.3 §2.5, §2.16; концепт «Тулы высшего порядка: цепочки»; арх модуля §4 шаг 7): обёртка
(`wraps_next_call`) съедает следующий вызов того же сообщения как нагрузку — разобранной (`ToolLaunchParams` под
аргументом `tool`); правоассоциативно; цепочка — один вызов и один ответ; права — на каждое звено; копии прав на
нагрузку — стартовыми сообщениями обёртки (вердикт Р6), у корня `tool_room` — так же; обёртка без нагрузки — отказ,
соседи исполняются; глубина ограничена; зона режет цепочку; секреты нагрузки прячутся по регистрации её тула."""
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.tools import RoomAgentRootCreateParameters, RoomToolRootCreateParameters
from tests._support.waiting import wait_until_async
from tests.stand.recognizer._support import RecognizerStandCase, TESTER, A, as_module

CALL = '<tool_call>{{"name": "{name}", "arguments": {args}}}</tool_call>'
SECRET = 'pw1992x0905'


def call(name, args='{}'):
    return CALL.format(name=name, args=args)


READ = call('read_file', '{"path": "a.txt"}')


class ChainCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.started = []
        self.wrapped = []                    # что видела каждая обёртка: (нагрузка, ответы в своей ленте, права в ней)

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'
        self.register_tool('read_file', body)
        self.register_tool('delete_file', body)
        self.register_tool('login', body, arguments=(A('user'), A('password', secret=True)))
        self.register_tool('run_later', self.wrapper_body(), arguments=(), wraps_next_call=True)
        self.agent_id = self.agent()

    def wrapper_body(self):
        """Тело обёртки: печатает нагрузку генератором ядра в свою ленту (как будет у `run_in_background`)."""
        case = self

        async def run_later(tool):
            activity = case.tools.kernel_get_current_activity_atomic()
            arguments = tuple(pair for pair in tool.arguments if pair[0] != 'tool')
            inner = dict(tool.arguments).get('tool')
            text = case.kernel.kernel_generate_tool_call_text_atomic(tool.tool_name, arguments, payload=inner)
            activity.feed.add_message_atomic(Message((TextChunk(text),)))
            feed = activity.feed.snapshot_non_atomic().messages
            case.wrapped.append((tool, [case.meta_of(m) for m in feed if case.meta_of(m).get('answer') is True],
                                 [case.meta_of(m) for m in feed if case.meta_of(m).get('type') == 'tool'],
                                 [case.text_of(m) for m in feed]))
            return 'started'
        return run_later

    def answers(self, activity_id=None):
        return [m for m in self.feed(activity_id or self.agent_id) if self.meta_of(m).get('answer') is True]

    def children(self):
        return self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic()

    def tool_of(self, activity_id):
        return self.acts.kernel_find_activity_atomic(activity_id).tool_name


class ChainTest(ChainCase):
    async def test_wrapper_eats_the_next_call_as_its_payload(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('run_later') + '\n' + READ)
        answers = self.answers()
        self.assertEqual(len(answers), 1, 'цепочка — один вызов и один ответ')
        self.assertEqual(self.meta_of(answers[0])['recognizer.tool'], 'run_later')
        self.assertEqual([self.tool_of(child) for child in self.children()], ['run_later'])
        await wait_until_async(lambda: bool(self.wrapped))
        payload = self.wrapped[0][0]
        self.assertIsInstance(payload, ToolLaunchParams)
        self.assertEqual((payload.tool_name, payload.arguments), ('read_file', (('path', 'a.txt'),)))

    async def test_rights_copies_let_the_payload_run_inside_the_wrapper(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file', extra='description: читать\n' + self.always_true('read_file'))
        self.say(self.agent_id, call('run_later') + '\n' + READ)
        await wait_until_async(lambda: bool(self.wrapped))
        _payload, inner_answers, copies, _texts = self.wrapped[0]
        self.assertEqual(len(copies), 1, 'копия права на нагрузку — и только на неё')
        self.assertEqual(len(inner_answers), 1)
        self.assertNotIn('recognizer.refused', inner_answers[0], 'нагрузка в ленте обёртки нашла своё право')
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started[0], {'path': 'a.txt'})

    async def test_copy_keeps_the_weak_mark(self):
        parent = self.agent_id
        self.register_tool('sub_agent', arguments=())
        self.right(parent, 'read_file')
        child = self.child(parent)
        self.right(child, 'run_later')
        self.right(child, 'read_file', extended=True)
        self.say(child, call('run_later') + '\n' + READ, author=child)
        await wait_until_async(lambda: bool(self.wrapped))
        _payload, inner_answers, copies, _texts = self.wrapped[0]
        self.assertIn(True, [copy.get('extended_tool') for copy in copies], 'слабое право скопировано слабым')
        self.assertNotIn('recognizer.refused', inner_answers[0], 'сильное выше по родословной обёртки видно')

    def test_every_link_needs_a_right(self):
        self.right(self.agent_id, 'run_later')
        self.say(self.agent_id, call('run_later') + '\n' + READ)
        answers = self.answers()
        self.assertEqual(len(answers), 1)
        meta = self.meta_of(answers[0])
        self.assertTrue(meta['recognizer.refused'])
        self.assertIn('read_file', self.text_of(answers[0]), 'отказ называет звено без права')
        self.assertEqual(self.children(), ())

    def test_refused_wrapper_still_eats_its_payload(self):
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('run_later') + '\n' + READ)
        self.assertEqual(len(self.answers()), 1, 'нагрузка отказанной обёртки сама не исполняется')
        self.assertEqual(self.children(), ())

    def test_wrapper_without_payload_is_refused_neighbours_run(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, READ + '\n' + call('run_later'))
        answers = self.answers()
        self.assertEqual(len(answers), 2)
        self.assertNotIn('recognizer.refused', self.meta_of(answers[0]))
        self.assertTrue(self.meta_of(answers[1])['recognizer.refused'])
        self.assertEqual([self.tool_of(child) for child in self.children()], ['read_file'])

    async def test_right_associative_chain(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('run_later') + '\n' + call('run_later') + '\n' + READ)
        self.assertEqual(len(self.answers()), 1)
        await wait_until_async(lambda: len(self.wrapped) == 2)
        outer = self.wrapped[0][0]
        self.assertEqual(outer.tool_name, 'run_later')
        inner = dict(outer.arguments)['tool']
        self.assertEqual((inner.tool_name, inner.arguments), ('read_file', (('path', 'a.txt'),)))
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started[0], {'path': 'a.txt'})

    def test_chain_and_an_independent_call(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file')
        self.right(self.agent_id, 'delete_file')
        self.say(self.agent_id, call('run_later') + '\n' + READ + '\n' + call('delete_file', '{"path": "b"}'))
        self.assertEqual([self.meta_of(m)['recognizer.tool'] for m in self.answers()], ['run_later', 'delete_file'])
        self.assertEqual([self.meta_of(m)['recognizer.call_index'] for m in self.answers()], [0, 1])

    def test_chain_deeper_than_the_limit_is_refused(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file')
        depth = self.code('state').SETTINGS.detector.max_chain_depth
        self.say(self.agent_id, '\n'.join([call('run_later')] * depth + [READ]))
        answers = self.answers()
        self.assertEqual(len(answers), 1)
        self.assertTrue(self.meta_of(answers[0])['recognizer.refused'])
        self.assertEqual(self.children(), ())

    def test_zone_cuts_the_chain(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('run_later') + '\n<think>' + READ + '</think>')
        answers = self.answers()
        self.assertEqual(len(answers), 1, 'обёртка без нагрузки — отказ; вызов в закрытом рассуждении — не вызов')
        self.assertTrue(self.meta_of(answers[0])['recognizer.refused'])
        self.assertEqual(self.feed(self.agent_id)[-1].id, answers[0].id, 'о черновике в рассуждении не спрашивают '
                         '(решение владельца 03.11, ТЗ контракта вызова §2.3)')
        self.assertEqual(self.children(), ())


class PayloadSecretTest(ChainCase):
    async def test_payload_secret_is_hidden_and_reaches_the_body(self):
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'login')
        message_id = self.say(self.agent_id, call('run_later') + '\n' + call(
            'login', '{"user": "bob", "password": "%s"}' % SECRET))
        text = self.text_of(next(m for m in self.feed(self.agent_id) if m.id == message_id))
        self.assertNotIn(SECRET, text)
        self.assertNotIn(SECRET, self.meta_of(self.answers()[0]).get('recognizer.args', ''))
        await wait_until_async(lambda: bool(self.wrapped))
        payload, _answers, _copies, texts = self.wrapped[0]
        self.assertEqual(dict(payload.arguments)['password'], SECRET, 'нагрузка несёт настоящее значение')
        self.assertNotIn(SECRET, texts[0], 'первое сообщение обёртки — с заглушкой (ядро)')
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started[0]['password'], SECRET)


class RoomRootTest(ChainCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        with as_module(TESTER):
            self.tools.kernel_register_tool_room_tool_atomic(
                'tool_room', {'ru': 'комната', 'en': 'room'}, root=RoomToolRootCreateParameters(), default_timeout=0)

    async def test_room_root_is_the_payload(self):
        self.right(self.agent_id, 'tool_room')
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('tool_room') + '\n' + READ)
        answers = self.answers()
        self.assertEqual(len(answers), 1)
        self.assertNotIn('recognizer.refused', self.meta_of(answers[0]))
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started[0], {'path': 'a.txt'})

    async def test_room_root_wrapper_gets_rights_copies(self):
        # Горизонт комнаты: права вызвавшего внутрь не проникают — нагрузке корня-обёртки их дают копии (вердикт Р6).
        self.right(self.agent_id, 'tool_room')
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, call('tool_room') + '\n' + call('run_later') + '\n' + READ)
        self.assertEqual(len(self.answers()), 1)
        await wait_until_async(lambda: bool(self.wrapped))
        _payload, inner_answers, copies, _texts = self.wrapped[0]
        self.assertEqual(len(copies), 1)
        self.assertNotIn('recognizer.refused', inner_answers[0], 'нагрузка корня нашла право в копии')
        # Тело `read_file` здесь не ждём: корень-обёртка тут же вернулся, а смерть корневой — смерть комнаты со всеми
        # жильцами (арх 044 §4а); слот под вызовом внутри комнаты — и есть проверка прав.


#: Корни-агенты, которые настроила функция комнатного тула (функция настройки — уровня модуля, без замыканий).
CONFIGURED = []


def configure_root(agent, **arguments):
    CONFIGURED.append(agent.id)
    return True


class AgentRoomRootTest(ChainCase):
    """Комнатный тул с корнем-агентом через распознаватель (трасса fir 2.2): у корня-агента лента при вызове пуста —
    настройку ядро откладывает до успеха проверки, а проверка живёт на комнате (её и восстанавливают по id комнаты).
    Раньше документ ссылок искал «сообщение корня от корня» и падал на пустой ленте (ERROR распознавателя, вызов без
    ответа). Документ — отдельным скрытым от модели сообщением от имени комнаты."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        CONFIGURED.clear()
        with as_module(TESTER):
            self.tools.kernel_register_agent_room_tool_atomic(
                'agent_room', {'ru': 'комната с агентом', 'en': 'agent room'}, (A('task'),),
                RoomAgentRootCreateParameters(configure=configure_root), default_timeout=0)

    def rooms(self):
        with as_module(TESTER):
            return [item for item in self.acts.kernel_get_descendants_atomic(self.agent_id)
                    if getattr(item, 'value', str(item)).startswith('room_')]

    async def test_the_call_starts_and_the_root_is_configured(self):
        self.right(self.agent_id, 'agent_room')
        self.say(self.agent_id, call('agent_room', '{"task": "x"}'))
        answers = self.answers()
        self.assertEqual(len(answers), 1, 'слот под вызовом встал')
        self.assertNotIn('recognizer.refused', self.meta_of(answers[0]))
        await wait_until_async(lambda: bool(CONFIGURED))
        self.assertEqual(len(CONFIGURED), 1, 'проверка прошла — корень настроен')

    async def test_the_document_is_found_by_the_room_and_hidden_from_the_model(self):
        from modules.recognizer import state
        from modules.recognizer.launch import check
        self.right(self.agent_id, 'agent_room')
        self.say(self.agent_id, call('agent_room', '{"task": "x"}'))
        await wait_until_async(lambda: bool(CONFIGURED))
        room_id = self.rooms()[0]
        self.assertTrue(check.is_mine(state.CTX, room_id), 'восстановление найдёт документ по id комнаты')
        with as_module(TESTER):
            feed = self.acts.kernel_get_feed_messages_non_atomic(room_id)
        documents = [m for m in feed if any(getattr(c, 'text', '').startswith(check.DOCUMENT_PREFIX)
                                           for c in m.chunks_non_atomic())]
        self.assertEqual(len(documents), 1)
        with as_module(TESTER):
            hidden = documents[0].meta.find_visible('inference.hidden')
        self.assertEqual(hidden, (True, True), 'документ модели не показывается')
