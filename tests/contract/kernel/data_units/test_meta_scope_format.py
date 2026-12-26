# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ `kernel_meta_scope_format` (решения архитектора 28.10, вариант 2): мета не выпускает формат скоупов наружу.

Скоуп ключа — операция меты (арх 011 §4): под ключом лежит гибрид «значение + записи скоупов». Это формат хранения
меты, модулю он не виден: чтения отдают только значение (ключ только со скоупами — «нет»); запись значения целиком
по ключу с живыми записями — отказ, число меняется через `add`; копии меты на новую сущность записей скоупов не
несут. Запись скоупа мета узнаёт по метке, которую модуль не подделает, — список словарей модуля остаётся значением.
Сырые двери ядра (снимки) везут хранилище как есть."""
from kernel.activities.model import MERGE_OVERWRITE, REPLACE_ALL
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import (AREA_GLOBAL, DOOR_DETACHED, SCOPE_MARK, Meta, MetaScopeHeldError, MetaValueError,
                                  split_value)
from tests._support.frames import as_module
from tests._support.messages import text as text_message
from tests.contract.kernel.data_units._support import stored_pairs
from tests.contract.kernel.data_units._support import UnitsContractCase

KEY = 'compress.disable'


def _records(meta, name=KEY):
    for key, value in stored_pairs(meta):
        if key.name == name:
            return split_value(value)[2]
    return ()


class ReadsSeeTheValueOnlyTest(UnitsContractCase):
    def test_hybrid_key_reads_as_its_number_and_scope_only_key_is_absent(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('guard'):
            with meta.scope(AREA_GLOBAL, KEY):
                self.assertEqual(meta.try_get(AREA_GLOBAL, KEY), (False, None), 'только скоуп — значения нет')
                self.assertFalse(meta.has(AREA_GLOBAL, KEY))
                self.assertEqual(meta.keys(), ())
                self.assertEqual(meta.pairs(), ())
                self.assertEqual(meta.find_visible(KEY), (False, None))
                self.assertTrue(meta.is_in_scope(AREA_GLOBAL, KEY))
                with as_module('roles'):
                    meta.increment(AREA_GLOBAL, KEY)
                    meta.increment(AREA_GLOBAL, KEY)
                self.assertEqual(meta.get(AREA_GLOBAL, KEY), 2, 'гибрид читается своим числом')
                self.assertEqual(meta.values(), (2,))
                self.assertEqual(len(_records(meta)), 1, 'запись скоупа на месте — её видит только ядро')
            self.assertEqual(meta.get(AREA_GLOBAL, KEY), 2, 'выход из скоупа оставляет число')
            self.assertEqual(stored_pairs(meta)[0][1], 2, 'без записей — само значение, без списка')

    def test_add_returns_the_previous_number_and_keeps_scope_records(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('guard'), meta.scope(AREA_GLOBAL, KEY):
            self.assertIsNone(meta.add(AREA_GLOBAL, KEY, 3), 'числа не было')
            self.assertEqual(meta.decrement(AREA_GLOBAL, KEY), 3)
            self.assertEqual(meta.get(AREA_GLOBAL, KEY), 2)
            self.assertEqual(len(_records(meta)), 1)


class WholeWritesRefuseLiveScopesTest(UnitsContractCase):
    def test_every_whole_value_write_is_refused_and_nothing_changes(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('guard'), meta.scope(AREA_GLOBAL, KEY):
            with as_module('roles'):
                meta.increment(AREA_GLOBAL, KEY)
                for write in (lambda: meta.set(AREA_GLOBAL, KEY, 0),
                              lambda: meta.set_many(AREA_GLOBAL, (('other', 1), (KEY, 0))),
                              lambda: meta.exchange(AREA_GLOBAL, KEY, 0),
                              lambda: meta.compare_exchange(AREA_GLOBAL, KEY, 1, 0),
                              lambda: meta.delete(AREA_GLOBAL, KEY),
                              lambda: meta.try_delete(AREA_GLOBAL, KEY)):
                    with self.assertRaises(MetaScopeHeldError):
                        write()
            self.assertEqual(meta.get(AREA_GLOBAL, KEY), 1)
            self.assertFalse(meta.has(AREA_GLOBAL, 'other'), 'многоключевая запись — всё или ничего')
            self.assertEqual(len(_records(meta)), 1)
            self.assertTrue(meta.is_in_scope(AREA_GLOBAL, KEY))

    def test_dead_records_do_not_hold_the_key(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('guard'), meta.scope(AREA_GLOBAL, KEY):
            kernel.activities.kernel_advance_world_epoch_atomic()      # мир заменён: запись — труп
            meta.set(AREA_GLOBAL, KEY, 7)
            self.assertEqual(_records(meta), (), 'запись значения целиком снимает трупы')
            self.assertEqual(meta.get(AREA_GLOBAL, KEY), 7)
        self.assertEqual(meta.get(AREA_GLOBAL, KEY), 7, 'выход мёртвого скоупа значения не трогает')


class ScopeRecordIsMarkedTest(UnitsContractCase):
    def test_a_list_of_dictionaries_is_a_plain_value(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        value = [{'epoch': 'x', 'across_epochs': True}, {'a': 1}]
        with as_module('owner'):
            meta.set(AREA_GLOBAL, 'list', value)
            self.assertEqual(meta.get(AREA_GLOBAL, 'list'), value)
            self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'list'), 'словари модуля — не записи скоупа')
            meta.set(AREA_GLOBAL, 'list', [0, 5])
            self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'list'), 'список чисел — значение, не счётчик')

    def test_a_module_cannot_forge_a_scope_record(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('intruder'):
            for value in ([{SCOPE_MARK: True, 'epoch': 'x'}], {'nested': [{SCOPE_MARK: True}]}):
                with self.assertRaises(MetaValueError):
                    meta.set(AREA_GLOBAL, KEY, value)

    def test_kernel_raw_doors_carry_records_as_they_are(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('guard'), meta.scope(AREA_GLOBAL, KEY, legit_across_epochs=True):
            with as_module('roles'):
                meta.increment(AREA_GLOBAL, KEY)
            raw = tuple((key.area, key.name, key.owner, value) for key, value in stored_pairs(meta))
        copy = Meta(DOOR_DETACHED)
        copy.restore_pairs_raw(raw)                         # снимок: ядро ввозит хранилище как есть
        self.assertEqual(len(_records(copy)), 1)
        with as_module('reader'):
            self.assertEqual(copy.get(AREA_GLOBAL, KEY), 1)
            self.assertTrue(copy.is_in_scope(AREA_GLOBAL, KEY))


class CopiesDoNotCarryScopesTest(UnitsContractCase):
    def test_chunk_copy_with_content_and_concatenation_drop_scope_records(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        with as_module('guard'):
            mid = kernel.activities.kernel_add_message_atomic(root, text_message('первый', 'второй'))
            chunk = kernel.activities.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
            with chunk.meta.scope(AREA_GLOBAL, KEY):
                chunk.meta.increment(AREA_GLOBAL, KEY)
                copy = kernel.activities.kernel_copy_chunk_atomic(chunk, content='новый')
                kernel.activities.kernel_concatenate_text_chunks_atomic(root, mid)
                merged = kernel.activities.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
                self.assertIsNot(merged, chunk)
                for other in (copy, merged):
                    self.assertEqual(_records(other.meta), (), 'скоуп — у словаря, где его открыли')
                    self.assertEqual(other.meta.get(AREA_GLOBAL, KEY), 1, 'значение переехало')
                self.assertEqual(len(_records(chunk.meta)), 1)

    def test_replace_content_refuses_to_drop_or_overwrite_a_held_key(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        with as_module('guard'):
            mid = kernel.activities.kernel_add_message_atomic(root, text_message('слот'))
            message = kernel.activities.kernel_get_message_atomic(root, mid)
            with message.meta.scope(AREA_GLOBAL, KEY):
                with self.assertRaises(MetaScopeHeldError):
                    kernel.activities.kernel_replace_message_content_atomic(root, mid, text_message('ответ'),
                                                                            REPLACE_ALL)
                self.assertEqual(self.text_of(kernel, root, mid), 'слот', 'отказ — ничего не применено')
                self.assertTrue(message.meta.is_in_scope(AREA_GLOBAL, KEY))
                source = Message((TextChunk('ещё'),))
                source.meta.set(AREA_GLOBAL, KEY, 0)
                with self.assertRaises(MetaScopeHeldError):
                    kernel.activities.kernel_replace_message_content_atomic(root, mid, source, MERGE_OVERWRITE)
                with self.assertRaises(MetaScopeHeldError):
                    kernel.activities.kernel_replace_or_add_message_atomic(root, mid, source)    # путь пересылки
                self.assertEqual(self.text_of(kernel, root, mid), 'слот')
                kernel.activities.kernel_replace_message_content_atomic(root, mid, text_message('свежий'),
                                                                        MERGE_OVERWRITE)
                self.assertEqual(self.text_of(kernel, root, mid), 'свежий', 'чужого ключа слияние не трогает — можно')
                self.assertTrue(message.meta.is_in_scope(AREA_GLOBAL, KEY))
            self.assertFalse(message.meta.is_in_scope(AREA_GLOBAL, KEY))


    @staticmethod
    def text_of(kernel, root, mid):
        return ''.join(chunk.text for chunk in kernel.activities.kernel_get_message_atomic(root, mid).chunks_non_atomic())


class ChangeEventsSeeTheValueTest(UnitsContractCase):
    def test_modules_see_values_and_the_journal_sees_the_store(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        seen = []
        self.subscribe(kernel, 'after_kernel_change_activity_meta_atomic', lambda payload: seen.extend(payload.changes))
        activity = kernel.activities.kernel_get_activity_atomic(root)
        with as_module('guard'):
            with activity.meta.scope(AREA_GLOBAL, KEY):
                activity.meta.increment(AREA_GLOBAL, KEY)
        enter, add, leave = seen
        self.assertEqual((enter.found, enter.keep, enter.new), (False, False, None), 'вход: значения нет')
        self.assertEqual(len(split_value(enter.raw[3])[2]), 1, 'сырое — с записью')
        self.assertEqual((add.found, add.old, add.keep, add.new), (False, None, True, 1))
        self.assertEqual((leave.old, leave.new), (1, 1))
        self.assertEqual(leave.raw[3], 1, 'после выхода — само число')
