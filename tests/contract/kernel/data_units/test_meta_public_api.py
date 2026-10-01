# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Meta` стоит на `ConcurrentDict` только публичными методами (вердикт архитектора по F-02 ревизии 1.1–1.10;
арх 006 §5): словарь — потокобезопасная работа с ключами и значениями, мета — области видимости, владение,
скоупы; хранилище наружу не отдаётся. Хранилище подменяется прокси, который бросает на любом приватном имени."""
from kernel.activities import REPLACE_ALL
from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL, Meta, MetaAccessError
from sync.collections_concurrent import ConcurrentDict
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message


class _PublicOnly:
    """Прокси хранилища: публичные методы делегируются, приватные имена — ошибка теста."""

    def __init__(self, inner):
        object.__setattr__(self, '_inner', inner)

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AssertionError(f'мета обратилась к приватному имени хранилища: {name}')
        return getattr(object.__getattribute__(self, '_inner'), name)


def _guard(meta):
    meta._store = _PublicOnly(meta._store)
    return meta


class MetaPublicApiTest(UnitsContractCase):
    def test_every_operation_goes_through_public_methods(self):
        kernel = self.make_units_kernel()
        meta = _guard(Meta())
        with as_module('a'):
            meta.set(AREA_GLOBAL, 'g', 1)
            meta.set_many(AREA_LOCAL, (('l1', 1), ('l2', 2)))
            meta.set(AREA_SEMILOCAL, 'state', 'busy')
            self.assertEqual(meta.add(AREA_GLOBAL, 'g', 2), 1)
            self.assertEqual(meta.increment(AREA_GLOBAL, 'n'), None)
            self.assertEqual(meta.decrement(AREA_GLOBAL, 'n'), 1)
            self.assertEqual(meta.exchange(AREA_GLOBAL, 'g', 10), 3)
            self.assertEqual(meta.compare_exchange(AREA_GLOBAL, 'g', 10, 11), 10)
            self.assertEqual(meta.compare_exchange(AREA_GLOBAL, 'g', 'stale', 12), 11)
            self.assertEqual(meta.get(AREA_GLOBAL, 'g'), 11)
            self.assertEqual(meta.delete(AREA_LOCAL, 'l1'), 1)
            self.assertEqual(meta.try_delete(AREA_LOCAL, 'l1'), (False, None))
            self.assertEqual(meta.try_delete(AREA_LOCAL, 'l2'), (True, 2))
            with meta.scope(AREA_GLOBAL, 'busy'):
                self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'busy'))
                with meta.scope(AREA_GLOBAL, 'busy'):
                    self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'busy'))
                self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'busy'))
            self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'busy'))
            names = sorted(key.name for key in meta.keys())
            self.assertEqual(names, ['g', 'n', 'state'])
            self.assertEqual(meta.find_visible('state'), (True, 'busy'))
            self.assertEqual(sorted(key.name for key, _ in meta.all_pairs_raw()), ['g', 'n', 'state'])
            self.assertEqual(meta.size(), 3)
        with as_module('b'):
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'state'), 'busy')
            with self.assertRaises(MetaAccessError):
                meta.set(AREA_SEMILOCAL, 'state', 'free')
            self.assertEqual(meta.find_visible('state'), (True, 'busy'))
        self.assertTrue(kernel.is_alive())

    def test_replace_own_through_message_content_replacement(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        with as_module('a'):
            message = text_message('old')
            message.meta.set(AREA_GLOBAL, 'kind', 'note')
            message.meta.set(AREA_SEMILOCAL, 'owner_state', 1)
            message_id = acts.kernel_add_message_atomic(root, message)
            stored = acts.kernel_get_message_atomic(root, message_id)
            _guard(stored.meta)
            source = text_message('new')
            source.meta.set(AREA_GLOBAL, 'kind', 'memo')
            acts.kernel_replace_message_content_atomic(root, message_id, source, REPLACE_ALL)
            self.assertEqual(stored.meta.get(AREA_GLOBAL, 'kind'), 'memo')
            self.assertFalse(stored.meta.has(AREA_SEMILOCAL, 'owner_state'))
            stored.meta.set(AREA_SEMILOCAL, 'owner_state', 2)         # имя освободилось вместе с ключом
            self.assertEqual(stored.meta.get(AREA_SEMILOCAL, 'owner_state'), 2)

    def test_semilocal_name_race_has_one_holder(self):
        """Два владельца одновременно заводят полулокальный ключ с одним именем: имя достаётся одному, второй
        получает отказ владения, а не пишет под своим префиксом рядом."""
        self.make_units_kernel()
        meta = _guard(Meta())
        with as_module('a'):
            meta.set(AREA_SEMILOCAL, 'flag', 1)
        with as_module('b'):
            with self.assertRaises(MetaAccessError):
                meta.set(AREA_SEMILOCAL, 'flag', 2)
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'flag'), 1)
        self.assertEqual([key.full for key, _ in meta.all_pairs_raw()], ['*a/flag'])
        self.assertEqual(len(meta._store.snapshot()), 1, 'одно имя — одна запись: служебных ключей-арбитров нет')

    def test_store_is_a_concurrent_dict_and_not_exposed(self):
        meta = Meta()
        self.assertIsInstance(meta._store, ConcurrentDict)
        for name in ('store', 'storage', 'items', 'data'):
            self.assertFalse(hasattr(meta, name), 'хранилище наружу не отдаётся')
        self.assertFalse(hasattr(meta, '_semi_index'), 'индекса полулокальных имён нет: владелец лежит в записи')
