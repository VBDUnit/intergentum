# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секреты (ТЗ 2.3 §2.8; концепт «Секретные аргументы тулов»; вердикт 21.10, вопрос 2 (а)): в ленте секрет не
переживает обработчик — у вызова без ошибок заменяется только литерал значения, у кривого или неоднозначного — весь
вызов эталоном ядра с заглушками; тело получает настоящее значение; отказ по правам секрет тоже прячет; чужая мета
чанка (метка поля инференса) на месте — замена через копию чанка и «сравнить и заменить» ядра.

Значение-заглушка (ТЗ `TZ_secret_placeholder_single_source`, решение владельца 15.11): вернула модель текст
системной заглушки в секретный аргумент — тул не запускается, а отказывает с причиной; отдельный класс ниже."""
from kernel.activities import added_messages
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.events import FORM_SYNC
from kernel.tools import SECRET_PLACEHOLDER
from tests._support.waiting import wait_until_async
from tests.stand.recognizer._support import SEMILOCAL, RecognizerStandCase, TESTER, A, as_module

SECRET = 'pw1992x0905'
#: Текст системной заглушки — тот же, что стоит в ленте на месте ранее отправленного секрета (константа ядра,
#: не копия в тесте: расхождение текстов и есть причина трассы `larch_20261114_131021`).
STUB = SECRET_PLACEHOLDER['en']
CALL = '<tool_call>{{"name": "login", "arguments": {args}}}</tool_call>'


class SecretsCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.started = []

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'ok'
        self.register_tool('login', body, arguments=(A('user'), A('password', secret=True)))
        self.register_tool('read_file', body)
        self.agent_id = self.agent()

    def message_text(self, message_id):
        return self.text_of(next(m for m in self.feed(self.agent_id) if m.id == message_id))

    def answers(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer') is True]

    async def body_got(self, value):
        await wait_until_async(lambda: bool(self.started))
        self.assertEqual(self.started[0]['password'], value)


class LiteralTest(SecretsCase):
    async def test_clean_json_keeps_its_form_only_the_value_is_hidden(self):
        self.right(self.agent_id, 'login')
        written = CALL.format(args='{"user": "bob", "password": "%s"}' % SECRET)
        message_id = self.say(self.agent_id, written)
        text = self.message_text(message_id)
        self.assertNotIn(SECRET, text)
        self.assertTrue(text.startswith('<tool_call>{"name": "login", "arguments": {"user": "bob", "password": "'),
                        text)
        self.assertNotIn(SECRET, self.meta_of(self.answers()[0])['recognizer.args'])
        await self.body_got(SECRET)

    async def test_native_call_chunk_keeps_the_inference_label(self):
        self.right(self.agent_id, 'login')
        with as_module('inference'):
            text = self.kernel.kernel_generate_tool_call_text_atomic('login', {'user': 'bob', 'password': SECRET})
            chunk = TextChunk(text)
            chunk.meta.set(SEMILOCAL, 'inference.field', 'tool_calls')
            message_id = self.acts.kernel_add_message_atomic(self.agent_id, Message((chunk,), author=self.agent_id))
        stored = self.acts.kernel_get_message_atomic(self.agent_id, message_id).chunks_non_atomic()[0]
        self.assertNotIn(SECRET, stored.text)
        self.assertIn('user: bob', stored.text)
        with as_module('inference'):
            self.assertEqual(stored.meta.find_visible('inference.field'), (True, 'tool_calls'))
        await self.body_got(SECRET)

    async def test_refused_call_hides_the_secret_too(self):
        message_id = self.say(self.agent_id, CALL.format(args='{"user": "bob", "password": "%s"}' % SECRET))
        self.assertTrue(self.meta_of(self.answers()[0])['recognizer.refused'])
        self.assertNotIn(SECRET, self.message_text(message_id))

    async def test_refused_call_hides_a_secret_under_a_renamed_key(self):
        """Ключ секрета написан не по схеме, но сопоставление с тулом его узнаёт (`PASS-WORD` — нормализация,
        `user_password` — слова имени, `pasword` — опечатка): на отказе секрет ищется по аргументам, разложенным по
        схеме тула, а не по ключам, как их написала модель."""
        for key in ('PASS-WORD', 'user_password', 'pasword'):
            message_id = self.say(self.agent_id, CALL.format(args='{"user": "bob", "%s": "%s"}' % (key, SECRET)))
            self.assertNotIn(SECRET, self.message_text(message_id), key)

    async def test_refused_glued_glm_call_hides_the_glued_secret(self):
        written = ('<tool_call>login<arg_key>user</arg_key><arg_value>bob\npassword<arg_value>%s</arg_value>'
                   '</tool_call>' % SECRET)
        message_id = self.say(self.agent_id, written)
        self.assertTrue(self.meta_of(self.answers()[0])['recognizer.refused'])
        self.assertNotIn(SECRET, self.message_text(message_id))

    async def test_only_the_secret_call_changes(self):
        self.right(self.agent_id, 'login')
        self.right(self.agent_id, 'read_file')
        other = '<tool_call>{"name": "read_file", "arguments": {"path": "a.txt"}}</tool_call>'
        message_id = self.say(self.agent_id, other + '\n' + CALL.format(
            args='{"user": "bob", "password": "%s"}' % SECRET))
        text = self.message_text(message_id)
        self.assertTrue(text.startswith(other + '\n'), text)
        self.assertNotIn(SECRET, text)

    async def test_call_without_secrets_is_not_touched(self):
        self.right(self.agent_id, 'read_file')
        message_id = self.say(self.agent_id, '<tool_call>{"name": "read_file", "arguments": {"path": "a"}}</tool_call>')
        self.assertEqual(self.message_text(message_id), '<tool_call>{"name": "read_file", "arguments": {"path": "a"}}</tool_call>')


class CanonicalTest(SecretsCase):
    async def test_crooked_call_is_replaced_by_the_reference_call(self):
        self.right(self.agent_id, 'login')
        message_id = self.say(self.agent_id, CALL.format(args="{'user': 'bob', 'password': '%s',}" % SECRET))
        text = self.message_text(message_id)
        self.assertNotIn(SECRET, text)
        self.assertIn('tool: login', text, 'кривой вызов с секретом — эталоном ядра')
        self.assertIn('user: bob', text)
        remark = self.feed(self.agent_id)[-1]
        self.assertEqual(self.meta_of(remark).get('inference.author_override'), 'user', 'замечание: текст заменён')
        self.assertNotIn('tool: login', self.text_of(remark), 'замечание — без образца (решение владельца 02.11)')
        self.assertIn('login', self.text_of(remark))
        self.assertNotIn(SECRET, self.text_of(remark))
        await self.body_got(SECRET)

    async def test_ambiguous_literal_falls_back_to_the_reference_call(self):
        self.right(self.agent_id, 'login')
        message_id = self.say(self.agent_id, CALL.format(args='{"user": "%s", "password": "%s"}' % (SECRET, SECRET)))
        text = self.message_text(message_id)
        self.assertIn('tool: login', text, 'тот же литерал и вне секрета — неоднозначно: эталон')
        self.assertNotIn(SECRET, text, 'значение секрета не остаётся и в обычном аргументе')
        await self.body_got(SECRET)

    async def test_mention_of_the_secret_elsewhere_stays_outside_the_call(self):
        # Вне участка вызова строка не трогается (ТЗ §2.8: не все вхождения строки) — это слова модели.
        self.right(self.agent_id, 'login')
        message_id = self.say(self.agent_id, 'пароль ' + SECRET + '\n' + CALL.format(
            args='{"user": "bob", "password": "%s"}' % SECRET))
        text = self.message_text(message_id)
        self.assertTrue(text.startswith('пароль ' + SECRET + '\n'))
        self.assertEqual(text.count(SECRET), 1)


class StubAsValueTest(SecretsCase):
    """Значение секретного аргумента — текст системной заглушки (концепт «Секретные аргументы тулов»; ТЗ
    `TZ_secret_placeholder_single_source`, трасса `larch_20261114_131021`): модель вернула в секрет строку, которую
    система поставила в её же ленту. Тул не запускается — отказ с причиной и именем аргумента: тело с заведомо
    неверным секретом ответило бы ложное «не подошёл», и модель пошла бы гадать."""

    def stub_call(self, password=None, user='bob'):
        return CALL.format(args='{"user": "%s", "password": "%s"}' % (user, STUB if password is None else password))

    def refusal(self):
        """Текст последнего ответа — он обязан быть заполненным отказом, а не слотом."""
        answer = self.answers()[-1]
        self.assertTrue(self.meta_of(answer)['recognizer.refused'], self.text_of(answer))
        return self.text_of(answer)

    async def test_a_stub_as_a_secret_value_is_refused_before_the_body(self):
        self.right(self.agent_id, 'login')
        self.say(self.agent_id, self.stub_call())
        text = self.refusal()
        self.assertIn('password', text, 'отказ называет аргумент: модель знает, куда положить значение')
        self.assertNotIn(SECRET, text, 'значения в отказе нет')
        self.assertEqual(self.started, [], 'тело не вызвано')
        self.assertEqual(self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic(), (),
                         'инструментальной активности нет')

    async def test_a_stub_returned_in_any_spelling_is_refused(self):
        """Сверка — не по сырому `==` (В6): та же строка без угловых скобок, в другом регистре и с чужими
        пробелами внутри — тоже заглушка, `==` промахнулся бы ровно там, где механика нужнее всего."""
        self.right(self.agent_id, 'login')
        for value in (STUB, STUB[1:-1], STUB.lower(), '  %s  ' % STUB, STUB.replace(' THE TOOL', '   THE    TOOL')):
            self.say(self.agent_id, self.stub_call(value))
            self.assertIn('password', self.refusal(), value[:40])
            self.assertEqual(self.started, [], value[:40])

    async def test_the_real_password_still_runs_and_the_stub_stands_in_the_feed(self):
        self.right(self.agent_id, 'login')
        message_id = self.say(self.agent_id, self.stub_call(SECRET))
        await self.body_got(SECRET)
        self.assertNotIn('recognizer.refused', self.meta_of(self.answers()[-1]))
        self.assertIn(STUB, self.message_text(message_id), 'в ленте — заглушка, настоящее значение только телу')

    async def test_a_refused_stub_call_hides_the_secret_of_the_sibling_call(self):
        """Сокрытие в `finally` общее для всех исходов: рядом с отказанным вызовом-заглушкой исполняется вызов с
        настоящим паролем — секрет не переживает обработчик."""
        self.right(self.agent_id, 'login')
        message_id = self.say(self.agent_id, self.stub_call(SECRET) + '\n' + self.stub_call())
        await self.body_got(SECRET)
        self.assertNotIn(SECRET, self.message_text(message_id))
        self.assertEqual(len(self.answers()), 2, 'два вызова — два ответа подряд')

    async def test_the_refusal_does_not_grow_the_record_error_streak(self):
        """Отказ по заглушке — не ошибка записи вызова: вызов записан правильно, сломано только значение. Серии
        `recognizer.error_streak` он не копит (порог `[remarks].sample_after` = 3) и образец вызова не дописывает."""
        self.right(self.agent_id, 'login')
        for _attempt in range(4):
            self.say(self.agent_id, self.stub_call())
        self.assertNotIn('tool: login', self.refusal(), 'образца вызова к отказу нет')
        activity = self.acts.kernel_find_activity_atomic(self.agent_id)
        found, value = activity.meta.find_visible('recognizer.error_streak')
        self.assertFalse(found and value, f'серия ошибок записи: {value!r}')

    async def test_a_stub_in_an_ordinary_argument_runs_the_tool(self):
        """Заглушка в не-секретном аргументе — беда команды, а не секретная механика: такой тул исполняется."""
        self.right(self.agent_id, 'read_file')
        self.say(self.agent_id, '<tool_call>{{"name": "read_file", "arguments": {{"path": "{stub}"}}}}</tool_call>'
                    .format(stub=STUB))
        await wait_until_async(lambda: bool(self.started))
        self.assertNotIn('recognizer.refused', self.meta_of(self.answers()[-1]))
        self.assertEqual(self.started[0]['path'], STUB)

    async def test_a_stub_in_a_payload_call_refuses_the_chain(self):
        """Нагрузка обёртки разбирается как вызов своего тула, поэтому секрет проверяется по его регистрации."""
        self.register_tool('run_later', arguments=(), wraps_next_call=True)
        self.right(self.agent_id, 'run_later')
        self.right(self.agent_id, 'login')
        self.say(self.agent_id, '<tool_call>{"name": "run_later", "arguments": {}}</tool_call>\n' + self.stub_call())
        self.assertIn('password', self.refusal(), 'отказ — по секретному аргументу тула нагрузки')
        self.assertEqual(self.started, [])


class RefusalReasonTest(SecretsCase):
    """Причина провала ограничения уходит текстом в ленту (объяснение отказа); у секретного аргумента значение в ней —
    утечка секрета. Значение секрета в объяснение не попадает ни прямо, ни через доп-переменную `uses` (разбор прав
    02.11, дыра Д13)."""
    # причина `str.as_number` цитирует значение («строка '…' — не число») — как и многие утверждения движка
    SHORT = ('    constraint: |\n      assert: str.as_number\n      inner:\n        assert: num.in_range\n'
             '        min: 0\n        max: 9\n')

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.explained = []

        def explained(payload):                 # объяснение отказа — в ленту инструментальной активности
            for _activity, message in added_messages(payload):
                if message.meta.find_visible('forward_group')[0]:
                    self.explained.append(''.join(chunk.text for chunk in message.chunks_non_atomic()))
        with as_module(TESTER):
            self.kernel.events.kernel_subscribe_atomic('after_kernel_add_message_atomic', explained, FORM_SYNC)

    async def refused(self, extra):
        self.right(self.agent_id, 'login', extra=extra)
        self.say(self.agent_id, CALL.format(args='{"user": "bob", "password": "%s"}' % SECRET))
        await wait_until_async(lambda: bool(self.explained))
        self.assertEqual(self.started, [], 'тул не запущен')
        return '\n'.join(self.explained)

    async def test_a_failed_secret_constraint_keeps_the_value_out_of_the_feed(self):
        user = '  user:\n    constraint: |\n      assert: str.length_in_range\n      min: 1\n      max: 92\n'
        text = await self.refused('arguments:\n' + user + '  password:\n' + self.SHORT)
        self.assertNotIn(SECRET, text)
        self.assertIn('password', text, 'аргумент назван — модель знает, что не прошло')

    async def test_a_secret_used_by_another_constraint_keeps_the_value_out_of_the_feed(self):
        user = ('  user:\n    uses:\n      - password\n    constraint: |\n      assert: dict.value_asserts\n'
                '      key: password\n      inner:\n        assert: str.as_number\n        inner:\n'
                '          assert: num.in_range\n          min: 0\n          max: 9\n')
        password = '  password:\n    constraint: |\n      assert: str.length_in_range\n      min: 1\n      max: 92\n'
        text = await self.refused('arguments:\n' + user + password)
        self.assertNotIn(SECRET, text)
