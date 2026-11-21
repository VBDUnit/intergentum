# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и язык системы).

Два рода текстов:
- **вариативные** (обрыв загрузкой снимка, смерть процесса оболочки) — из банков `[texts].bank_ru` / `bank_en`;
  варианты готовит генератор ядра в `init` (`VARIANTS_ONLY`), в телах берётся готовая строка по кругу атомарным
  счётчиком;
- **с данными** (код завершения, диагностика, отказы по аргументам) — словарь ниже, подстановка `str.format`.

Язык — глобальная переменная `kernel_language`; нет языка в банке — английский."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.render import VARIANTS_ONLY
from modules.safe_shell import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
VARIANT_KEYS = ('aborted', 'worker_died')

FIXED = {
    'progress_decode_audio': {'ru': 'декодировано {done} с звука', 'en': 'decoded {done} s of audio'},
    'progress_encode_audio': {'ru': 'закодировано {done} с звука', 'en': 'encoded {done} s of audio'},
    'progress_frames': {'ru': 'обработано кадров: {done}', 'en': 'processed frames: {done}'},
    'progress_process': {'ru': 'идёт обработка', 'en': 'processing'},
    'progress_total': {'ru': ' из {total}', 'en': ' out of {total}'},
    'exit_code': {'ru': '[код завершения: {code}]', 'en': '[exit code: {code}]'},
    # Заголовок диагностики — отдельным чанком, сама диагностика — чанком `script_output = stderr` следом.
    'diagnostic_header': {'ru': '[диагностика]', 'en': '[stderr]'},
    'binary_output': {'ru': '[вывод двоичный — приложен файлом]', 'en': '[binary output — attached as a file]'},
    'refused': {'ru': 'строка не выполнена: {text}', 'en': 'the line was not run: {text}'},
    'bad_paths': {'ru': 'аргумент paths — строки «путь режим»: путь без «.» и «..», режим r, w или rw; ошибка в «{line}»',
                  'en': 'argument paths is lines «path mode»: a path without «.» and «..», mode r, w or rw; '
                        'error in «{line}»'},
    'paths_feed': {'ru': 'путь {path} относится к папкам вложений. Убери его из paths. Доступ к вложениям зависит '
                         'от ленты. Если файл в другой ленте, попроси переслать его как вложение.',
                   'en': '{path} is an attachment path. Remove it from paths. Attachment access depends on the feed. '
                         'If the file is in another feed, ask for it as an attachment.'},
    'paths_conflict': {'ru': 'для пути {path} указаны разные режимы доступа. Оставь один режим.',
                       'en': 'path {path} has conflicting access modes. Specify one mode.'},
    'paths_rejected': {'ru': 'перечень путей не принят: {reason}', 'en': 'the path list was not accepted: {reason}'},
    'syntax_notes': {'ru': 'запрещено всё, кроме: конвейера `|`, связок `&&`, `||`, `;` и перевода строки, '
                           'перенаправлений `>`, `>>`, `<`, `2>`, `2>>`, `2>&1`, `&>`, переменных `$ИМЯ`, подстановки '
                           '`$(…)` и кавычек; необъявленная переменная — ошибка, а не пустая строка.',
                     'en': 'everything is forbidden except: the pipe `|`, the links `&&`, `||`, `;` and a newline, '
                           'redirections `>`, `>>`, `<`, `2>`, `2>>`, `2>&1`, `&>`, variables `$NAME`, substitution '
                           '`$(…)` and quotes; an undeclared variable is an error, not an empty string.'},
    'command_line': {'ru': '- {name}: {description}', 'en': '- {name}: {description}'},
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
