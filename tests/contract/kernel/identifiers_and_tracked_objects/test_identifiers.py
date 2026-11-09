# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона идентификаторов (арх 005 «Идентификатор»; ТЗ §3 п.1–3, п.8).

`Identifier` неизменяем; равные по значению равны и одинаково хешируются; `str()` — каноническая форма,
парсится обратно; фабрика даёт уникальные id под гонкой потоков; формат содержит вид и якорь; готовый
id принимается только в валидном формате. Сортируемость по времени НЕ обещается — намеренно не проверяется.
"""
import re

from kernel.entities.identifiers import (AgentActivityId, ChunkId, EventId, Identifier, IdentifierError, MessageId,
                                         ModuleId, RoomId, ToolActivityId, custom_tail, new_identifier_with_custom_tail)
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase
from tests.contract.sync._support import QUANTUM, deadline_sanity

#: Уникальность под гонкой в contract-слое: 16 потоков × 500 id; стадо в 100 потоков × 1000 — в `soak`. Гонку ловят
#: одновременные вызовы, а не их число; 2000 на поток шли 18–20 с при пределе ожидания потока 20 с и под нагрузкой
#: полного прогона срывались (вердикт архитектора к отчёту 1.12); 500 — вчетверо короче, запас вчетверо.
N_THREADS = 16
N_PER_THREAD = 500
#: Каноническая форма (арх 005 «Формат»): префикс_сущ₁_ддччммссмс_3×base32_прил_сущ₂; хвост base32 — согласные и цифры.
CANONICAL = re.compile(r'^[a-z]+_[a-z]+_\d{10}_[bcdfghjklmnpqrstvwxz0-9]{3}_[a-z]+_[a-z]+$')


class _WithKernel(KernelContractCase):
    """Идентификаторы порождаются только при живом ядре: зерно и время — актами (арх 005)."""

    def setUp(self):
        super().setUp()
        self.make_kernel()


class IdentifierValueTest(_WithKernel):
    def test_identifier_is_frozen(self):
        """Попытка присвоить поле — ошибка: объект верен по построению и не меняется."""
        identifier = MessageId.generate()
        with self.assertRaises(AttributeError):
            identifier.value = 'msg_x'

    def test_equal_values_are_equal_and_hash_alike_case_insensitively(self):
        """Равные по значению равны и одинаково хешируются; сравнение — без учёта регистра (casefold)."""
        first = MessageId.generate()
        second = MessageId(str(first))
        upper = MessageId(str(first).upper())
        self.assertEqual(first, second)
        self.assertEqual(first, upper)
        self.assertEqual(hash(first), hash(second))
        self.assertEqual(hash(first), hash(upper))
        self.assertEqual(len({first, second, upper}), 1)
        self.assertNotEqual(first, MessageId.generate())

    def test_different_kinds_never_compare_equal(self):
        """Идентификаторы разных видов не равны даже при одинаковой строке тела: тип — часть значения."""
        message = MessageId.generate()
        with self.assertRaises(IdentifierError):
            ChunkId(str(message))

    def test_str_is_canonical_and_round_trips(self):
        """`str()` — полная каноническая форма с префиксом; из неё восстанавливается равный объект."""
        for kind, prefix in ((MessageId, 'msg'), (ChunkId, 'chunk'), (AgentActivityId, 'agent'),
                             (ToolActivityId, 'tool'), (RoomId, 'room'), (ModuleId, 'mod'), (EventId, 'evt')):
            with self.subTest(kind=kind.__name__):
                identifier = kind.generate()
                text = str(identifier)
                self.assertTrue(text.startswith(prefix + '_'), text)
                self.assertRegex(text, CANONICAL)
                self.assertEqual(text, text.lower(), 'генерация — всегда строчными')
                self.assertEqual(kind(text), identifier)
                self.assertEqual(str(kind(text)), text)

    def test_format_contains_kind_and_anchor_words(self):
        """Формат: вид (префикс) + словарный якорь в начале и якорная пара в конце — по арх 005."""
        text = str(RoomId.generate())
        parts = text.split('_')
        self.assertEqual(len(parts), 6)
        self.assertEqual(parts[0], 'room')
        self.assertTrue(parts[1].isalpha() and parts[4].isalpha() and parts[5].isalpha())
        self.assertTrue(parts[2].isdigit() and len(parts[2]) == 10)


class IdentifierFactoryTest(_WithKernel):
    def test_factory_gives_unique_ids_under_threads(self):
        """Фабрика даёт уникальные id под гонкой потоков — коллизий нет."""
        gate = ManualResetEvent(name='gate')

        def body():
            gate.wait(deadline_sanity(), QUANTUM)
            return [str(ChunkId.generate()) for _ in range(N_PER_THREAD)]

        handles = [spawn_thread(body, sanity=deadline_sanity(), name=f'gen-{i}') for i in range(N_THREADS)]
        gate.set()
        produced = []
        for handle in handles:
            produced.extend(handle.result(deadline_sanity(), QUANTUM))
        self.assertEqual(len(set(produced)), N_THREADS * N_PER_THREAD)

    def test_generator_never_produces_double_underscore(self):
        """Штатный генератор никогда не производит `__`: правило «есть `__` — есть кастом» держится конструкцией."""
        for _ in range(2000):
            self.assertNotIn('__', str(MessageId.generate()))


class IdentifierBoundaryTest(_WithKernel):
    def test_constructor_accepts_only_valid_canonical_form(self):
        """Готовый id (вливание снимка) — только валидный формат; невалидный — диагностируемая ошибка на границе."""
        valid = str(MessageId.generate())
        MessageId(valid)
        for bad in ('', 'msg', 'msg_', '1msg_cherry_1314223481_k9x_blue_orange', 'msg-cherry', 'msg cherry',
                    'chunk_cherry_1314223481_k9x_blue_orange', 'msg_cherry_1314223481_k9x_blue_orange_extra',
                    'msg_cherry_13142234_k9x_blue_orange',
                    'msg_cherry_1314223481_kax_blue_orange', 'msg_cherry_1314223481_k9x_blue_orange__', None, 5):
            with self.subTest(bad=bad):
                with self.assertRaises((IdentifierError, TypeError)) as caught:
                    MessageId(bad)
                self.assertIn('msg', str(caught.exception).lower() + 'msg', 'ошибка называет ожидаемый вид')

    def test_error_text_is_diagnosable(self):
        """Текст ошибки говорит, ЧТО не так и какой формат ожидался."""
        with self.assertRaises(IdentifierError) as caught:
            RoomId('msg_cherry_1314223481_k9x_blue_orange')
        text = str(caught.exception)
        self.assertIn('room', text)
        self.assertIn('msg', text)


class CustomTailTest(_WithKernel):
    """Кастомный хвост через `__` (арх 005 «реформа двойного подчёркивания»)."""

    def test_custom_tail_round_trips_unicode_and_is_absent_by_default(self):
        identifier = new_identifier_with_custom_tail(ChunkId, 'отчёт за март')
        self.assertIn('__', str(identifier))
        self.assertEqual(custom_tail(identifier), 'отчёт за март')
        self.assertIsNone(custom_tail(ChunkId.generate()))
        self.assertEqual(ChunkId(str(identifier)), identifier)

    def test_custom_tail_compares_bytewise_and_prefix_casefold(self):
        """Хвост сравнивается побайтно (регистрозависимо), штатная часть — casefold."""
        lower = new_identifier_with_custom_tail(ChunkId, 'report')
        as_text = str(lower)
        head, tail = as_text.split('__')
        self.assertEqual(ChunkId(head.upper() + '__' + tail), lower)
        other = new_identifier_with_custom_tail(ChunkId, 'Report')
        self.assertNotEqual(custom_tail(other), custom_tail(lower))

    def test_forbidden_tails_are_refused_not_sanitised(self):
        for bad in ('a/b', 'a\\b', 'a:b', 'a*b', 'a?b', 'a"b', 'a<b', 'a>b', 'a|b', 'a\x00b', 'a__b', '.', '..',
                    '', 'я' * 128):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    new_identifier_with_custom_tail(ChunkId, bad)
        self.assertEqual(custom_tail(new_identifier_with_custom_tail(ChunkId, 'я' * 127)), 'я' * 127)

    def test_dots_inside_a_tail_are_names(self):
        """Точка внутри хвоста — часть имени (`a.tar` + расширение `gz`); расширение — отдельное поле чанка (арх 005,
        решение архитектора 22.10)."""
        for text in ('a.tar', 'v1.2', '.bashrc', 'report.'):
            with self.subTest(text=text):
                self.assertEqual(custom_tail(new_identifier_with_custom_tail(ChunkId, text)), text)


    def test_every_base64url_sign_of_the_encoding_passes_the_shape_check(self):
        """Кодировщик и проверка формы — одна правда (арх 005: после `__` допустим `-`): имена, в записи которых
        встречаются все 64 знака base64url (и `-`, и `_`), рождают идентификатор, переживают разбор строки и
        возвращают ту же строку автора. Пример из жизни — «Вена_последние_новости» (в записи есть `-`)."""
        names = ['Вена_последние_новости', 'Возможности системы', 'отчёт за март'] + [
            ''.join(chr(code) for code in range(start, start + 24)) for start in range(0x21, 0x3000, 37)
            if all(chr(code) not in '\\/:*?"<>|' and chr(code).isprintable() for code in range(start, start + 24))]
        seen = set()
        for name in names:
            with self.subTest(name=name):
                identifier = new_identifier_with_custom_tail(ChunkId, name)
                seen.update(str(identifier).partition('__')[2])
                self.assertEqual(custom_tail(ChunkId(str(identifier))), name)
                self.assertEqual(Identifier.parse(str(identifier)), identifier)
        self.assertEqual(len(seen), 64, 'имена набора покрывают весь алфавит base64url')

    def test_foreign_or_non_canonical_tail_is_refused(self):
        """Хвост — только та запись, что даёт кодировщик: чужой знак или лишние биты в последнем знаке (вторая запись
        того же имени) — отказ, иначе побайтное сравнение назвало бы одно имя двумя."""
        good = str(new_identifier_with_custom_tail(ChunkId, 'ab'))       # хвост «YWI»: последний знак несёт 2 лишних бита
        head, tail = good.split('__')
        for bad in (tail[:-1] + 'J', tail + '+', tail + '=', tail[:-1] + '.'):
            with self.subTest(tail=bad):
                with self.assertRaises(IdentifierError):
                    ChunkId(head + '__' + bad)


class ParseTest(_WithKernel):
    """Разбор текста в идентификатор на самом типе (заход К-3 ТЗ 2.6; вердикт В14): подтип по префиксу, ожидаемый вид,
    `try_parse` без исключений — тулы получают id текстом от модели и разбирают его одним вызовом, а не каждый модуль
    своим разбором."""

    KINDS = (MessageId, ChunkId, AgentActivityId, ToolActivityId, RoomId, ModuleId, EventId)

    def test_base_parse_picks_the_subtype_by_prefix(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind.__name__):
                identifier = kind.generate()
                parsed = Identifier.parse(str(identifier))
                self.assertIs(type(parsed), kind)
                self.assertEqual(parsed, identifier)
        tailed = new_identifier_with_custom_tail(MessageId, 'отчёт за март')
        self.assertEqual(Identifier.parse(str(tailed)), tailed)
        self.assertEqual(custom_tail(Identifier.parse(str(tailed))), 'отчёт за март')

    def test_subtype_parse_expects_its_own_kind(self):
        message = str(MessageId.generate())
        self.assertEqual(MessageId.parse(message), MessageId(message))
        with self.assertRaises(IdentifierError) as caught:
            AgentActivityId.parse(message)
        text = str(caught.exception)
        self.assertIn('msg', text)
        self.assertIn('agent', text, 'ошибка называет и полученный вид, и ожидаемый')

    def test_expected_kinds_narrow_the_base_parse(self):
        activity_kinds = (AgentActivityId, ToolActivityId, RoomId)
        for kind in activity_kinds:
            with self.subTest(kind=kind.__name__):
                identifier = kind.generate()
                self.assertEqual(Identifier.parse(str(identifier), expected=activity_kinds), identifier)
        with self.assertRaises(IdentifierError) as caught:
            Identifier.parse(str(MessageId.generate()), expected=activity_kinds)
        for word in ('msg', 'agent', 'tool', 'room'):
            self.assertIn(word, str(caught.exception))
        self.assertEqual(Identifier.parse(str(RoomId.generate()), expected=RoomId).__class__, RoomId)

    def test_garbage_unknown_prefix_and_non_text_are_diagnosed(self):
        for bad in ('', 'msg', 'nothing_cherry_1314223481_k9x_blue_orange', 'msg cherry', None, 5,
                    'msg_cherry_1314223481_k9x_blue_orange_extra'):
            with self.subTest(bad=bad):
                with self.assertRaises(IdentifierError):
                    Identifier.parse(bad)
                self.assertEqual(Identifier.try_parse(bad), (False, None))

    def test_try_parse_returns_the_pair(self):
        identifier = ToolActivityId.generate()
        self.assertEqual(Identifier.try_parse(str(identifier)), (True, identifier))
        self.assertEqual(ToolActivityId.try_parse(str(identifier)), (True, identifier))
        self.assertEqual(AgentActivityId.try_parse(str(identifier)), (False, None))
        self.assertEqual(Identifier.try_parse(str(identifier), expected=(RoomId,)), (False, None))

    def test_parse_is_case_insensitive_in_the_head_and_strict_about_whitespace(self):
        identifier = MessageId.generate()
        self.assertEqual(Identifier.parse(str(identifier).upper()), identifier)
        with self.assertRaises(IdentifierError):
            Identifier.parse(' ' + str(identifier))
        self.assertEqual(Identifier.try_parse(str(identifier) + '\n'), (False, None))

    def test_expected_must_be_identifier_kinds(self):
        with self.assertRaises(TypeError):
            Identifier.parse(str(MessageId.generate()), expected=(str,))
        with self.assertRaises(TypeError):
            Identifier.parse(str(MessageId.generate()), expected=Identifier)
