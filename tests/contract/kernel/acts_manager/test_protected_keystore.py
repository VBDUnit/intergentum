# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хранилища ключей ОС — приватные акты `protected.keystore.*` (ТЗ `TZ_kernel_protected_settings` §2.4, §3). Linux:
Secret Service через настоящий `dbus-daemon` с поддельной службой секретов — разметка клиента проверяется эталонной
шиной. Windows (DPAPI) и macOS (связка ключей) на этой машине — честный отказ «не та ОС»; их проверка — на своих ОС."""
import unittest

from kernel.acts import ActNotRegisteredError
from kernel.acts.errors import ActRefusedRuntimeError
from tests._support import fake_secret_service, world
from tests.contract.kernel.acts_manager._support import ActsContractCase, as_module

ATTRIBUTES = {'application': 'settings-key', 'id': '1992'}
NAMES = ('protected.keystore.dpapi.protect', 'protected.keystore.dpapi.unprotect',
         'protected.keystore.keychain.store', 'protected.keystore.keychain.load',
         'protected.keystore.keychain.remove', 'protected.keystore.secret_service.store',
         'protected.keystore.secret_service.load', 'protected.keystore.secret_service.remove')


class KeystoreVisibilityTest(ActsContractCase):
    def test_private(self):
        kernel = self.make_acts_kernel()
        for name in NAMES:
            with self.subTest(act=name):
                self.assertIsNotNone(kernel.acts.kernel_get_act_atomic(name))
                with as_module('user'), self.assertRaises(ActNotRegisteredError):
                    kernel.acts.kernel_get_act_atomic(name)

    @unittest.skipIf(world.PLATFORM == 'win32', 'на Windows DPAPI есть — отказа «не та ОС» не будет')
    def test_dpapi_elsewhere_refuses(self):
        kernel = self.make_acts_kernel()
        with self.assertRaises(ActRefusedRuntimeError):
            kernel.acts.kernel_get_act_atomic('protected.keystore.dpapi.protect').run(b'x')

    @unittest.skipIf(world.PLATFORM == 'darwin', 'на macOS связка ключей есть — отказа «не та ОС» не будет')
    def test_keychain_elsewhere_refuses(self):
        kernel = self.make_acts_kernel()
        with self.assertRaises(ActRefusedRuntimeError):
            kernel.acts.kernel_get_act_atomic('protected.keystore.keychain.load').run('s', 'a')

    def test_no_bus_refuses(self):
        kernel = self.make_acts_kernel()
        with world.env_override('DBUS_SESSION_BUS_ADDRESS', None), world.env_override('XDG_RUNTIME_DIR', None), \
                self.assertRaises(ActRefusedRuntimeError):
            kernel.acts.kernel_get_act_atomic('protected.keystore.secret_service.load').run(ATTRIBUTES)


@unittest.skipUnless(fake_secret_service.available(), 'нет dbus-daemon или сокетов Unix')
class SecretServiceTest(ActsContractCase):
    def setUp(self):
        super().setUp()
        self.bus = fake_secret_service.Bus()
        self.addCleanup(self.bus.close)
        self.service = fake_secret_service.FakeSecretService(self.bus)
        self.addCleanup(self.service.close)
        self.kernel = self.make_acts_kernel()
        override = world.env_override('DBUS_SESSION_BUS_ADDRESS', self.bus.address)
        override.__enter__()
        self.addCleanup(override.__exit__, None, None, None)

    def act(self, name):
        return self.kernel.acts.kernel_get_act_atomic(f'protected.keystore.secret_service.{name}')

    def test_store_load_remove(self):
        self.assertIsNone(self.act('load').run(ATTRIBUTES).value)
        self.act('store').run('settings key', ATTRIBUTES, b'\x19\x92\x09\x05' * 8)
        self.assertEqual(self.act('load').run(ATTRIBUTES).value, b'\x19\x92\x09\x05' * 8)
        self.act('store').run('settings key', ATTRIBUTES, b'replaced')
        self.assertEqual(self.act('load').run(ATTRIBUTES).value, b'replaced', 'та же пара атрибутов — замена')
        self.assertEqual(len(self.service.items), 1)
        self.assertIs(self.act('remove').run(ATTRIBUTES).value, True)
        self.assertIs(self.act('remove').run(ATTRIBUTES).value, False)
        self.assertIsNone(self.act('load').run(ATTRIBUTES).value)
        self.assertIn('OpenSession', self.service.calls)

    def test_locked_collection_refuses_instead_of_prompting(self):
        self.act('store').run('settings key', ATTRIBUTES, b'k')
        self.service.locked.update(self.service.items)
        with self.assertRaises(ActRefusedRuntimeError) as caught:
            self.act('load').run(ATTRIBUTES)
        self.assertIn('заперта', str(caught.exception))

    def test_service_error_is_named(self):
        self.service.close()
        with self.assertRaises(ActRefusedRuntimeError):
            self.act('load').run(ATTRIBUTES)
