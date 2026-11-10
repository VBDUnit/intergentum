# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвейер чтения: текст → документы (граф узлов) → значения. Схема — параметром; без параметра — по директиве
`%YAML` документа (1.1 → `yaml11`), иначе ядерная 1.2."""

__all__ = ('compose_documents', 'load_values', 'schema_for')

from kernel.lib.yaml import reader
from kernel.lib.yaml.composer import Composer
from kernel.lib.yaml.constructor import Constructor
from kernel.lib.yaml.parser import Parser
from kernel.lib.yaml.scanner import Scanner
from kernel.lib.yaml.schema import get_schema


def schema_for(schema, version):
    if schema is not None:
        return get_schema(schema)
    return get_schema('yaml11' if version == (1, 1) else 'core')


def compose_documents(text, *, lenient=False):
    """`(исходник, генератор DocumentNode, сканер)` — комментарии копит сканер по ходу разбора; `lenient` —
    лояльный режим сканера (поблажки к однозначным ошибкам текста модели, `scanner`)."""
    text = reader.decode(text)
    source = reader.Source(text)
    reader.check_printable(text, source)
    scanner = Scanner(text, source, lenient=lenient)
    return source, Composer(Parser(scanner), source).documents(), scanner


def load_values(text, schema, *, lenient=False):
    """Генератор `(DocumentNode, значение)` по документам потока."""
    source, documents, _ = compose_documents(text, lenient=lenient)
    for document in documents:
        chosen = schema_for(schema, document.version)
        yield document, Constructor(chosen, source).construct(document.root)
