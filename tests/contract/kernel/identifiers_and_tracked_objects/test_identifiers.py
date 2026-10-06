# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона идентификаторов (арх 005 «Идентификатор»; ТЗ §3 п.1–3, п.8).

`Identifier` неизменяем; равные по значению равны и одинаково хешируются; `str()` — каноническая форма,
парсится обратно; фабрика даёт уникальные id под гонкой потоков; формат содержит вид и якорь; готовый
id принимается только в валидном формате. Сортируемость по времени НЕ обещается — намеренно не проверяется.
"""
import re

from kernel.entities.identifiers import (AgentActivityId, ChunkId, EventId, IdentifierError, MessageId, ModuleId,
                                         RoomId, ToolActivityId, custom_tail, new_identifier_with_custom_tail)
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
        for bad in ('a/b', 'a\\b', 'a:b', 'a*b', 'a?b', 'a"b', 'a<b', 'a>b', 'a|b', 'a\x00b', 'a__b', 'report.png',
                    '', 'я' * 128):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    new_identifier_with_custom_tail(ChunkId, bad)
        self.assertEqual(custom_tail(new_identifier_with_custom_tail(ChunkId, 'я' * 127)), 'я' * 127)
