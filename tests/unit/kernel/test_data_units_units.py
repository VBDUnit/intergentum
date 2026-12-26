# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты единиц информации: замкнутый набор `Value`, алфавит имён, разбор префиксов, предикаты, формат
печати вызова и первого сообщения, параметры создания (замысел автора; канон — в contract-тестах)."""
from tests._support.chunk_records import recorded_chunk
import datetime
import decimal
import fractions

from kernel.activities.model import first_message_parts
from kernel.tools.printing import call_chunks, format_tool_call
from kernel.tools.texts import FIRST_MESSAGE
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId
from kernel.entities.meta import (AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL, MetaKey, MetaKeyError, MetaRecord,
                                  MetaValueError, storage_key, validate_key_name, validate_value, visible_key)
from kernel.entities.predicates import (ANY, COND_GREATER, MessagePredicate, PredicateError, SearchOptions)
from tests.base import FmaosTestCase


class ValueTest(FmaosTestCase):
    def test_closed_set(self):
        for good in (1, 1.5, True, 'x', None, decimal.Decimal(1), fractions.Fraction(1, 2), datetime.datetime(2026, 1, 1),
                     datetime.timedelta(1), [1], (1,), {1}, frozenset({1}), {'a': [(1, 2)]}, {(1, 'a'): 2}):
            self.assertIs(validate_value(good), good)
        for bad in (b'', bytearray(), object(), {1.5: 1}, {b'k': 1}, [object()], complex(1, 1)):
            with self.assertRaises(MetaValueError):
                validate_value(bad)

    def test_cycle_detected_and_shared_subobject_allowed(self):
        shared = [1]
        validate_value({'a': shared, 'b': shared})          # одна и та же ветка дважды — не цикл
        loop = {'k': None}
        loop['k'] = loop
        with self.assertRaises(MetaValueError):
            validate_value(loop)


class KeyTest(FmaosTestCase):
    def test_alphabet_and_casefold(self):
        self.assertEqual(validate_key_name('Compress.Disable'), 'compress.disable')
        self.assertEqual(validate_key_name('a_b-c+d!e^f%g&h(i)j[k]l{m}n#o,p;q'), 'a_b-c+d!e^f%g&h(i)j[k]l{m}n#o,p;q')
        for bad in ('', '9a', 'a b', 'a/b', '*a', 'ключ', None):
            with self.assertRaises(MetaKeyError):
                validate_key_name(bad)

    def test_full_name_is_a_representation_and_storage_key_is_area_space_name(self):
        """Полное имя — представление ключа (вердикт по вопросу 1 второго ревью), парсера у него нет; ключ хранилища —
        область, пространство владельца (только у локальных) и имя; владелец — в записи."""
        self.assertEqual(MetaKey(AREA_GLOBAL, 'type', None).full, 'type')
        self.assertEqual(MetaKey(AREA_LOCAL, 'kitchen', 'a').full, 'a/kitchen')
        self.assertEqual(MetaKey(AREA_SEMILOCAL, 'state', 'a').full, '*a/state')
        self.assertEqual(storage_key(AREA_GLOBAL, 'type', 'a'), (AREA_GLOBAL, None, 'type'))
        self.assertEqual(storage_key(AREA_LOCAL, 'kitchen', 'a'), (AREA_LOCAL, 'a', 'kitchen'))
        self.assertEqual(storage_key(AREA_SEMILOCAL, 'state', 'a'), (AREA_SEMILOCAL, None, 'state'))
        self.assertEqual(visible_key((AREA_SEMILOCAL, None, 'state'), MetaRecord('a', 1)),
                         MetaKey(AREA_SEMILOCAL, 'state', 'a'))
        self.assertEqual(visible_key((AREA_GLOBAL, None, 'type'), MetaRecord(None, 1)), MetaKey(AREA_GLOBAL, 'type', None))


class PredicateTest(FmaosTestCase):
    def test_declarative_only_and_validation(self):
        with self.assertRaises(PredicateError):
            MessagePredicate()
        with self.assertRaises(PredicateError):
            MessagePredicate(author=lambda m: True)
        with self.assertRaises(PredicateError):
            MessagePredicate(meta_condition=COND_GREATER)
        with self.assertRaises(PredicateError):
            MessagePredicate(meta_key='k', kind='weird')
        with self.assertRaises(PredicateError):
            SearchOptions(limit=0)
        self.assertIs(MessagePredicate(meta_key='k').author, ANY)


class FormattingTest(FmaosTestCase):
    def test_tool_call_yaml_lane(self):
        # Без ядра идентификаторы не генерируются (актов времени нет) — готовая строка с хвостом «data» (base64url).
        chunk = recorded_chunk(TextChunk('x', extension='csv'), ChunkId('chunk_cherry_1314223481_k9x_blue_orange__ZGF0YQ'))
        arguments = (('path', '/a'), ('note', 'l1\nl2'), ('files', (chunk,)))
        text, chunks = format_tool_call('read_file', arguments), call_chunks(arguments)
        self.assertEqual(text, 'tool: read_file\npath: /a\nnote: |-\n  l1\n  l2\nfiles: attach_cherry_1314223481_k9x_blue_orange__data.csv')
        self.assertEqual(chunks, (chunk,))

    def test_first_message_is_neutral(self):
        texts = FIRST_MESSAGE['ru']
        self.assertEqual(first_message_parts('noop', (), texts), ('# тул `noop` вызван без аргументов',))
        parts = first_message_parts('sum', (('a', '1'),), texts)
        self.assertEqual(parts, ('# тул `sum` вызван с аргументами:\na: 1\n# это все аргументы, переданные тулу',))
        parts = first_message_parts('login', (('password', 'pw'),), texts, {'password'}, '[скрыто]')
        self.assertNotIn('pw', parts[0])
        self.assertIn('[скрыто]', parts[0])


class ParamsTest(FmaosTestCase):
    def test_params_validate_on_the_border(self):
        with self.assertRaises(ValueError):
            ToolLaunchParams('')
        with self.assertRaises(TypeError):
            ToolLaunchParams('t', (('a', 1),))
        # 020 §1. Пустой набор допустим, смесь чанка и строки — нет.
        self.assertEqual(ToolLaunchParams('t', (('a', ()),)).arguments, (('a', ()),))
        with self.assertRaises(TypeError):
            ToolLaunchParams('t', (('a', (TextChunk('x'), 'y')),))
        params = ToolLaunchParams('t', (('a', TextChunk('x')),), ((AREA_GLOBAL, 'k', 1),))
        self.assertEqual(len(params.arguments[0][1]), 1, 'одиночный чанк — набор из одного')
        with self.assertRaises(ValueError):
            AgentActivityParams((('nowhere', 'k', 1),))
        with self.assertRaises(MetaValueError):
            AgentActivityParams(((AREA_GLOBAL, 'k', b'x'),))
