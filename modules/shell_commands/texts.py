# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и язык системы).

Два рода текстов:
- **вариативные** (обрыв загрузкой снимка) — из банков `[texts].bank_ru` / `bank_en`; варианты готовит генератор ядра
  в `init` (`VARIANTS_ONLY`), в телах берётся готовая строка по кругу атомарным счётчиком;
- **с данными** (код завершения, обрезка, отказы по хешу) — словарь ниже, подстановка `str.format`.

Язык — глобальная переменная `kernel_language`; нет языка в банке — английский."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.render import VARIANTS_ONLY
from modules.shell_commands import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
VARIANT_KEYS = ('aborted',)

FIXED = {
    'exit_code': {'ru': '[код завершения: {code}]', 'en': '[exit code: {code}]'},
    'stderr_prefix': {'ru': '[stderr] ', 'en': '[stderr] '},
    # заголовок потока ошибок — свой чанк без метки `script_output`: сам вывод — следующим чанком, ровно текстом
    'stderr_header': {'ru': '[поток ошибок]', 'en': '[stderr]'},
    'output_truncated': {'ru': '\n… [вывод обрезан до {limit} символов; полный — в ленте тула] …\n',
                         'en': '\n… [output trimmed to {limit} characters; the full one is in the tool feed] …\n'},
    'hash_mismatch': {'ru': 'команда не выполнена: хеш файла «{path}» не совпал с переданным — файл изменён или не тот.',
                      'en': 'the command was not run: the hash of «{path}» does not match the one given — the file was '
                            'changed or is the wrong one.'},
    'hash_file_missing': {'ru': 'команда не выполнена: файла «{path}» нет — хеш проверять не над чем.',
                          'en': 'the command was not run: there is no file «{path}» — nothing to check the hash of.'},
    'hash_too_big': {'ru': 'команда не выполнена: файл «{path}» тяжелее {limit} байт — защита хешем на таком не '
                           'работает (арх §II.4).',
                     'en': 'the command was not run: the file «{path}» is heavier than {limit} bytes — hash protection '
                           'does not work on such a file (arch §II.4).'},
    'launch_failed': {'ru': 'команда не запущена: {reason}', 'en': 'the command did not start: {reason}'},
    'stdin_not_encodable': {'ru': 'процесс не запущен: текст stdin не кодируется в кодировку системы {encoding} '
                                  '({reason}) — портить вход заменой символов нельзя.',
                            'en': 'the process was not started: the stdin text cannot be encoded in the system encoding '
                                  '{encoding} ({reason}) — the input must not be spoiled by replacing characters.'},
    'no_program': {'ru': 'программа не запущена: путь к программе (path) пуст.',
                   'en': 'the program was not started: the program path (path) is empty.'},
    'nul_in_argument': {'ru': 'программа не запущена: в пути или аргументе есть нулевой символ — ОС такой аргумент не '
                              'передаёт.',
                        'en': 'the program was not started: the path or an argument contains a NUL character — the OS '
                              'cannot pass such an argument.'},
    'no_shell': {'ru': 'оболочка «{shell}» недоступна; доступны: {available}',
                 'en': 'the shell «{shell}» is unavailable; available: {available}'},
}


def load(ctx, folder, settings):
    """Готовые варианты по языкам из банков модуля (синхронный акт чтения файла — `init` зовётся вне замка). Банка
    нет, он без нужного ключа или пуст — исключение: `init` упадёт, и ядро назовёт причину."""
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


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found else DEFAULT_LANGUAGE


def variant(key):
    """Следующий готовый вариант текста `key` на языке системы, по кругу."""
    banks = state.TEXTS
    bank = banks.get(language()) or banks.get(DEFAULT_LANGUAGE) or next(iter(banks.values()))
    variants = bank[key]
    return variants[state.TEXT_INDEX.increment() % len(variants)]


def text(key, **values):
    """Текст с данными на языке системы."""
    entry = FIXED[key]
    template = entry.get(language()) or entry[DEFAULT_LANGUAGE]
    return template.format(**values)
