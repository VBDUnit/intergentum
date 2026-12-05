# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Представления списка кнопок вопроса. Обычная строка, включая запятые, — одна подпись."""
import ast
import json
import tomllib
from xml.etree import ElementTree

from modules.gui import state

FIELDS = ('variants', 'options', 'choices')


class InvalidVariants(ValueError):
    """Формат непригоден для показа кнопками."""


def _xml(text):
    if '<!' in text:
        raise InvalidVariants
    root = ElementTree.fromstring(text)
    if root.tag not in FIELDS or root.attrib or (root.text or '').strip():
        raise InvalidVariants
    labels = []
    for child in root:
        if (child.tag not in ('variant', 'option', 'choice', 'item') or child.attrib or len(child)
                or (child.tail or '').strip()):
            raise InvalidVariants
        labels.append(child.text or '')
    return labels


def _decode(text):
    if text.startswith(('<variants', '<choices', '<options', '<?xml', '<!DOCTYPE')):
        return _xml(text)
    key, _, value = text.partition('=')
    if key.strip() in FIELDS and value.lstrip().startswith('['):
        return tomllib.loads(text)
    if text.startswith('(') and text[1:].lstrip().startswith(('"', "'")):
        return ast.literal_eval(text)
    yaml_key, colon, content = text.partition(':')
    yaml_list = yaml_key.strip() in FIELDS and colon and content.lstrip().startswith(('[', '- '))
    if text.startswith(('[', '{')):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass  # Массив или объект в поточном стиле YAML.
    elif not (text.startswith('- ') or yaml_list):
        return [line for line in text.splitlines() if line.strip()]
    return state.CTX.kernel_load_yaml_non_atomic(text)


def parse(text):
    if text is None:
        return []
    if not isinstance(text, str) or len(text) > state.SETTINGS.ask_user.max_variants_chars:
        raise InvalidVariants
    try:
        labels = _decode(text.strip())
    except (ValueError, SyntaxError, RecursionError, ElementTree.ParseError):
        raise InvalidVariants from None
    if isinstance(labels, dict) and len(labels) == 1 and next(iter(labels)) in FIELDS:
        labels = next(iter(labels.values()))
    if not isinstance(labels, (list, tuple)) or not labels:
        raise InvalidVariants
    result = []
    for label in labels:
        if not isinstance(label, str) or not label.strip() or any(0xd800 <= ord(char) <= 0xdfff for char in label):
            raise InvalidVariants
        result.append(label.strip())
    return result
