# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настроечные тулы (арх §7; К-1; вердикт 5; ТЗ `TZ_kernel_settings_storage_and_timers` §7). Настройки ядра и модулей
ходят через двери ядра копией-значением (`Settings`): дверь чтения отдаёт копию, тул меняет её и пишет дверью записи.

- `change_language` — копия настроек ядра, в ней — язык, запись.
- `read_settings` — копия YAML-ом: значение, подпись и подсказка на языке системы, ограничения разметки, умолчание
  и признак «изменено» у изменённого, класс применения у ядра; у секрета — только «задан / не задан», значения в
  копии нет (ядро).
- `write_settings` — изменения словарём: YAML «ключ: значение», ключ — как в ответе чтения, `null` — вернуть
  умолчание; одно неверное изменение — отказ всего вызова, ничего не записано. Секрет значением — отказ с подсказкой
  (значение легло бы в ленту открытым).
- `write_secret_setting` — одно секретное поле, значение — секретный аргумент (распознаватель прячет его в ленте до
  запуска), чтения нет (решение архитектора 27.10, вариант (а)).

Ключ в ответе и в изменениях — части пути через точку; часть с точкой внутри — в двойных кавычках
(`"imports.lmstudio".enabled`), как ключ TOML."""
from collections.abc import Mapping

from kernel.config import KernelConfigError
from kernel.modules import ModuleError, SettingsChangedError, SettingsValueError
from modules.basic_tools import state
from modules.basic_tools import texts
from modules.basic_tools.common import argument, parse_flag, secret_argument

KERNEL_TARGET = 'kernel'
LANGUAGE_KEY = ('kernel_language',)
#: Секция паспорта модуля: не настройка, в ответе чтения её нет; кроме отключения модуля — его выбирает человек.
PASSPORT = 'module'
DISABLED_PATH = (PASSPORT, 'disabled')
#: Ограничения разметки `#@`, которые нужны модели, чтобы задать верное значение (остальная разметка — для окна).
CONSTRAINT_KEYS = ('type', 'values', 'min', 'max', 'readonly')
ONLY_DIRECT = (('only_direct_resolution', True),)
EXTERNAL = True
QUOTE = '"'


def _target(value):
    name = (value or '').strip()
    return None if name.casefold() == KERNEL_TARGET else name


def _dotted(path):
    return '.'.join(f'{QUOTE}{part}{QUOTE}' if '.' in str(part) else str(part) for part in path)


def _split(key):
    """Ключ через точку → путь-кортеж; часть в двойных кавычках — целиком. Пустая часть или незакрытая кавычка —
    `ValueError`."""
    parts, current, quoted, closed = [], [], False, False
    for char in key:
        if char == QUOTE:
            if quoted:
                closed = True
            elif current:
                raise ValueError(f'кавычка посреди части ключа «{key}»')
            quoted = not quoted
        elif char == '.' and not quoted:
            parts.append(''.join(current))
            current, closed = [], False
        elif closed:
            raise ValueError(f'после закрывающей кавычки в ключе «{key}» — не точка')
        else:
            current.append(char)
    if quoted:
        raise ValueError(f'незакрытая кавычка в ключе «{key}»')
    parts.append(''.join(current))
    if not all(part.strip() for part in parts):
        raise ValueError(f'пустая часть ключа «{key}»')
    return tuple(part.strip() for part in parts)


def _plain(value):
    """Разметка узла — снимок только для чтения (`mappingproxy`, кортежи) → словари и списки для YAML."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def _local(value):
    """Подпись разметки `{ru, en}` → строка на языке системы (нет языка — английская)."""
    if isinstance(value, Mapping):
        return value.get(texts.language()) or value.get(texts.DEFAULT_LANGUAGE) or next(iter(value.values()), '')
    return value


def _secret_word(is_set):
    return texts.text('secret_set' if is_set else 'secret_unset')


def _entity_secrets(settings, node):
    """Секретные поля набора сущностей → `{имя.поле: задан / не задан}`."""
    out = {}
    for name, fields in (node.value or {}).items():
        if not isinstance(fields, dict):
            continue
        for field in fields:
            path = (*node.path, name, field)
            if settings.is_secret(path):
                out[_dotted((name, field))] = _secret_word(settings.node(path).secret_set)
    return out


def _entry(settings, node):
    if node.secret:
        return {'secret': _secret_word(node.secret_set)}
    entry = {'value': node.value}
    markup = node.markup
    for name in ('title', 'help'):
        if name in markup:
            entry[name] = _local(markup[name])
    for name in CONSTRAINT_KEYS:
        if name in markup:
            entry[name] = _plain(markup[name])
    if node.changed:
        entry['changed'] = True
        entry['default'] = node.default
    if node.apply_class is not None:
        entry['apply'] = node.apply_class
    if node.entities:
        secrets = _entity_secrets(settings, node)
        if secrets:
            entry['secrets'] = secrets
    return entry


def _full_entry(settings, node):
    """Узел для окна настроек: разметка целиком (подписи — словарём языков), умолчание и «изменено» — всегда."""
    entry = {'markup': _plain(node.markup)}
    if node.secret:
        entry['secret'] = _secret_word(node.secret_set)
        return entry
    entry.update(value=node.value, default=node.default, changed=bool(node.changed))
    if node.apply_class is not None:
        entry['apply'] = node.apply_class
    if node.entities:
        secrets = _entity_secrets(settings, node)
        if secrets:
            entry['secrets'] = secrets
    return entry


def _shown(settings, path):
    """Паспорт `[module]` модуля — не настройка, кроме отключения модуля."""
    return settings.target is None or path[0] != PASSPORT or path == DISABLED_PATH


def _names(items):
    return ', '.join(str(item) for item in items) if items else texts.text('none')


def _outcome_text(outcome):
    if not (outcome.applied or outcome.pending or outcome.refused):
        return texts.text('settings_nothing')
    refused = tuple(f'{name}: {reason}' for name, reason in outcome.refused)
    return texts.text('settings_written', pending=_names(outcome.pending), applied=_names(outcome.applied),
                      refused=_names(refused))


async def change_language(language):
    try:
        settings = await state.CTX.kernel_read_settings_async(None)
        settings.set(LANGUAGE_KEY, language)
        outcome = await state.CTX.kernel_write_settings_async(settings)
    except SettingsChangedError:
        return texts.refusal('settings_stale')
    except (ModuleError, KernelConfigError) as error:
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


async def read_settings(target, full=None):
    full, refusal = parse_flag('full', full, False)
    if refusal is not None:
        return refusal
    try:
        settings = await state.CTX.kernel_read_settings_async(_target(target))
    except ModuleError as error:
        return texts.text('refused', reason=str(error))
    entry = _full_entry if full else _entry
    answer = {'target': KERNEL_TARGET if settings.target is None else settings.target,
              'changed_since_start': settings.changed_since_start,
              'settings': {_dotted(node.path): entry(settings, node) for node in settings.nodes()
                           if _shown(settings, node.path)}}
    if full:
        answer['sections'] = [{'path': _dotted(section.path), 'markup': _plain(section.markup)}
                              for section in settings.sections() if _shown(settings, section.path)]
        answer['header'] = _plain(settings.header)
    return state.CTX.kernel_dump_yaml_non_atomic(answer)


READ_SETTINGS = dict(
    name='read_settings',
    description={'ru': 'Прочитать настройки ядра (target = kernel) или модуля: YAML «ключ → значение, подпись, '
                       'ограничения, умолчание у изменённого»; у секрета — только «задан / не задан».',
                 'en': 'Read the settings of the kernel (target = kernel) or of a module: YAML «key → value, title, '
                       'constraints, default of a changed one»; a secret shows only «set / not set».'},
    arguments=(argument('target', 'kernel или имя модуля', 'kernel or a module name'),
               argument('full', 'true — вся разметка #@ на всех языках, умолчания, секции и шапка (окно настроек)',
                        'true — the whole #@ markup in all languages, defaults, sections and header (the settings window)',
                        optional=True)),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=190)


def _parse_changes(text):
    """Текст аргумента → `{путь: значение}` либо текст отказа."""
    try:
        changes = state.CTX.kernel_load_yaml_non_atomic(text or '')
    except ValueError as error:
        return None, texts.refusal('settings_bad_changes', error=error)
    if not isinstance(changes, dict) or not changes:
        return None, texts.refusal('settings_bad_changes', error=type(changes).__name__)
    out = {}
    for key, value in changes.items():
        try:
            out[_split(str(key))] = value
        except ValueError as error:
            return None, texts.refusal('settings_bad_changes', error=error)
    return out, None


#: Выключатель модуля — `[module].disabled`.
MODULE_SWITCH = ('module', 'disabled')


def _switches_critical_off(settings, target, paths):
    """Изменения выключают критический модуль. Решение владельца 02.11 (вторая редакция): включать модуль тулом можно
    (окно интерфейса показывает и выключенные модули), выключать — только некритический: без критического система не
    живёт. Судится итог копии настроек по выключателю, тронутому изменениями."""
    touched = any(tuple(str(part).casefold() for part in path) == MODULE_SWITCH for path in paths)
    if target is None or not touched or settings.get(MODULE_SWITCH, False) is not True:
        return False
    return state.CTX.kernel_get_module_info_atomic(target).critical


async def write_settings(target, changes):
    parsed, refusal = _parse_changes(changes)
    if refusal is not None:
        return refusal
    try:
        settings = await state.CTX.kernel_read_settings_async(_target(target))
    except ModuleError as error:
        return texts.text('refused', reason=str(error))
    for path, value in parsed.items():
        key = _dotted(path)
        if value is not None and settings.is_secret(path):
            return texts.refusal('settings_secret_value', key=key)
        try:
            if value is None:
                settings.reset(path)
            else:
                settings.set(path, value)
        except SettingsValueError as error:
            return texts.refusal('settings_bad_value', key=key, error=error)
    if _switches_critical_off(settings, _target(target), parsed):
        return texts.refusal('settings_module_critical', key='module.disabled', module=_target(target))
    try:
        outcome = await state.CTX.kernel_write_settings_async(settings)
    except SettingsChangedError:
        return texts.refusal('settings_stale')
    except SettingsValueError as error:
        return texts.refusal('settings_bad_value', key=_dotted(error.path or ()), error=error)
    except (ModuleError, KernelConfigError) as error:
        return texts.text('refused', reason=str(error))
    return _outcome_text(outcome)


WRITE_SETTINGS = dict(
    name='write_settings',
    description={'ru': 'Изменить настройки ядра (target = kernel) или модуля: changes — YAML «ключ: значение», ключи — '
                       'как в ответе read_settings, null — вернуть умолчание; одно неверное — не записано ничего.',
                 'en': 'Change the settings of the kernel (target = kernel) or of a module: changes is YAML «key: '
                       'value», keys as in a read_settings answer, null returns the default; one wrong — nothing is '
                       'written.'},
    arguments=(argument('target', 'kernel или имя модуля', 'kernel or a module name'),
               argument('changes', 'изменения: YAML «ключ: значение»', 'the changes: YAML «key: value»')),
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
    description={'ru': 'Задать одно секретное поле настроек модуля (токен, пароль, ключ API); значение в ленте не '
                       'видно, прочитать его назад нельзя — read_settings показывает только «задан»; "" — стереть.',
                 'en': 'Set one secret field of the settings of a module (token, password, API key); the value is not '
                       'visible in the feed and cannot be read back — read_settings shows only «set»; "" erases it.'},
    arguments=(argument('target', 'имя модуля', 'a module name'),
               argument('field', 'путь поля через точку, например providers.lmstudio.token',
                        'the dotted path of the field, e.g. providers.lmstudio.token'),
               secret_argument('value', 'значение секрета; "" — стереть', 'the secret value; "" erases it')),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=190)

TOOLS = ((CHANGE_LANGUAGE, change_language), (READ_SETTINGS, read_settings), (WRITE_SETTINGS, write_settings),
         (WRITE_SECRET_SETTING, write_secret_setting))
