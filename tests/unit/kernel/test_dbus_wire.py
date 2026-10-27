# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разметка сообщений D-Bus `kernel/lib/dbus.py` (ТЗ `TZ_kernel_protected_settings` §2.4: свой минимальный клиент
к Secret Service — сторонних либ в системе нет). Байты — по спецификации D-Bus («Marshaling (Wire Format)»):
little-endian, выравнивание каждого типа от начала сообщения, длина массива — без выравнивания перед первым
элементом. Разговор с настоящим `dbus-daemon` — в contract-тестах актов `protected.keystore.*`."""
import unittest

from kernel.lib import dbus


class SignatureTest(unittest.TestCase):
    def test_split_complete_types(self):
        self.assertEqual(dbus.split_signature('sa{sv}(oayays)ao'), ['s', 'a{sv}', '(oayays)', 'ao'])
        self.assertEqual(dbus.split_signature(''), [])

    def test_bad_signatures(self):
        for bad in ('a', '(s', 'a{s}', '{sv}', 'z', 'a{vs}'):
            with self.subTest(signature=bad), self.assertRaises(dbus.DBusWireError):
                dbus.split_signature(bad)


class MarshalTest(unittest.TestCase):
    def test_hand_computed_bytes(self):
        cases = (
            ('s', ['ab'], b'\x02\x00\x00\x00ab\x00'),
            ('yu', [1, 2], b'\x01\x00\x00\x00\x02\x00\x00\x00'),
            ('b', [True], b'\x01\x00\x00\x00'),
            ('g', ['s'], b'\x01s\x00'),
            ('o', ['/a'], b'\x02\x00\x00\x00/a\x00'),
            ('ay', [b'\x19\x92'], b'\x02\x00\x00\x00\x19\x92'),
            # массив структур: длина 2, выравнивание до 8 перед первой структурой — в длину не входит
            ('a(yy)', [[(1, 2)]], b'\x02\x00\x00\x00' + b'\x00' * 4 + b'\x01\x02'),
            ('v', [('s', 'x')], b'\x01s\x00\x00\x01\x00\x00\x00x\x00'),
            ('a{ss}', [{'k': 'v'}], b'\x0e\x00\x00\x00' + b'\x00' * 4 + b'\x01\x00\x00\x00k\x00\x00\x00'
                                    b'\x01\x00\x00\x00v\x00'),
        )
        for signature, values, expected in cases:
            with self.subTest(signature=signature):
                self.assertEqual(dbus.marshal(signature, values), expected)

    def test_alignment_is_from_the_message_start(self):
        self.assertEqual(dbus.marshal('u', [7], offset=1), b'\x00\x00\x00\x07\x00\x00\x00')

    def test_round_trip(self):
        cases = (
            ('ybnqiuxtd', [255, True, -2, 3, -4, 5, -6, 7, 1.5]),
            ('sogv', ['текст', '/org/x', 'a{sv}', ('ay', b'\x00\x01')]),
            ('a{sv}(oayays)ao', [{'a': ('s', '1'), 'b': ('u', 2)}, ('/s', b'', b'secret', 'text/plain'),
                                 ['/x/1', '/x/2']]),
            ('aay', [[b'', b'\x01', b'\x02\x03']]),
            ('a{oa(ss)}', [{'/p': [('k', 'v')]}]),
        )
        for signature, values in cases:
            with self.subTest(signature=signature):
                data = dbus.marshal(signature, values)
                decoded, end = dbus.unmarshal(signature, data)
                self.assertEqual(end, len(data))
                self.assertEqual(decoded, [tuple(v) if isinstance(v, tuple) else v for v in values])

    def test_type_mismatch_is_refused(self):
        for signature, values in (('s', [1]), ('u', ['x']), ('u', [-1]), ('y', [256]), ('o', ['no-slash']),
                                  ('ay', ['text'])):
            with self.subTest(signature=signature, values=values), self.assertRaises(dbus.DBusWireError):
                dbus.marshal(signature, values)


class MessageTest(unittest.TestCase):
    def test_method_call_round_trip(self):
        data = dbus.method_call(5, destination='org.freedesktop.DBus', path='/org/freedesktop/DBus',
                                interface='org.freedesktop.DBus', member='NameHasOwner', signature='s',
                                body=['org.freedesktop.secrets'])
        self.assertEqual(data[:4], b'l\x01\x00\x01')
        message, used = dbus.parse_message(data)
        self.assertEqual(used, len(data))
        self.assertEqual(message.type, dbus.METHOD_CALL)
        self.assertEqual(message.serial, 5)
        self.assertEqual(message.member, 'NameHasOwner')
        self.assertEqual(message.body, ['org.freedesktop.secrets'])

    def test_partial_input_asks_for_more(self):
        data = dbus.method_call(1, destination='a.b', path='/', interface='a.b', member='M', signature='s',
                                body=['x' * 100])
        for cut in (0, 8, 16, len(data) - 1):
            with self.subTest(cut=cut):
                self.assertIsNone(dbus.parse_message(data[:cut]))

    def test_reply_and_error(self):
        reply = dbus.method_return(9, reply_serial=5, destination=':1.7', signature='b', body=[True])
        message, _ = dbus.parse_message(reply)
        self.assertEqual((message.type, message.reply_serial, message.body), (dbus.METHOD_RETURN, 5, [True]))
        error = dbus.error_message(10, reply_serial=5, destination=':1.7', name='org.example.Failed',
                                   text='не вышло')
        message, _ = dbus.parse_message(error)
        self.assertEqual((message.type, message.error_name, message.body), (dbus.ERROR, 'org.example.Failed',
                                                                          ['не вышло']))

    def test_unknown_endianness_is_refused(self):
        data = bytearray(dbus.method_return(1, reply_serial=1, destination=':1.1', signature='', body=[]))
        self.assertEqual(data[0], ord('l'))
        with self.assertRaises(dbus.DBusWireError):
            dbus.parse_message(b'X' + bytes(data[1:]))


class AuthTest(unittest.TestCase):
    def test_external_line(self):
        self.assertEqual(dbus.auth_external(1000), b'AUTH EXTERNAL 31303030\r\n')


if __name__ == '__main__':
    unittest.main()
