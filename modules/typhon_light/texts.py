# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и язык системы).

Два рода текстов:
- **вариативные** (напоминание о природе языка, остановка, внутренний сбой, подсказка про синтаксис шаблона) — из
  банков `[texts].bank_ru` / `bank_en`; варианты готовит генератор ядра в `init` (`VARIANTS_ONLY`, арх II.7.5), под
  замком и в телах берётся готовая строка по кругу атомарным счётчиком — генератор повторно не зовётся;
- **с данными** (оформление ответов регулярок, отказы по аргументам) — словарь ниже, подстановка `str.format`.

Язык — глобальная переменная `kernel_language`; нет языка в банке — английский, затем любой имеющийся."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.render import VARIANTS_ONLY
from modules.typhon_light import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
#: Ключи вариативного банка, без которых модуль не работает: пустой банк — ошибка загрузки, а не немой ответ агенту.
VARIANT_KEYS = ('reminder', 'stopped', 'internal', 'regex_syntax_hint')

FIXED = {
    # --- calculate ---
    # Заголовок, вывод `print` и пометка обрезки — три чанка подряд (вывод — с меткой `script_output`); сборка
    # склеивает чанки переводом строки, поэтому у пометки его нет в начале.
    'output_header': {'ru': 'Вывод скрипта:', 'en': 'Script output:'},
    'output_cut': {'ru': '… (вывод обрезан: показаны первые {limit} символов)',
                   'en': '… (output cut: first {limit} characters shown)'},
    'no_value': {'ru': 'Скрипт выполнен, значения нет.', 'en': 'The script finished without a value.'},
    'inputs_bad_yaml': {'ru': 'Аргумент inputs — не YAML: {error}. Передай словарь, например «x: 21».',
                        'en': 'The inputs argument is not YAML: {error}. Pass a mapping, e.g. "x: 21".'},
    'inputs_not_mapping': {'ru': 'Аргумент inputs — YAML-словарь «имя: значение», а пришло: {kind}.',
                           'en': 'The inputs argument must be a YAML mapping "name: value", got: {kind}.'},
    'inputs_bad_name': {'ru': 'Ключ inputs {name!r} — не имя переменной: нужны буквы, цифры и «_», не с цифры.',
                        'en': 'The inputs key {name!r} is not a variable name: use letters, digits and "_", not '
                              'starting with a digit.'},
    'inputs_bad_value': {'ru': 'Значение inputs {name!r} нельзя передать коду: годятся строки, числа, true/false, null, '
                               'списки и словари, без тегов YAML.',
                         'en': 'The inputs value {name!r} cannot be passed to the code: use strings, numbers, '
                               'true/false, null, lists and mappings, without YAML tags.'},
    # --- регулярки ---
    'matches_whole': {'ru': 'текст полностью соответствует шаблону', 'en': 'the text matches the pattern entirely'},
    'not_matches_whole': {'ru': 'текст не соответствует шаблону целиком', 'en': 'the text does not match the pattern as a whole'},
    'no_match': {'ru': 'совпадений нет', 'en': 'no match'},
    'found': {'ru': 'найдено «{match}» в позиции {start}–{end}', 'en': 'found «{match}» at {start}–{end}'},
    'group': {'ru': 'группа {name}: {value}', 'en': 'group {name}: {value}'},
    'no_groups': {'ru': 'в шаблоне нет групп; совпадение: «{match}»', 'en': 'the pattern has no groups; match: «{match}»'},
    'count': {'ru': 'совпадений: {count}', 'en': 'matches: {count}'},
    'item': {'ru': '{index}. «{match}» {start}–{end}', 'en': '{index}. «{match}» {start}–{end}'},
    'part': {'ru': '{index}. «{text}»', 'en': '{index}. «{text}»'},
    'parts': {'ru': 'частей: {count}', 'en': 'parts: {count}'},
    'replaced': {'ru': 'замен: {count}\n{text}', 'en': 'replacements: {count}\n{text}'},
    'lines_kept': {'ru': 'строк осталось: {count}\n{text}', 'en': 'lines kept: {count}\n{text}'},
    'pattern_summary': {'ru': 'шаблон {index} «{pattern}»: {result}', 'en': 'pattern {index} «{pattern}»: {result}'},
    'syntax_ok': {'ru': 'шаблон корректен', 'en': 'the pattern is valid'},
    'syntax_bad': {'ru': 'шаблон некорректен: {message}', 'en': 'the pattern is invalid: {message}'},
    # --- отказы по аргументам ---
    'bad_integer': {'ru': 'аргумент {name} — целое число не меньше нуля, получено «{value}»',
                    'en': 'argument {name} is an integer not below zero, got «{value}»'},
    'bad_flag_value': {'ru': 'аргумент {name} — true или false, получено «{value}»',
                       'en': 'argument {name} is true or false, got «{value}»'},
    'bad_flags': {'ru': 'неизвестный флаг «{flag}»; допустимы: {known}', 'en': 'unknown flag «{flag}»; known: {known}'},
    'too_many_patterns': {'ru': 'шаблонов {count}, допустимо не больше {limit}', 'en': '{count} patterns given, at most {limit} allowed'},
    'no_patterns': {'ru': 'не задано ни одного шаблона', 'en': 'no pattern given'},
}


def load(ctx, folder, settings):
    """Готовые варианты по языкам из банков модуля (синхронный акт чтения файла — `init` зовётся вне замка). Банка нет,
    он без нужного ключа или пуст — исключение: `init` упадёт, и ядро назовёт причину."""
    banks = {}
    for language, relative in (('ru', settings.bank_ru), ('en', settings.bank_en)):
        raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(os.path.join(folder, relative)).value
        templates = tomllib.loads(raw.decode('utf-8')).get('templates', {})
        bank = {}
        for key in VARIANT_KEYS:
            template = templates.get(key)
            if not isinstance(template, str) or not template:
                raise ValueError(f'text bank {relative}: no template «{key}» in section [templates]')
            variants = []
            for _ in range(settings.variants):
                text = ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY)
                if text and text not in variants:
                    variants.append(text)
            bank[key] = tuple(variants)
        banks[language] = bank
    return banks


def _language():
    found, language = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return language if found else DEFAULT_LANGUAGE


def variant(key):
    """Следующий готовый вариант текста `key` на языке системы, по кругу."""
    banks = state.TEXTS
    bank = banks.get(_language()) or banks.get(DEFAULT_LANGUAGE) or next(iter(banks.values()))
    variants = bank[key]
    return variants[state.TEXT_INDEX.increment() % len(variants)]


def text(key, **values):
    """Текст с данными на языке системы."""
    entry = FIXED[key]
    template = entry.get(_language()) or entry[DEFAULT_LANGUAGE]
    return template.format(**values)
