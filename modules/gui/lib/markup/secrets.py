# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маска секретов на границе с браузером (канон: `appendix_gui_settings_markup.md` §7).

Секрет — значение ключа с разметкой `type = "secret"`, поле сущности с `template.<поле> = { type = "secret" }` (набор
сущностей — `type = "entities"`: секции-подтаблицы или элементы массива таблиц) и поле варианта с
`variants.<вариант>.<поле> = { type = "secret" }` (поля варианта — по `fields`).

- `mask(text)` — непустые строковые значения секретов заменяются маской `"•••"`; остальной текст — байт в байт.
- `unmask(new_text, old_text)` — маска в новом тексте значит «не менять»: на её место встаёт прежнее настоящее
  значение из старого текста (как было написано, с кавычками). Секреты берутся из разметки обоих текстов: человек мог
  разметку и поправить. Маска у секрета, которого в старом тексте не было, — `MaskWithoutValueError`: подставить нечего,
  а записать маску вместо секрета — тихая порча.

Пустой секрет (`""`) не маскируется: окно показывает «не задан»."""
from .blocks import ORPHAN, SECTION, blocks
from .scan import STRING, scan

__all__ = ('MASK', 'MaskWithoutValueError', 'secret_patterns', 'mask', 'unmask')

MASK = '•••'
MASK_LITERALS = (f'"{MASK}"', f"'{MASK}'")
EMPTY_LITERALS = ('""', "''", '""""""', "''''''")
ANY = object()


class MaskWithoutValueError(ValueError):
    """Маска стоит там, где прежнего значения нет."""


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


def _matches(path, patterns):
    for pattern in patterns:
        if len(pattern) == len(path) and all(part is ANY or part == item for part, item in zip(pattern, path)):
            return True
    return False


def _replace(text, replacements):
    """Замены `(start, end, текст)` — с конца, чтобы смещения не поехали."""
    for start, end, value in sorted(replacements, reverse=True):
        text = text[:start] + value + text[end:]
    return text


def mask(text):
    """Текст файла → тот же текст с маской на месте непустых секретов."""
    result = scan(text)
    patterns = secret_patterns(blocks(result))
    replacements = [(leaf.start, leaf.end, MASK_LITERALS[0]) for leaf in result.leaves.values()
                    if leaf.kind == STRING and leaf.raw not in EMPTY_LITERALS and _matches(leaf.path, patterns)]
    return _replace(text, replacements)


def unmask(new_text, old_text):
    """Новый текст из браузера → текст для записи: маска у секретов → прежнее настоящее значение."""
    new, old = scan(new_text), scan(old_text)
    patterns = secret_patterns(blocks(new)) | secret_patterns(blocks(old))
    replacements = []
    for leaf in new.leaves.values():
        if leaf.kind != STRING or leaf.raw not in MASK_LITERALS or not _matches(leaf.path, patterns):
            continue
        previous = old.leaves.get(leaf.path)
        if previous is None or previous.kind != STRING:
            name = '.'.join(str(part) for part in leaf.path)
            raise MaskWithoutValueError(f'у «{name}» стоит маска, а прежнего значения нет — введите значение явно')
        replacements.append((leaf.start, leaf.end, previous.raw))
    return _replace(new_text, replacements)
