# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык `tools` §9а: тул сам ничего не переводит — банк и язык системы).

Два рода текстов:
- **вариативные** (остановка защитой или падение исполнителя — одна формулировка, внутренний сбой, обрыв загрузкой снимка, напоминание о
  природе языка) — из банков `[texts].bank_ru` / `bank_en`; варианты готовит генератор ядра в `init`
  (`VARIANTS_ONLY`), в телах берётся готовая строка по кругу атомарным счётчиком (арх II.8.3: одинаковые фразы,
  повторяясь, закрепляют сами себя);
- **с данными** (ошибка скрипта, отказы по аргументам, заголовки ответа, строки каталога) — словари ниже, подстановка
  `str.format`.

**Ни одного текста библиотеки в ленте** (арх II.3.5, II.8.3): ошибку скрипта модуль формулирует сам, по-английски
(вердикт архитектора 20.10) — лексема скрипта на месте ошибки, строка и столбец, вид ошибки или машинный признак
расхождения с Python; текст библиотеки уходит только оператору.

Язык — глобальная переменная `kernel_language`; нет языка в банке — английский."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.render import VARIANTS_ONLY
from modules.typhon_heavy import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'
VARIANT_KEYS = ('reminder', 'stopped', 'internal', 'aborted')

FIXED = {
    'value_header': {'ru': 'Результат:', 'en': 'Result:'},
    'no_value': {'ru': 'Скрипт выполнен, значения нет.', 'en': 'The script ran; it produced no value.'},
    'output_header': {'ru': '[вывод print]', 'en': '[print output]'},
    'output_trimmed': {'ru': '\n[… вывод обрезан, полный текст — в ленте тула …]\n',
                       'en': '\n[… output trimmed, the full text is in the tool feed …]\n'},
    'file_effects': {'ru': 'Файловые изменения могли сохраниться. Перед повтором проверь, что уже записано, '
                           'перемещено или удалено.',
                     'en': 'File changes may have persisted. Before retrying, check what was already written, moved or deleted.'},
    'unknown_package': {'ru': 'нет пакета «{name}»; доступны: {known}', 'en': 'there is no package «{name}»; available: {known}'},
    'no_packages_known': {'ru': 'пакетов нет', 'en': 'no packages'},
    'paths_feed': {'ru': 'путь {path} относится к папкам вложений. Убери его из paths. Доступ к вложениям зависит '
                         'от ленты. Если файл в другой ленте, попроси переслать его как вложение',
                   'en': '{path} is an attachment path. Remove it from paths. Attachment access depends on the feed. '
                         'If the file is in another feed, ask for it as an attachment'},
    'file_paths_hint': {'ru': 'Проверь имя файла и режим доступа в paths для этой операции.',
                        'en': 'Check the filename and the access mode declared in paths for this operation.'},
    'archives_no_paths': {'ru': 'В этом вызове указан пакет Archives. Пути на диске в paths не объявлены.',
                          'en': 'This call declared Archives. No disk paths were declared in paths.'},
    'too_many_paths': {'ru': 'итоговых файловых правил больше {limit}, включая служебные. Сократи список paths',
                       'en': 'more than {limit} effective file rules, including built-in rules. Shorten paths'},
    'too_many_attachments': {'ru': 'вложений больше, чем можно за один запуск: {count} из {limit}',
                             'en': 'more attachments than one run allows: {count} of {limit}'},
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
    'inputs_name_taken': {'ru': 'ключ inputs {name!r} совпадает с именем из объявленного пакета — назови переменную '
                                'иначе',
                          'en': 'the inputs key {name!r} clashes with a name of a declared package — rename the '
                                'variable'},
    'package_line': {'ru': '- {name}: {description}', 'en': '- {name}: {description}'},
    'package_name_line': {'ru': '- {name}', 'en': '- {name}'},
    'package_source': {'ru': '- {name} (модуль {module}): {description}', 'en': '- {name} (module {module}): {description}'},
    'no_packages': {'ru': 'Пакеты ещё не подключены: их может дать навык (load_skill). До тех пор скрипт может только '
                             'вычислять.',
                     'en': 'No packages are connected yet: a skill may bring them (load_skill). Until then scripts can only '
                           'compute.'},
    'catalog_not_ready': {'ru': 'Каталог пакетов ещё собирается — повтори позже.',
                          'en': 'The package catalog is still being built — try again later.'},
    'no_section': {'ru': 'в пакете «{name}» нет раздела «{section}»; разделы: {known}',
                   'en': 'package «{name}» has no section «{section}»; sections: {known}'},
}

#: Ошибка скрипта — только по-английски (вердикт архитектора 20.10): что не удалось и где, с самой лексемой
#: из текста скрипта. Вид ошибки библиотеки → что случилось, своими словами (арх II.3.5).
#: Ошибка настройки хоста (вид `host_setup`, TyphonHeavy 0.8.1): сломался не скрипт, а то, что хозяин готовит прогону
#: (файлы, пакет, канал к ядру). Свои слова, без текста библиотеки (арх II.3.5); причина — оператору оповещением.
HOST_SETUP_BEFORE = ('Error before the script ran: this run could not be set up on the host side (file access or a '
                     'package). This is not a problem in the script — do not change the script because of it.')
HOST_SETUP_AT = ('Error at line {line}, column {column}: a file operation could not be completed on the host side. '
                 'This is not a problem in the script.')

KIND_TEXTS = {
    'syntax': 'the script text does not parse',
    'name': 'a name that does not exist was used',
    'type': 'an operation on a value of the wrong type',
    'value': 'an invalid value',
    'index': 'an index out of range',
    'key': 'a missing dictionary key',
    'zero_division': 'division by zero',
    'python_mismatch': 'a Python construct that is forbidden here',
    'file': 'a file operation failed (no such file, a folder, or no access) — check the path, e.g. with os.path.exists',
}
GENERIC_KIND = 'a runtime error'

#: Машинный признак расхождения с Python → подсказка своими словами (ключи — у библиотеки, `TyphonError.mismatch`).
MISMATCH_TEXTS = {
    'lambda': 'there is no `lambda` — declare a top-level `def` and call it by name',
    'class': 'there are no classes — use a dict for fields or a tuple',
    'import': 'relative imports are forbidden; import an available module by its public name',
    'import-star': 'import names explicitly; star imports are forbidden',
    'import-nested': 'move import to module level, outside def and eval/exec called from def',
    'exception-groups': 'use ordinary except handlers; except* is forbidden',
    'with': 'this object does not support `with` — use it without the block',
    'yield': 'there are no generators — build a list or a comprehension',
    'genexpr': 'there are no generator expressions — use a list comprehension `[...]`',
    'async': 'there is no `async`/`await` — write plain sequential code',
    'nonlocal': 'there is no `nonlocal` — `global` writes a top-level variable',
    'del': 'there is no `del` — build a new list or dict without the unwanted item',
    'nested-def': 'a function cannot be declared inside a function — top level only',
    'func-as-value': 'a function is not a value: it can only be called',
    'star-args': 'a final `*rest` is allowed in a declaration; list the fixed parameters by name before it',
    'decorator': 'there are no decorators',
    'annotation': 'there are no type annotations — drop them',
    'implicit-concat': 'adjacent strings are not joined implicitly — put a `+` between them',
    'loop-else': 'loops have no `else` — use a flag set before the loop',
    'percent-format': 'there is no `%` formatting — use an f-string',
    'type-as-string': 'a type name is not a string here — pass the type itself',
    'literal-case': 'constants are spelled as in Python: `True`, `False`, `None`',
    'blocked-builtin': 'this built-in function is not available here',
    'decimal-fractional-power': 'a fractional power of a Decimal is not available — convert to float',
    'decimal-method': 'this Decimal method is not available',
    'nan-payload': 'a NaN with a payload is not supported',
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


def _pick(entry):
    return entry.get(language()) or entry[DEFAULT_LANGUAGE]


def variant(key):
    """Следующий готовый вариант текста `key` на языке системы, по кругу."""
    banks = state.TEXTS
    bank = banks.get(language()) or banks.get(DEFAULT_LANGUAGE) or next(iter(banks.values()))
    variants = bank[key]
    return variants[state.TEXT_INDEX.increment() % len(variants)]


def text(key, **values):
    """Текст с данными на языке системы."""
    return _pick(FIXED[key]).format(**values)


#: Потолок длины лексемы, которую текст ошибки цитирует из скрипта (длиннее — обрезается многоточием): имя или
#: число в коде не бывает длиннее; дальше это уже кусок данных, а не указание на место.
TOKEN_LIMIT = 64
TRIM = '…'


def _token(script, position):
    """Лексема скрипта на месте ошибки (строка и столбец — с единицы): имя или число целиком, иначе один символ.
    Это текст, который агент написал сам, — не текст библиотеки и не данные прогона."""
    lines = script.splitlines()
    if not 1 <= position.line <= len(lines):
        return ''
    line = lines[position.line - 1]
    start = position.column - 1
    if not 0 <= start < len(line):
        return ''
    end = start
    while end < len(line) and (line[end].isalnum() or line[end] == '_'):
        end += 1
    token = line[start:end] if end > start else line[start]
    return token if len(token) <= TOKEN_LIMIT else token[:TOKEN_LIMIT] + TRIM


def host_setup_error(position):
    """Ошибка настройки хоста своими словами: до запуска скрипта либо на его строке (сбой канала к ядру ФС)."""
    if position is None:
        return HOST_SETUP_BEFORE
    return HOST_SETUP_AT.format(line=position.line, column=position.column)


def _library_reason(message):
    """Текст ошибки библиотеки без её приставки позиции (`line 3: …`, `строка 3: …`): позицию называем сами."""
    text = (message or '').strip()
    for prefix in ('line ', 'строка '):
        if text.startswith(prefix):
            head, colon, rest = text.partition(': ')
            if colon and head[len(prefix):].isdigit():
                return rest.strip()
    return text


def script_error(script, kind, position, mismatch, message=None):
    """Ошибка скрипта по-английски: что не удалось (лексема из скрипта), где и почему. Почему — текст самой
    библиотеки: её тексты ошибок нейтральны и пишутся для модели (решение владельца 10.11; трасса `shepherd` 09.11 —
    общая фраза «an invalid value» вместо «CSS colour names are restricted here» не давала агенту ничего); свои слова
    по виду или признаку расхождения с Python — только когда текста нет."""
    what = _library_reason(message).rstrip('.') or MISMATCH_TEXTS.get(mismatch) or KIND_TEXTS.get(kind, GENERIC_KIND)
    token = _token(script, position).strip() if position is not None else ''
    if token:
        return (f'Error while running `{token}` (line {position.line}, column {position.column}): '
                f'could not execute — {what}.')
    if position is not None:
        return f'Error while running the script (line {position.line}, column {position.column}): {what}.'
    return f'Error while running the script: {what}.'
