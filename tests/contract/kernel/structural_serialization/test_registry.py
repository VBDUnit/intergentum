# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.1 и §3.12: реестры обоих слоёв и чистота структурного слоя.

Базовый слой получает одну элементарную структуру — запись (помеченный кортеж); о структурах системы он не знает,
а его таблица укладок — данные модулей, не API. Структурный слой — реестр видов: занятая метка — отказ,
незнакомая метка на чтении — ошибка с меткой; в именах и ошибках слоя слова «блок» нет."""
import ast
import os

from kernel.serialization import (IncompatibleValueError, Record, format as fmt, kernel_deserialize_non_atomic,
                                  kernel_serialize_non_atomic)
from kernel.serialization.structural import (LABEL_META, LABEL_MESSAGE, LABEL_TEXT_CHUNK, StructureKind,
                                             StructureRegistryError, UnknownStructureError,
                                             DetachedUnpackContext, kernel_find_structure_kind_non_atomic,
                                             kernel_register_structure_kind_non_atomic)
from tests.base import ROOT
from tests.contract.kernel.structural_serialization._support import StructuralContractCase

STRUCTURAL_DIR = os.path.join(ROOT, 'kernel', 'serialization', 'structural')
BASE_DIR = os.path.join(ROOT, 'kernel', 'serialization')
#: Метка вида для тестов — вне зон канона (0x0030–0x0044, 0x0100+, 0x0200+).
TEST_LABEL = 0x7F00


def _sources(directory):
    for name in sorted(os.listdir(directory)):
        if name.endswith('.py'):
            path = os.path.join(directory, name)
            with open(path, encoding='utf-8') as f:
                yield name, f.read()


class RecordInBaseLayerTest(StructuralContractCase):
    def test_record_is_an_elementary_structure_with_label_and_fields(self):
        record = Record(TEST_LABEL, (1, 'a', (2, 3)))
        block = kernel_serialize_non_atomic((record,))
        back, _ = kernel_deserialize_non_atomic(block)
        self.assertEqual(back, (record,))
        self.assertIs(type(back[0]), Record)
        self.assertEqual(back[0].label, TEST_LABEL)
        self.assertEqual(back[0].fields, (1, 'a', (2, 3)))

    def test_record_is_distinguishable_from_a_tuple_with_the_same_content(self):
        plain = (TEST_LABEL, 1, 'a')
        record = Record(TEST_LABEL, (1, 'a'))
        self.assertNotEqual(kernel_serialize_non_atomic((plain,)), kernel_serialize_non_atomic((record,)))
        back, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((plain, record)))
        self.assertIs(type(back[0]), tuple)
        self.assertIs(type(back[1]), Record)

    def test_record_type_id_is_fixed_and_counts_depth_like_a_collection(self):
        self.assertEqual(fmt.T_RECORD, 0x0022)
        nested = Record(TEST_LABEL, ())
        for _ in range(40):
            nested = Record(TEST_LABEL, (nested,))
        from kernel.serialization import DepthLimitError
        with self.assertRaises(DepthLimitError):
            kernel_serialize_non_atomic((nested,))

    def test_record_rejects_foreign_label_and_fields(self):
        with self.assertRaises((TypeError, ValueError)):
            Record('meta', ())
        with self.assertRaises((TypeError, ValueError)):
            Record(-1, ())
        with self.assertRaises((TypeError, ValueError)):
            Record(TEST_LABEL, [1])
        with self.assertRaises(IncompatibleValueError):
            kernel_serialize_non_atomic((Record(TEST_LABEL, (object(),)),))

    def test_base_layer_tables_are_data_not_a_registration_api(self):
        """Набор базового слоя замкнут (арх 078 §5): публичной функции регистрации типов нет ни в модулях, ни в пакете."""
        for name, source in _sources(BASE_DIR):
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith('_'):
                    self.assertNotIn('register', node.name, f'{name}: {node.name} — регистрация типов базового слоя снаружи запрещена')
        import kernel.serialization as package
        self.assertFalse([n for n in package.__all__ if 'register' in n], 'пакет базового слоя не экспортирует регистрацию')


class StructureRegistryTest(StructuralContractCase):
    def test_canon_kinds_are_registered_on_import(self):
        for label in (LABEL_META, LABEL_TEXT_CHUNK, LABEL_MESSAGE):
            kind = kernel_find_structure_kind_non_atomic(label)
            self.assertIsNotNone(kind, f'вид 0x{label:04x} зарегистрирован пакетом')
            self.assertEqual(kind.label, label)
        self.assertIsNone(kernel_find_structure_kind_non_atomic(TEST_LABEL + 1), 'незнакомая метка — None (стиль «не нашёл»)')

    def test_taken_label_is_refused_and_a_new_kind_is_usable(self):
        def pack(value, context):
            return Record(TEST_LABEL, (1, value))

        def unpack(record, context):
            return record.fields[1]

        kind = StructureKind(TEST_LABEL, 1, pack, unpack)
        registration = kernel_register_structure_kind_non_atomic(kind)
        self.addCleanup(registration.close)
        with self.assertRaises(StructureRegistryError):
            kernel_register_structure_kind_non_atomic(StructureKind(TEST_LABEL, 1, pack, unpack))
        with self.assertRaises(StructureRegistryError):
            kernel_register_structure_kind_non_atomic(StructureKind(LABEL_META, 2, pack, unpack))
        self.assertIs(kernel_find_structure_kind_non_atomic(TEST_LABEL), kind)
        context = DetachedUnpackContext()
        self.assertEqual(context.unpack_non_atomic(Record(TEST_LABEL, (1, 'payload'))), 'payload')

    def test_registration_is_a_handle_that_closes(self):
        """ТЗ 1.15ж, пакет 6.19 (вердикт 9.4): регистрация вида возвращает ручку с закрытием и формой `with` —
        снятие вида не «для тестов», а штатная пара регистрации (её же возьмёт выгрузка модуля)."""
        from kernel.serialization.structural import registry

        def pack(value, context):
            return Record(TEST_LABEL, (1, value))

        def unpack(record, context):
            return record.fields[1]

        class Entity:
            pass
        with kernel_register_structure_kind_non_atomic(StructureKind(TEST_LABEL, 1, pack, unpack,
                                                                     entity_types=(Entity,))) as registration:
            self.assertIsNotNone(kernel_find_structure_kind_non_atomic(TEST_LABEL))
            self.assertTrue(registration.is_open)
        self.assertFalse(registration.is_open)
        self.assertIsNone(kernel_find_structure_kind_non_atomic(TEST_LABEL), 'выход из with снял вид')
        self.assertIsNone(registry.kind_for_entity(Entity()), 'и класс сущности отпущен')
        registration.close()                                             # повтор — без эффекта
        again = kernel_register_structure_kind_non_atomic(StructureKind(TEST_LABEL, 1, pack, unpack))
        again.close()
        self.assertFalse(hasattr(registry, 'forget_for_tests'), '«для тестов» в боевом коде нет')

    def test_unknown_label_on_read_is_an_error_naming_the_label(self):
        context = DetachedUnpackContext()
        with self.assertRaises(UnknownStructureError) as caught:
            context.unpack_non_atomic(Record(TEST_LABEL + 2, (1,)))
        self.assertEqual(caught.exception.label, TEST_LABEL + 2)
        self.assertIn(f'0x{TEST_LABEL + 2:04x}', str(caught.exception))

    def test_kind_validates_its_parts(self):
        with self.assertRaises((TypeError, ValueError)):
            StructureKind('x', 1, lambda v, c: v, lambda r, c: r)
        with self.assertRaises((TypeError, ValueError)):
            StructureKind(TEST_LABEL, 0, lambda v, c: v, lambda r, c: r)
        with self.assertRaises((TypeError, ValueError)):
            StructureKind(TEST_LABEL, 1, None, lambda r, c: r)


class StructuralLayerPurityTest(StructuralContractCase):
    FORBIDDEN_IMPORTS = ('pickle', 'json', 'base64', 'marshal', 'shelve')

    def test_no_modules_import_no_foreign_serializers(self):
        for name, source in _sources(STRUCTURAL_DIR):
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or '']
                else:
                    continue
                for imported in names:
                    root = imported.split('.')[0]
                    self.assertNotEqual(root, 'modules', f'{name}: ядро не зависит от модулей')
                    self.assertNotIn(root, self.FORBIDDEN_IMPORTS, f'{name}: чужая сериализация {imported}')

    def test_the_word_block_does_not_leak_into_names_or_errors(self):
        """Снаружи менеджера блоков есть только чанк: ни публичных имён, ни текстов ошибок со словом «блок»."""
        for name, source in _sources(STRUCTURAL_DIR):
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                    self.assertNotIn('block', node.name.lower(), f'{name}: публичное имя {node.name}')
                if isinstance(node, ast.Call):
                    for arg in node.args:
                        for inner in ast.walk(arg):
                            if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                                text = inner.value.casefold()
                                self.assertNotIn('блок', text, f'{name}: текст «{inner.value}»')
                                self.assertNotIn('block', text, f'{name}: текст «{inner.value}»')
