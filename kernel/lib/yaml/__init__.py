# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра (ТЗ «полный YAML в ядре»): разбор и запись YAML 1.2.2 полностью, на stdlib, своё с нуля.

Конвейер по спеке (гл. 3): `reader` → `scanner` (токены) → `parser` (события) → `composer` (граф узлов) → `schema`
+ `constructor` (значения); обратно — `representer` (узлы) → `emitter` (текст). `document` — круговая правка с
сохранением комментариев и форматирования; `strict` — профиль строгого YAML ядра (тексты лент). Модулям — двери ядра
(`kernel_load_yaml_non_atomic` и др.); код ядра зовёт эти функции прямо.

Схема: `None` — по директиве `%YAML` документа (1.1 → `yaml11`), иначе `core`; имя (`core`, `json`, `failsafe`,
`yaml11`, `strict`) или экземпляр наследника `Schema` — сильнее директивы.

Три режима чтения (решение владельца 10.11): строгий (`schema='strict'` — урезанный YAML текстов системы), обычный
(YAML 1.2 по стандарту), лояльный (`lenient=True` — обычный плюс поблажки к однозначным ошибкам текста модели: двоеточие
в значении, незакрытые кавычки и текст за кавычкой — `scanner`). Строгий с лояльным не сочетается."""

__all__ = ('load', 'load_all', 'dump', 'dump_all', 'load_document', 'dump_document', 'Document', 'Tagged',
           'YamlError', 'YamlLimitError', 'Schema')

from kernel.lib.yaml import strict
from kernel.lib.yaml.constructor import Tagged
from kernel.lib.yaml.document import Document
from kernel.lib.yaml.emitter import Emitter
from kernel.lib.yaml.errors import YamlError, YamlLimitError
from kernel.lib.yaml.loader import load_values
from kernel.lib.yaml.reader import Source, decode
from kernel.lib.yaml.representer import Representer
from kernel.lib.yaml.schema import Schema, StrictSchema, get_schema


def _is_strict(schema):
    return schema == 'strict' or isinstance(schema, StrictSchema)


def _check_mode(schema, lenient):
    if lenient and _is_strict(schema):
        raise ValueError('строгий YAML лояльным не бывает: lenient=True — только с обычными схемами')


def load(text, *, schema=None, lenient=False):
    """Один документ → значение (пустой поток — `None`); второй документ — ошибка с его местом."""
    _check_mode(schema, lenient)
    if _is_strict(schema):
        documents = strict.loads(text)
        if len(documents) > 1:
            raise YamlError('в тексте больше одного документа', 0, 0, 'parse')
        return documents[0] if documents else None
    found = None
    for document, value in load_values(text, schema, lenient=lenient):
        if document.index:
            raise YamlError('в тексте больше одного документа: второй начинается здесь',
                            *_locate(text, document.start), 'parse')
        found = value
    return found


def _locate(text, position):
    return Source(decode(text)).locate(position)


def load_all(text, *, schema=None, lenient=False):
    """Все документы потока кортежем (в строгом профиле пустые документы — только комментарии — опускаются)."""
    _check_mode(schema, lenient)
    if _is_strict(schema):
        return tuple(strict.loads(text))
    return tuple(value for _, value in load_values(text, schema, lenient=lenient))


def dump(value, *, schema=None, indent=2, width=100, sort_keys=False, explicit_start=False):
    """Значение → текст одного документа с завершающим переводом строки. Одна структура — всегда одни байты."""
    if _is_strict(schema):
        return strict.dumps(value)
    chosen = get_schema('core' if schema is None else schema)
    node = Representer(chosen, sort_keys=sort_keys).represent(value)
    return Emitter(chosen, indent=indent, width=width).document(node, explicit_start=explicit_start)


def dump_all(values, *, schema=None, indent=2, width=100, sort_keys=False, explicit_start=False):
    """Документы через `---` (первый — с `---`, только если `explicit_start`)."""
    if _is_strict(schema):
        return strict.dumps(list(values), documents=True)
    out = []
    for index, value in enumerate(values):
        out.append(dump(value, schema=schema, indent=indent, width=width, sort_keys=sort_keys,
                        explicit_start=explicit_start or index > 0))
    return ''.join(out)


def load_document(text, *, schema=None):
    """Документ для круговой правки (`Document`): значение, правка по пути, запись с прежними комментариями."""
    return Document(text, schema=schema)


def dump_document(document):
    """Текст документа после правок: нетронутое — байт в байт как было."""
    if not isinstance(document, Document):
        raise TypeError(f'dump_document ждёт Document, а не {type(document).__name__}')
    return document.text
