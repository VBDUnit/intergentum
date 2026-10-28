# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секретные поля файла настроек (ТЗ `TZ_kernel_protected_settings` §2.8; разметка — канон
`appendix_gui_settings_markup.md` §7): где в тексте стоят их значения и как их подменить на месте.

Секрет — значение ключа с разметкой `type = "secret"`, поле сущности с `template.<поле> = { type = "secret" }` (набор
сущностей — `type = "entities"`) и поле варианта с `variants.<вариант>.<поле> = { type = "secret" }`. Узоры путей —
как у либы модуля gui (`modules/gui/lib/markup/secrets.py`, копия логики `secret_patterns`); что делать со значением
— решает ядро (менеджер модулей), не либа."""
import dataclasses
import tomllib

from .blocks import ORPHAN, SECTION, blocks
from .scan import STRING, scan

__all__ = ('MASK', 'MASK_LITERAL', 'EMPTY_LITERAL', 'ANY', 'SecretLeaf', 'secret_patterns', 'matches_secret',
           'secret_leaves', 'replace_values')

#: Маска заданного секрета — та же, что у окна настроек gui.
MASK = '•••'
MASK_LITERAL = f'"{MASK}"'
EMPTY_LITERAL = '""'
ANY = object()


@dataclasses.dataclass(frozen=True)
class SecretLeaf:
    """Значение секрета в тексте: путь ключа (элемент массива — индексом), смещения `[start, end)`, значение строкой."""
    path: tuple
    start: int
    end: int
    value: str


def _is_secret(spec):
    return isinstance(spec, dict) and spec.get('type') == 'secret'


def secret_patterns(block_list):
    """Блоки → узоры путей секретов (элемент `ANY` — любой ключ или индекс)."""
    out = set()
    for block in block_list:
        if block.error or block.kind == ORPHAN:
            continue
        data = block.data
        if data.get('type') == 'secret' and block.kind != SECTION:
            out.add(block.path)
        template = data.get('template')
        if data.get('type') == 'entities' and isinstance(template, dict):
            base = block.path
            if block.kind == SECTION and base and isinstance(base[-1], int):
                base = base[:-1]                         # разметка над первым элементом массива таблиц
            for field, spec in template.items():
                if _is_secret(spec):
                    out.add(base + (ANY, field))
        variants = data.get('variants')
        fields = data.get('fields')
        if data.get('type') == 'variant' and isinstance(variants, dict) and isinstance(fields, str) and fields:
            base = tuple(fields.split('.'))
            for spec in variants.values():
                if isinstance(spec, dict):
                    for field, field_spec in spec.items():
                        if _is_secret(field_spec):
                            out.add(base + (field,))
    return out


def matches_secret(path, patterns):
    """Путь ключа подходит хоть одному узору секретов (`secret_patterns`)."""
    return _matches(path, patterns)


def _matches(path, patterns):
    return any(len(pattern) == len(path) and all(part is ANY or part == item for part, item in zip(pattern, path))
               for pattern in patterns)


def secret_leaves(text):
    """Строковые значения секретов в тексте, по порядку в тексте. Секрет не строкой (число, массив) — не секрет для
    ядра: окно gui такой ключ и не покажет секретом. Текст — не TOML — `MarkupSyntaxError` сканера."""
    result = scan(text)
    patterns = secret_patterns(blocks(result))
    if not patterns:
        return ()
    out = []
    for leaf in result.leaves.values():
        if leaf.kind == STRING and _matches(leaf.path, patterns):
            out.append(SecretLeaf(leaf.path, leaf.start, leaf.end, tomllib.loads(f'v = {leaf.raw}')['v']))
    return tuple(sorted(out, key=lambda item: item.start))


def replace_values(text, replacements):
    """Замены `{SecretLeaf: литерал TOML}` на месте — с конца, чтобы смещения не поехали; остальной текст — байт в
    байт."""
    for leaf, literal in sorted(replacements.items(), key=lambda pair: pair[0].start, reverse=True):
        text = text[:leaf.start] + literal + text[leaf.end:]
    return text
