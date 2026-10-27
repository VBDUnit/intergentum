# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настроечные тулы (арх §7; К-1; вердикт 5): `change_language` — ручка ядра; `read_settings` — текст файла настроек
со штампом, секретные поля — маской у заданного (ядро); `write_settings` — текст целиком со штампом чтения
(`expect`): файл изменился — отказ, битый TOML — отказ со строкой, новое значение секрета — отказ с подсказкой
(текст ложится в ленту открытым); `write_secret_setting` — одно секретное поле, значение — секретный аргумент
(распознаватель прячет его в ленте до запуска), чтения нет (решение архитектора 27.10, вариант (а)). Штамп в ответе —
строка «размер:момент:bom:перевод строки», тул разбирает её обратно в штамп ядра."""
import datetime

from kernel.config import KernelConfigError
from kernel.modules import (ModuleError, SettingsChangedError, SettingsSecretTextError, SettingsStamp,
                            SettingsTextError)
from modules.basic_tools import state
from modules.basic_tools import texts
from modules.basic_tools.common import argument, secret_argument

KERNEL_TARGET = 'kernel'
STAMP_SEPARATOR = '|'
SEPARATOR_LINE = '\n---\n'
NEWLINES = {'\n': 'lf', '\r\n': 'crlf', '\r': 'cr'}
NEWLINES_BACK = {name: value for value, name in NEWLINES.items()}
ONLY_DIRECT = (('only_direct_resolution', True),)
EXTERNAL = True


def _target(value):
    name = (value or '').strip()
    return None if name.casefold() == KERNEL_TARGET else name


def stamp_text(stamp):
    modified = stamp.modified.isoformat() if isinstance(stamp.modified, datetime.datetime) else str(stamp.modified)
    return STAMP_SEPARATOR.join((str(stamp.size), modified, 'bom' if stamp.bom else 'nobom', NEWLINES.get(stamp.newline, 'lf')))


def parse_stamp(text):
    """Строка штампа из ответа чтения → `SettingsStamp` либо `None`."""
    parts = (text or '').strip().split(STAMP_SEPARATOR)
    if len(parts) != 4 or not parts[0].isdigit() or parts[3] not in NEWLINES_BACK:
        return None
    try:
        modified = datetime.datetime.fromisoformat(parts[1])
    except ValueError:
        return None
    return SettingsStamp(int(parts[0]), modified, parts[2] == 'bom', NEWLINES_BACK[parts[3]])


async def change_language(language):
    try:
        outcome = await state.CTX.kernel_config_async(kernel_language=language)
    except KernelConfigError as error:
        return texts.text('refused', reason=str(error))
    if outcome.refused:
        return texts.text('refused', reason='; '.join(texts.text('config_refused', name=name, reason=reason)
                                                     for name, reason in outcome.refused))
    if outcome.applied:
        return texts.text('language_applied', language=language)
    return texts.text('language_accepted', language=language)


CHANGE_LANGUAGE = dict(
    name='change_language',
    description={'ru': 'Сменить язык системы (ru / en / auto) — вступит после перезапуска.',
                 'en': 'Change the system language (ru / en / auto) — takes effect after restart.'},
    arguments=(argument('language', 'код языка или auto', 'language code or auto'),),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=190)


async def read_settings(target):
    try:
        result = await state.CTX.kernel_read_settings_text_async(_target(target))
    except ModuleError as error:
        return texts.text('refused', reason=str(error))
    tail = [texts.text('settings_stamp', stamp=stamp_text(result.stamp))]
    if result.changed_since_start:
        tail.append(texts.text('settings_changed_since_start'))
    return result.text + SEPARATOR_LINE + '\n'.join(tail)


READ_SETTINGS = dict(
    name='read_settings',
    description={'ru': 'Прочитать файл настроек ядра (target = kernel) или модуля как есть, с комментариями; в конце — '
                       'штамп для write_settings.',
                 'en': 'Read the settings file of the kernel (target = kernel) or of a module as is, with comments; the '
                       'stamp for write_settings is at the end.'},
    arguments=(argument('target', 'kernel или имя модуля', 'kernel or a module name'),),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=190)


def _names(items):
    return ', '.join(str(item) for item in items) if items else texts.text('none')


async def write_settings(target, content, expect=None):
    stamp = None
    if expect is not None and str(expect).strip():
        stamp = parse_stamp(expect)
        if stamp is None:
            return texts.refusal('bad_stamp')
    try:
        outcome = await state.CTX.kernel_write_settings_text_async(_target(target), content, expect=stamp)
    except SettingsChangedError:
        return texts.refusal('settings_stale')
    except SettingsSecretTextError as error:
        return texts.refusal('settings_secret_in_text', error=error)
    except SettingsTextError as error:
        return texts.refusal('settings_not_toml', error=error)
    except (ModuleError, KernelConfigError) as error:
        return texts.text('refused', reason=str(error))
    refused = tuple(f'{name}: {reason}' for name, reason in outcome.refused) if outcome.refused else ()
    return texts.text('settings_written', pending=_names(outcome.pending), applied=_names(outcome.applied),
                      refused=_names(refused))


WRITE_SETTINGS = dict(
    name='write_settings',
    description={'ru': 'Записать файл настроек ядра (target = kernel) или модуля целиком; expect — штамп из '
                       'read_settings: файл изменился с тех пор — отказ.',
                 'en': 'Write the whole settings file of the kernel (target = kernel) or of a module; expect — the '
                       'stamp from read_settings: refused if the file changed since.'},
    arguments=(argument('target', 'kernel или имя модуля', 'kernel or a module name'),
               argument('content', 'полный текст файла настроек (TOML с разметкой)', 'the full settings file text (TOML with markup)'),
               argument('expect', 'штамп из ответа read_settings', 'the stamp from a read_settings answer', optional=True)),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=300)

async def write_secret_setting(target, field, value):
    module = _target(target)
    if module is None:
        return texts.refusal('secret_kernel')
    path = tuple(part.strip() for part in (field or '').split('.'))
    if not all(path):
        return texts.refusal('secret_bad_field')
    try:
        await state.CTX.kernel_set_settings_secret_async(module, path, value)
    except ModuleError as error:
        return texts.text('refused', reason=str(error))
    dotted = '.'.join(path)
    return texts.text('secret_written' if value else 'secret_erased', field=dotted, target=module)


WRITE_SECRET_SETTING = dict(
    name='write_secret_setting',
    description={'ru': 'Задать одно секретное поле файла настроек модуля (токен, пароль, ключ API); значение в ленте не '
                       'видно, прочитать его назад нельзя — read_settings показывает маску «•••»; "" — стереть.',
                 'en': 'Set one secret field of a module settings file (token, password, API key); the value is not '
                       'visible in the feed and cannot be read back — read_settings shows the mask «•••»; "" erases it.'},
    arguments=(argument('target', 'имя модуля', 'a module name'),
               argument('field', 'путь поля через точку, например providers.lmstudio.token',
                        'the dotted path of the field, e.g. providers.lmstudio.token'),
               secret_argument('value', 'значение секрета; "" — стереть', 'the secret value; "" erases it')),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=190)

TOOLS = ((CHANGE_LANGUAGE, change_language), (READ_SETTINGS, read_settings), (WRITE_SETTINGS, write_settings),
         (WRITE_SECRET_SETTING, write_secret_setting))
