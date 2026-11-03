# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и язык системы).

Два рода текстов:
- **вариативные** (процесс умер вне протокола, обрыв загрузкой снимка) — из банков `[texts].bank_ru` / `bank_en`;
  варианты готовит генератор ядра в `init` (`VARIANTS_ONLY`), в телах берётся готовая строка по кругу;
- **с данными** (заголовки ответа, отказы по аргументам, строки каталога, подсказка кодировки) — словари ниже.

Трассировка ошибки скрипта идёт агенту как есть: это настоящий CPython, и его трассировка — честный и знакомый
модели ответ (в отличие от Typhon, где текст библиотеки агенту не показывается).

Язык — глобальная переменная `kernel_language`; нет языка в банке — английский."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.render import VARIANTS_ONLY
from modules.python_scripts import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
VARIANT_KEYS = ('crashed', 'aborted')

FIXED = {
    'value_header': {'ru': 'Результат:', 'en': 'Result:'},
    'no_value': {'ru': 'Скрипт выполнен, значения нет.', 'en': 'The script ran; it produced no value.'},
    'binary_value': {'ru': 'Результат — байты, приложены файлом ({count}).',
                     'en': 'The result is bytes, attached as a file ({count}).'},
    'exit_code': {'ru': 'Скрипт завершился вызовом exit с кодом {code}.',
                  'en': 'The script finished by calling exit with code {code}.'},
    'error_header': {'ru': 'Скрипт упал с ошибкой:', 'en': 'The script failed with an error:'},
    'memory_error': {'ru': 'Скрипту не хватило памяти (потолок процесса {cap} МБ):',
                     'en': 'The script ran out of memory (process ceiling {cap} MB):'},
    'output_header': {'ru': '[вывод stdout]', 'en': '[stdout output]'},
    'stderr_header': {'ru': '[диагностика stderr]', 'en': '[stderr diagnostics]'},
    'stderr_prefix': {'ru': '[stderr] ', 'en': '[stderr] '},
    'trace_prefix': {'ru': '[пакет] ', 'en': '[package] '},
    'output_trimmed': {'ru': '\n[… вывод обрезан, полный текст — в ленте тула …]\n',
                       'en': '\n[… output trimmed, the full text is in the tool feed …]\n'},
    'sfs_limit': {'ru': 'Исчерпан потолок sfs на этот запуск — объём или число записей.',
                  'en': 'A per-run sfs ceiling was reached — volume or number of writes.'},
    'refused': {'ru': 'Скрипт не запущен: {reason}.', 'en': 'The script was not run: {reason}.'},
    'inputs_bad_yaml': {'ru': 'аргумент inputs — не YAML ({error}); передай словарь, например «x: 21»',
                        'en': 'the inputs argument is not YAML ({error}); pass a mapping, e.g. "x: 21"'},
    'inputs_not_mapping': {'ru': 'аргумент inputs — YAML-словарь «имя: значение», а пришло: {kind}',
                           'en': 'the inputs argument must be a YAML mapping "name: value", got: {kind}'},
    'inputs_bad_name': {'ru': 'ключ inputs {name!r} — не имя переменной: нужны буквы, цифры и «_», не с цифры',
                        'en': 'the inputs key {name!r} is not a variable name: use letters, digits and "_", not '
                              'starting with a digit'},
    'inputs_bad_value': {'ru': 'значение inputs {name!r} нельзя передать скрипту: годятся строки, числа, true/false, '
                               'null, списки и словари, без тегов YAML',
                         'en': 'the inputs value {name!r} cannot be passed to the script: use strings, numbers, '
                               'true/false, null, lists and mappings, without YAML tags'},
    'inputs_name_taken': {'ru': 'ключ inputs {name!r} совпадает с готовым именем скрипта (sfs или точка входа '
                                'объявленного пакета) — назови переменную иначе',
                          'en': 'the inputs key {name!r} clashes with a ready name of the script (sfs or an entry point '
                                'of a declared package) — rename the variable'},
    'unknown_package': {'ru': 'нет пакета «{name}»; доступны: {known}', 'en': 'there is no package «{name}»; available: {known}'},
    'no_packages_known': {'ru': 'пакетов нет', 'en': 'no packages'},
    'catalog_not_ready': {'ru': 'каталог пакетов ещё собирается — повтори позже',
                          'en': 'the package catalog is still being built — try again later'},
    'bad_paths': {'ru': 'аргумент paths — строки «путь режим»: путь без «.» и «..», режим r, w или rw; ошибка в «{line}»',
                  'en': 'argument paths is lines «path mode»: a path without «.» and «..», mode r, w or rw; '
                        'error in «{line}»'},
    'paths_rejected': {'ru': 'перечень путей не принят: путь {reason} указан дважды',
                       'en': 'the path list was not accepted: path {reason} is listed twice'},
    'too_many_attachments': {'ru': 'вложений больше, чем можно за один запуск: {count} из {limit}',
                             'en': 'more attachments than one run allows: {count} of {limit}'},
    'launch_failed': {'ru': 'процесс Python не запустился: {reason}', 'en': 'the Python process did not start: {reason}'},
    'facade_failed': {'ru': 'пакет «{name}» не загрузился в процессе Python: {reason}',
                      'en': 'package «{name}» failed to load in the Python process: {reason}'},
    'hash_file_missing': {'ru': 'файла {path} нет', 'en': 'there is no file {path}'},
    'hash_too_big': {'ru': 'файл {path} больше {limit} байт — защита хешем для него недоступна',
                     'en': 'file {path} is larger than {limit} bytes — hash protection is not available for it'},
    'hash_mismatch': {'ru': 'хеш файла {path} не совпал с переданным — файл изменён, запуск отменён',
                      'en': 'the hash of file {path} does not match the given one — the file was changed, the run is '
                            'cancelled'},
    'package_line': {'ru': '- {name}: {description}', 'en': '- {name}: {description}'},
    'package_name_line': {'ru': '- {name}', 'en': '- {name}'},
    'isolation_process': {'ru': 'отдельный процесс без контейнера: у скрипта права и сеть агентной системы',
                          'en': 'a separate process without a container: the script has the agent system\'s rights and '
                                'network'},
    'environment': {'ru': 'Python {python}, библиотек установлено: {count}', 'en': 'Python {python}, {count} libraries '
                                                                                   'installed'},
    'environment_unknown': {'ru': 'состав окружения узнается при первом запуске',
                            'en': 'the environment contents become known on the first run'},
}

#: Подсказка кодировки (арх §8в `encoding_hint`, канон v26.53-fo) — ключ в конец описания тула; для Python почти одна
#: на все ОС, разница — консоль Windows.
ENCODING_HINT = {
    'Windows': {
        'ru': 'Кодировка: файлы всегда открывай с явным encoding="utf-8" (и open(), и pathlib); печать кириллицы — '
              'только после sys.stdout.reconfigure(encoding="utf-8"); подпроцессы — text=True, encoding="utf-8", '
              'иначе вывод придёт в кодировке консоли.',
        'en': 'Encoding: always open files with an explicit encoding="utf-8" (both open() and pathlib); print non-ASCII '
              'text only after sys.stdout.reconfigure(encoding="utf-8"); subprocesses — text=True, encoding="utf-8", '
              'otherwise their output arrives in the console code page.'},
    'other': {
        'ru': 'Кодировка: файлы всегда открывай с явным encoding="utf-8" (и open(), и pathlib); подпроцессы — '
              'text=True, encoding="utf-8". Если вместо букв «?» — задай переменную окружения PYTHONIOENCODING=utf-8.',
        'en': 'Encoding: always open files with an explicit encoding="utf-8" (both open() and pathlib); subprocesses — '
              'text=True, encoding="utf-8". If letters turn into «?», set the environment variable '
              'PYTHONIOENCODING=utf-8.'},
}


def load(ctx, folder, settings):
    """Готовые варианты по языкам из банков модуля (синхронный акт чтения файла — `init` зовётся вне замка). Банка
    нет, он без нужного ключа или пуст — исключение: `init` упадёт, и ядро назовёт причину."""
    banks = {}
    for language_code, relative in (('ru', settings.bank_ru), ('en', settings.bank_en)):
        raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(os.path.join(folder, relative)).value
        templates = tomllib.loads(raw.decode('utf-8')).get('templates', {})
        bank = {}
        for key in VARIANT_KEYS:
            template = templates.get(key)
            if not isinstance(template, str) or not template:
                raise ValueError(f'text bank {relative}: no template «{key}» in section [templates]')
            variants = []
            for _ in range(settings.variants):
                rendered = ctx.kernel_try_render_text_non_atomic(template, None, VARIANTS_ONLY)
                if rendered and rendered not in variants:
                    variants.append(rendered)
            bank[key] = tuple(variants)
        banks[language_code] = bank
    return banks


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found else DEFAULT_LANGUAGE


def pick(entry):
    return entry.get(language()) or entry[DEFAULT_LANGUAGE]


def variant(key):
    """Следующий готовый вариант текста `key` на языке системы, по кругу."""
    banks = state.TEXTS
    bank = banks.get(language()) or banks.get(DEFAULT_LANGUAGE) or next(iter(banks.values()))
    variants = bank[key]
    return variants[state.TEXT_INDEX.increment() % len(variants)]


def text(key, **values):
    """Текст с данными на языке системы."""
    return pick(FIXED[key]).format(**values)
