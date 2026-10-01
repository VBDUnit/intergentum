# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные нормализаторы `str.norm.*` (каталог 042_builtin §4): «преобразуй и проверь вложенным» поверх
универсальной нормализации текста ядра (`kernel/lib/text_normalize.py`, концепт 040 §6)."""
from kernel.lib import text_normalize as tn
from kernel.rules import kit
from kernel.rules.builtin._base import P, composite, is_str


def _norm(name, schema, ru, en, what, operation):
    @composite(name, tuple(schema) + (P('inner', 'assertion'),), ru, en)
    def body(argument, ctx, inner, **params):
        if not is_str(argument):
            return kit.fail(ctx, 'ожидалась строка', 'a string was expected')
        text = kit.limited(operation(argument, **params), 'нормализованная строка')
        return (yield from kit.transform(text, inner, ctx, what))
    return body


str_norm_cased = _norm('str.norm.cased', (P('mode', 'choice', 'lower', ('lower', 'upper', 'casefold')),),
                       lambda p: f'в {"нижнем" if p["mode"] == "lower" else "верхнем"} регистре верно: {p["inner"]}',
                       lambda p: f'in {p["mode"]}case: {p["inner"]}', ('строки в едином регистре', 'the case-folded string'),
                       lambda text, mode: tn.cased(text, mode))
str_norm_mapped = _norm('str.norm.mapped', (P('pairs', 'str_pairs', tn.DEFAULT_YO_PAIRS),),
                        'после замен {pairs} верно: {inner}', 'after replacements {pairs}: {inner}',
                        ('строки после замен', 'the string after replacements'),
                        lambda text, pairs: tn.replaced_in_order(text, pairs))
str_norm_trimmed = _norm('str.norm.trimmed', (P('mode', 'choice', 'both', ('leading', 'trailing', 'both')),
                                              P('chars', 'str', tn.DEFAULT_TRIM_CHARS)),
                         lambda p: f'без крайних символов {p["chars"]!r} ({p["mode"]}) верно: {p["inner"]}',
                         lambda p: f'with {p["mode"]} characters {p["chars"]!r} trimmed: {p["inner"]}',
                         ('обрезанной строки', 'the trimmed string'),
                         lambda text, mode, chars: tn.trimmed(text, mode, chars))
str_norm_deduped = _norm('str.norm.deduped', (P('chars', 'str', tn.DEFAULT_DEDUPE_CHARS),),
                         lambda p: f'без повторов подряд символов {p["chars"]!r} верно: {p["inner"]}',
                         lambda p: f'with repeated {p["chars"]!r} collapsed: {p["inner"]}',
                         ('строки без повторов', 'the deduplicated string'),
                         lambda text, chars: tn.deduped(text, chars))
str_norm_layout_switched = _norm('str.norm.layout_switched', (P('target', 'choice', 'opposite', ('en', 'ru', 'opposite')),),
                                 'в раскладке {target} верно: {inner}', 'with keyboard layout switched to {target}: {inner}',
                                 ('строки в другой раскладке', 'the layout-switched string'),
                                 lambda text, target: tn.layout_switched(text, target))
str_norm_brackets_unified = _norm('str.norm.brackets_unified', (P('target', 'choice', 'round', ('round', 'square', 'curly')),),
                                  'со скобками одного вида ({target}) верно: {inner}',
                                  'with all brackets unified to {target}: {inner}',
                                  ('строки с едиными скобками', 'the string with unified brackets'),
                                  lambda text, target: tn.brackets_unified(text, target))
str_norm_homoglyphs_unified = _norm('str.norm.homoglyphs_unified',
                                    (P('target', 'choice', 'cyrillic', ('cyrillic', 'latin')),
                                     P('unify_punctuation', 'bool', True)),
                                    'с похожими буквами, приведёнными к алфавиту {target}, верно: {inner}',
                                    'with look-alike letters unified to {target}: {inner}',
                                    ('строки с едиными буквами', 'the string with unified look-alikes'),
                                    lambda text, target, unify_punctuation: tn.homoglyphs_unified(text, target,
                                                                                                unify_punctuation))
str_norm_remapped_by_pairs = _norm('str.norm.remapped_by_pairs', (P('pairs', 'str_pairs'),),
                                   'после одновременной замены символов {pairs} верно: {inner}',
                                   'after simultaneous replacement {pairs}: {inner}',
                                   ('строки после замены символов', 'the remapped string'),
                                   lambda text, pairs: tn.translated_at_once(text, pairs))

SPECS = (str_norm_cased, str_norm_mapped, str_norm_trimmed, str_norm_deduped, str_norm_layout_switched,
         str_norm_brackets_unified, str_norm_homoglyphs_unified, str_norm_remapped_by_pairs)
