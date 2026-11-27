# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка паспорта на границе звеньев в процессе ядра и в пуле."""
from dataclasses import dataclass

from kernel.action_context import KERNEL_IDENTITY, acting_as_kernel_scope, current_identity
from kernel.entities.chunks import BinaryChunk, Chunk, TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.lib.type_hints import OCTET_STREAM, TEXT_PLAIN
from kernel.multimodal.effectors import KIND_ANALYZER, KIND_GENERATOR, NOT_UNIVERSAL, accepts_input, is_recognizer
from kernel.multimodal.errors import EffectorExecutionError, StructureError
from kernel.multimodal.schema import Field, Schema, check_structure
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk


@dataclass(frozen=True, slots=True)
class _OptionalField(Field):
    """В строгой проверке выхода нужно только знать, что поле необязательно.
    На входе причиной заменяется умолчание, которое отвергла бы проверка структуры."""
    reason: str = ''

    @property
    def required(self):
        return False

    def missing_value(self):
        raise StructureError(self.reason)


def _fields(schema, limits, *, input_side):
    if schema is None:
        return None
    rows = []
    for field in schema:
        reason = None
        if field.required:
            args = (field.name, field.kind)
        elif not input_side:
            args, reason = (field.name, field.kind), ''
        else:
            # Произвольный объект допустим в Field(kind='any'). Тело может дать свой ключ,
            # тогда умолчание вообще не используется и его нельзя пытаться отправить в пул.
            try:
                check_structure({field.name: field.default}, **limits)
            except StructureError as error:
                args, reason = (field.name, field.kind), str(error)
            else:
                args = (field.name, field.kind, field.default)
        rows.append((args, reason))
    return rows


def _schema(rows):
    if rows is None:
        return None
    return Schema([Field(*args) if reason is None else _OptionalField(*args, reason=reason)
                   for args, reason in rows])


def passport_data(link, limits, *, check_input, check_output):
    input_schema = getattr(link, 'input_schema', None) if check_input else None
    output_schema = getattr(link, 'output_schema', None) if check_output else None
    return (link.name, link.owner, link.KIND, link.input_types, link.output_types, link.universality,
            _fields(input_schema, limits, input_side=True), _fields(output_schema, limits, input_side=False))


@dataclass(frozen=True)
class Passport:
    name: str
    owner: str
    KIND: str
    input_types: tuple
    output_types: tuple
    universality: str
    input_schema: Schema | None
    output_schema: Schema | None

    @classmethod
    def unpack(cls, data):
        *attributes, input_fields, output_fields = data
        return cls(*attributes, _schema(input_fields), _schema(output_fields))


def chunk_type(chunk):
    """Тип чанка для менеджера: подсказка (без учёта регистра), без неё — умолчание по классу чанка."""
    if chunk.type_hint:
        return chunk.type_hint.casefold()
    return TEXT_PLAIN if isinstance(chunk, TextChunk) else OCTET_STREAM


def adopt_result_chunk(chunk, owner):
    """Результат эффектора с метой (текстовый, или бинарный, приехавший из воркера) → свежий чанк над тем же
    содержимым с той же метой от имени владельца эффектора. Тело в воркере пишет мету под ядром, в процессе — под
    кадром вызывающего: ни то, ни другое не писатель. Переписываются только такие ключи; чанк, у которого их нет
    (вход, возвращённый как есть, чужая мета), отдаётся как есть. Бинарный — второй чанк над тем же блоком."""
    if chunk._id is not None:
        return chunk                  # уже адресованный чанк (вход, возвращённый как есть) — не результат
    pairs = owned_pairs(chunk, owner)
    if pairs is None:
        return chunk
    if isinstance(chunk, TextChunk):
        fresh = TextChunk(chunk.text, type_hint=chunk.type_hint, extension=chunk.extension)
    elif isinstance(chunk, DetachedBinaryChunk):
        fresh = DetachedBinaryChunk(chunk._body, type_hint=chunk.type_hint, extension=chunk.extension)
    else:
        fresh = BinaryChunk(chunk._block, chunk._blocks, type_hint=chunk.type_hint, extension=chunk.extension)
    initialize_meta(fresh, pairs)
    return fresh


def owned_pairs(source, owner):
    """Записи меты результата (сырьё несёт в мете ширину, высоту, кадры — навык effectors §5) с владельцем
    `owner` у ключей, записанных телом эффектора (под ядром или под вызывающим); `None` — таких ключей нет."""
    writers = (KERNEL_IDENTITY, current_identity())
    pairs, changed = [], False
    for key, value in source.meta.all_value_pairs_raw():
        key_owner = key.owner
        if owner is not None and key.area != AREA_GLOBAL and key_owner in writers and key_owner != owner:
            key_owner, changed = owner, True
        pairs.append((key.area, key.name, key_owner, value))
    return tuple(pairs) if changed or isinstance(source, DetachedBinaryChunk) else None


def initialize_meta(chunk, pairs):
    if pairs:
        with acting_as_kernel_scope('multimodal.adopt_result'):
            chunk.meta.initialize_raw(pairs)


class ElementContracts:
    def __init__(self, limits):
        self._limits = limits

    def _detached_result(self, effector, chunk):
        # Файл входного чанка удержан арендой. Между стадиями он доступен через тот же источник.
        return adopt_result_chunk(chunk, effector.owner)

    def _check_chunk(self, effector, chunk):
        if not isinstance(chunk, Chunk):
            raise EffectorExecutionError(f'эффектор «{effector.name}»: вход — чанк или набор чанков, получено '
                                         f'{type(chunk).__name__}')
        if not accepts_input(effector, chunk_type(chunk), isinstance(chunk, TextChunk)):
            raise EffectorExecutionError(f'эффектор «{effector.name}»: тип входа «{chunk_type(chunk)}» вне '
                                         f'объявленных {effector.input_types}; эффектор сам не конвертирует — '
                                         f'маршрут строит вызывающий явно (kernel_find_route_non_atomic)')

    def check_element(self, effector, value):
        """Проверить один элемент входа по виду звена — одинаково для входа при открытии и для каждого элемента
        входного потока: генератору — структура (лояльно по схеме, в потолках), остальным — чанк или непустой набор
        чанков объявленных типов. Мощность (элемент или поток) — отдельная ось и правил элемента не меняет."""
        if effector.KIND == KIND_GENERATOR:
            if value is None and effector.input_schema is None:
                return None
            try:
                if effector.input_schema is not None:
                    value = effector.input_schema.coerce(value, where=f'вход генератора «{effector.name}»')
                return check_structure(value, **self._limits())
            except StructureError as error:
                raise EffectorExecutionError(f'эффектор «{effector.name}»: {error}') from error
        if isinstance(value, (list, tuple)):
            if not value:
                raise EffectorExecutionError(f'эффектор «{effector.name}»: пустой набор чанков на входе')
            for chunk in value:
                self._check_chunk(effector, chunk)
            return list(value)
        self._check_chunk(effector, value)
        return value

    def _chunk_out(self, effector, chunk):
        if isinstance(chunk, DetachedBinaryChunk):
            chunk = self._detached_result(effector, chunk)
        elif isinstance(chunk, (TextChunk, BinaryChunk)):
            chunk = adopt_result_chunk(chunk, effector.owner)
        if not isinstance(chunk, (TextChunk, BinaryChunk, DetachedBinaryChunk)):
            raise EffectorExecutionError(f'эффектор «{effector.name}»: результат — чанк, набор чанков или структура, '
                                         f'получено {type(chunk).__name__}')
        declared = effector.output_types or (effector.input_types if effector.universality == NOT_UNIVERSAL else ())
        if declared and chunk_type(chunk) not in declared:
            raise EffectorExecutionError(f'эффектор «{effector.name}»: тип результата «{chunk_type(chunk)}» вне '
                                         f'объявленных {declared} — паспорт не должен врать')
        return chunk

    def finish_result(self, effector, value):
        """Сверить результат шага с паспортом и превратить в чанки ядра."""
        if effector.KIND == KIND_ANALYZER:
            if (value is False or value is None) and is_recognizer(effector):
                return value                      # голый отказ анализатора распознавания (арх 043 §7а)
            try:
                check_structure(value, **self._limits())
                if effector.output_schema is not None:
                    effector.output_schema.check(value, where=f'выход анализатора «{effector.name}»')
            except StructureError as error:
                raise EffectorExecutionError(f'эффектор «{effector.name}»: {error}') from error
            return value
        if isinstance(value, (list, tuple)):
            return [self._chunk_out(effector, chunk) for chunk in value]
        return self._chunk_out(effector, value)
