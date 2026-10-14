# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.1–§4.2, §4.5: текстовый протокол — одна строка на сообщение; текстовые чанки склеиваются, бинарные
замещаются заглушкой в видимой форме чанка (или data-URI до порога); переносы — `\\v` с экраном удвоением;
приём лоялен к `\\n`, невалидный UTF-8 — символ замены с диагностикой; объектов нет; паспорт честен."""
import base64

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.transport import TransportCapabilityError
from tests._support import world
from tests.contract.kernel.transport_075._support import (TransportContractCase, as_module, payload, text_only)


class TextEncodingTest(TransportContractCase):
    def test_single_text_chunk_is_a_line(self):
        self.make_transport_kernel()                 # сущности рождаются только при живом ядре (время, идентификаторы)
        protocol = self.text_protocol()
        data, hold = protocol.encode_message(text_only('привет'))
        self.assertEqual(bytes(data), 'привет\r\n'.encode('utf-8'))
        self.assertIsNone(hold)

    def test_text_chunks_are_concatenated_and_empty_message_is_empty_line(self):
        self.make_transport_kernel()
        protocol = self.text_protocol()
        data, _ = protocol.encode_message(text_only('a', 'b', 'c'))
        self.assertEqual(bytes(data), b'abc\r\n')
        data, _ = protocol.encode_message(Message(()))
        self.assertEqual(bytes(data), b'\r\n')
        data, _ = protocol.encode_message(text_only(''))
        self.assertEqual(bytes(data), b'\r\n')

    def test_newlines_become_vt_after_escaping_live_vt(self):
        self.make_transport_kernel()
        protocol = self.text_protocol()
        data, _ = protocol.encode_message(text_only('a\nb\v\nc\v\v'))
        # Сначала экран живого \v (\v → \v\v), потом перенос (\n → \v): порядок строг.
        self.assertEqual(bytes(data), b'a\x0bb\x0b\x0b\x0bc\x0b\x0b\x0b\x0b\r\n')

    def test_binary_chunk_becomes_visible_name_stub(self):
        kernel = self.make_transport_kernel()
        chunk = self.hot_chunk(kernel, payload(100, 1), type_hint='image/png', extension='png')
        protocol = self.text_protocol(kernel)
        message = Message((TextChunk('до'), chunk, TextChunk('после')))
        data, _ = protocol.encode_message(message)
        self.assertEqual(bytes(data).decode('utf-8'), f'до {chunk.visible_name} после\r\n')
        # Сосед уже кончается пробелом — второй пробел не добавляется; сосед пуст — пробела нет.
        data, _ = protocol.encode_message(Message((TextChunk('до '), chunk)))
        self.assertEqual(bytes(data).decode('utf-8'), f'до {chunk.visible_name}\r\n')
        data, _ = protocol.encode_message(Message((chunk,)))
        self.assertEqual(bytes(data).decode('utf-8'), f'{chunk.visible_name}\r\n')

    def test_binary_chunk_below_limit_becomes_data_uri(self):
        kernel = self.make_transport_kernel()
        body = payload(64, 2)
        chunk = self.hot_chunk(kernel, body, type_hint='image/png', extension='png')
        protocol = self.text_protocol(kernel, inline_binary_limit=64)
        data, _ = protocol.encode_message(Message((chunk,)))
        expected = 'data:image/png;base64,' + base64.b64encode(body).decode('ascii') + '\r\n'
        self.assertEqual(bytes(data).decode('utf-8'), expected)
        # На байт больше порога — заглушка; без подсказки типа — application/octet-stream.
        bigger = self.hot_chunk(kernel, payload(65, 3))
        data, _ = protocol.encode_message(Message((bigger,)))
        self.assertEqual(bytes(data).decode('utf-8'), f'{bigger.visible_name}\r\n')
        plain = self.hot_chunk(kernel, b'xy')
        data, _ = protocol.encode_message(Message((plain,)))
        self.assertTrue(bytes(data).startswith(b'data:application/octet-stream;base64,'))

    def test_meta_ids_author_and_time_leave_no_trace(self):
        kernel = self.make_transport_kernel()
        message = text_only('x')
        with as_module('mod_m'):
            message.meta.set(AREA_SEMILOCAL, 'mod_m.kind', 'note')
        data, _ = self.text_protocol(kernel).encode_message(message)
        self.assertEqual(bytes(data), b'x\r\n')

    def test_capabilities_and_objects(self):
        self.make_transport_kernel()
        protocol = self.text_protocol()
        caps = protocol.capabilities
        self.assertTrue(caps.encode_text_chunks and caps.decode_text_chunks)
        self.assertTrue(caps.encode_binary_chunks)
        self.assertFalse(caps.decode_binary_chunks)
        self.assertFalse(caps.encode_meta_and_ids or caps.decode_meta_and_ids)
        self.assertFalse(caps.encode_objects or caps.decode_objects)
        self.assertTrue(caps.lossy)
        with self.assertRaises(TransportCapabilityError):
            protocol.encode_object({'a': 1})
        with self.assertRaises(AttributeError):
            caps.lossy = False


class TextDecodingTest(TransportContractCase):
    STREAM = b'one\r\ntwo\ntri\x0b\x0bx\x0by\r\r\n\r\n{"a":1}\r\n{"b":2}\r\n'

    def _texts(self, units):
        out = []
        for unit in units:
            self.assertEqual(unit.kind, 'message')
            chunks = unit.value.chunks_non_atomic()
            out.append(''.join(chunk.text for chunk in chunks) if chunks else None)
        return out

    def test_any_slicing_gives_the_same_messages(self):
        expected = ['one', 'two', 'tri\vx\ny\r', None, '{"a":1}', '{"b":2}']
        protocol = self.text_protocol(self.make_transport_kernel())
        self.assertEqual(self._texts(self.feed_all(protocol.decoder(), self.STREAM)), expected)
        self.assertEqual(self._texts(self.feed_all(protocol.decoder(), self.STREAM, step=1)), expected)
        rnd = world.seeded_random(7)
        for _ in range(20):
            decoder = protocol.decoder()
            units, position = [], 0
            while position < len(self.STREAM):
                step = rnd.randint(1, 9)
                units.extend(decoder.feed(self.STREAM[position:position + step]))
                position += step
            units.extend(decoder.finish())
            self.assertEqual(self._texts(units), expected)

    def test_decoded_message_shape(self):
        unit = self.feed_all(self.text_protocol(self.make_transport_kernel()).decoder(), b'line\r\n')[0]
        message = unit.value
        self.assertIsInstance(message, Message)
        self.assertIsNone(message.author)
        self.assertEqual(len(message.chunks_non_atomic()), 1)
        self.assertIsInstance(message.chunks_non_atomic()[0], TextChunk)
        self.assertEqual(tuple(message.meta.pairs()), ())
        self.assertEqual(unit.diagnostics, ())

    def test_invalid_utf8_becomes_replacement_with_diagnostic(self):
        units = self.feed_all(self.text_protocol(self.make_transport_kernel()).decoder(), b'ab\xff\xfecd\r\nok\r\n')
        self.assertEqual(units[0].value.chunks_non_atomic()[0].text, 'ab��cd')
        self.assertEqual(len(units[0].diagnostics), 1)
        self.assertIn('UTF-8', units[0].diagnostics[0].text)
        self.assertEqual(units[1].diagnostics, ())

    def test_tail_without_terminator_is_delivered_at_finish(self):
        kernel = self.make_transport_kernel()
        decoder = self.text_protocol(kernel).decoder()
        self.assertEqual(decoder.feed(b'tail'), ())
        units = decoder.finish()
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].value.chunks_non_atomic()[0].text, 'tail')
        self.assertEqual(self.text_protocol(kernel).decoder().finish(), ())
