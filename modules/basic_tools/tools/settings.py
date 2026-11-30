# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настроечные тулы (арх §7; К-1; вердикт 5; ТЗ `TZ_kernel_settings_storage_and_timers` §7). Настройки ядра и модулей
ходят через двери ядра копией-значением (`Settings`): дверь чтения отдаёт копию, тул меняет её и пишет дверью записи.

- `change_language` — копия настроек ядра, в ней — язык, запись.
- `read_settings` — копия YAML-ом: значение, подпись и подсказка на языке системы, ограничения разметки, умолчание
  и признак «изменено» у изменённого, класс применения у ядра; у секрета — только «задан / не задан», значения в
  копии нет (ядро).
- `write_settings` — изменения словарём: YAML «ключ: значение», ключ — как в ответе чтения, `null` — вернуть
  умолчание. Для полей набора есть точечные операции с исходным значением. Одно неверное изменение — отказ всего
  вызова, ничего не записано. Секрет значением — отказ с подсказкой
  (значение легло бы в ленту открытым).
- `write_secret_setting` — одно секретное поле, значение — секретный аргумент (распознаватель прячет его в ленте до
  запуска), чтения нет (решение архитектора 27.10, вариант (а)).

Ключ в ответе и в изменениях — части пути через точку; часть с точкой внутри — в двойных кавычках
(`"imports.lmstudio".enabled`), как ключ TOML."""
from collections.abc import Mapping

from kernel.config import KernelConfigError
from kernel.modules import FUNCTION_ASYNC, ModuleError, Settings, SettingsChangedError, SettingsValueError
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
CATALOG_GETTER = 'get_settings_catalog'


def _target(value):
    name = (value or '').strip()
    return None if name.casefold() == KERNEL_TARGET else name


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
    for name, fields in (node.value.items() if isinstance(node.value, dict) else ()):
        if not isinstance(fields, dict):
            continue
        for field in dict.fromkeys((*fields, *node.markup.get('template', {}))):
            path = (*node.path, name, field)
            if settings.has_secret_field(path):
                out[Settings.format_path((name, field))] = _secret_word(settings.node(path).secret_set)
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
        entry['entity_write'] = _plain(node.entity_write)
        secrets = _entity_secrets(settings, node)
        if secrets:
            entry['secrets'] = secrets
        if secrets or any(field.get('type') == 'secret' for field in node.markup.get('template', {}).values()):
            entry['bindings'] = {key: settings.secret_binding((*node.path, *Settings.parse_path(key))) for key in secrets}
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
              'settings': {Settings.format_path(node.path): entry(settings, node) for node in settings.nodes()
                           if _shown(settings, node.path)}}
    if full:
        answer['sections'] = [{'path': Settings.format_path(section.path), 'markup': _plain(section.markup)}
                              for section in settings.sections() if _shown(settings, section.path)]
        answer['header'] = _plain(settings.header)
        sources = {node.markup['catalog'] for node in settings.nodes() if node.entities
                   and isinstance(node.markup.get('catalog'), str)}
        if sources and settings.target is not None:
            answer['catalogs'] = {source: await _catalog(settings.target, source) for source in sorted(sources)}
    return state.CTX.kernel_dump_yaml_non_atomic(answer)


async def _catalog(module, source):
    ctx = state.CTX
    if ctx.kernel_module_exists_atomic(module) and any(
            item.name == CATALOG_GETTER and item.function_class == FUNCTION_ASYNC
            for item in ctx.kernel_get_module_public_functions_atomic(module)):
        try:
            rows = await ctx.kernel_call_module_function_async(module, CATALOG_GETTER, source)
            if isinstance(rows, Mapping):
                return {'rows': _plain(rows)}
        except Exception:
            # Снимок необязателен. Ошибка поставщика не закрывает окно остальных настроек.
            return {'unavailable': True}
    return {'unavailable': True}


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
    """Словарь прежнего формата или список обычных и точечных операций."""
    try:
        changes = state.CTX.kernel_load_yaml_non_atomic(text or '')
    except ValueError as error:
        return None, texts.refusal('settings_bad_changes', error=error)
    if isinstance(changes, list) and changes:
        try:
            return _parse_operations(changes), None
        except ValueError as error:
            return None, texts.refusal('settings_bad_changes', error=error)
    if not isinstance(changes, dict) or not changes:
        return None, texts.refusal('settings_bad_changes', error=type(changes).__name__)
    out = {}
    for key, value in changes.items():
        try:
            out[Settings.parse_path(str(key))] = value
        except ValueError as error:
            return None, texts.refusal('settings_bad_changes', error=error)
    return (out, {}), None


def _parse_operations(operations):
    ordinary, sparse = {}, {}
    for op in operations:
        if not isinstance(op, dict):
            raise ValueError(texts.text('settings_bad_operation'))
        if set(op) == {'key', 'value'} and isinstance(op['key'], str):
            path = Settings.parse_path(op['key'])
            destination, value = ordinary, op['value']
        elif set(op) in ({'path', 'before', 'value', 'sources'},
                         {'path', 'before', 'value', 'sources', 'bindings'}) and isinstance(op['path'], list) and op['path'] and all(
                isinstance(part, str) and part for part in op['path']):
            path = tuple(op['path'])
            bindings = op.get('bindings', {})
            if not isinstance(bindings, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in bindings.items()):
                raise ValueError(texts.text('settings_bad_operation'))
            parsed = {Settings.parse_path(k): v for k, v in bindings.items()}
            if any(len(field) != 2 for field in parsed):
                raise ValueError(texts.text('settings_bad_operation'))
            destination, value = sparse, (op['before'], op['value'], op['sources'], parsed)
        elif set(op) == {'path', 'before', 'value'} and isinstance(op['path'], list) and all(
                isinstance(part, str) and part for part in op['path']) and len(op['path']) >= 3:
            path = tuple(op['path'])
            destination, value = sparse, (op['before'], op['value'])
        else:
            raise ValueError(texts.text('settings_bad_operation'))
        if path in ordinary or path in sparse:
            raise ValueError(texts.text('settings_bad_operation'))
        destination[path] = value
    if any(path[:len(key)] == key for path in sparse for key in (*ordinary, *sparse) if path != key):
        raise ValueError(texts.text('settings_bad_operation'))
    return ordinary, sparse


def _set_entity_field(settings, path, before, value):
    root = settings.entity_root(path)
    template = settings.markup(root).get('template', {}) if root and len(path) == len(root) + 2 else {}
    spec = template.get(path[-1], {}) if isinstance(template, Mapping) else {}
    if not isinstance(spec, Mapping) or 'default' not in spec or spec.get('readonly') or settings.is_secret(path):
        raise SettingsValueError(texts.text('settings_bad_operation'), path)
    current = settings.get(path, spec['default'])
    number_types = (int, float)
    comparable = type(current) is type(before) or (type(current) in number_types and type(before) in number_types)
    if not comparable or current != before:
        raise SettingsValueError(texts.text('settings_field_conflict'), path)
    new = spec['default'] if value is None else value
    if current == new and type(current) is type(new):
        return
    rows = settings.get(root, {})
    if not isinstance(rows, dict):
        raise SettingsValueError(texts.text('settings_bad_operation'), path)
    if path[-2] in rows:
        settings.set(path, new)
    else:
        rows[path[-2]] = {path[-1]: new}
        settings.set(root, rows)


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


async def write_settings(target, changes, receipt=None):
    receipt, refusal = parse_flag('receipt', receipt, False)
    if refusal is not None:
        return refusal
    parsed, refusal = _parse_changes(changes)
    if refusal is not None:
        return refusal
    ordinary, sparse = parsed
    target = _target(target)
    for _ in range(2 if sparse and not ordinary else 1):
        try:
            settings = await state.CTX.kernel_read_settings_async(target)
            for path, value in ordinary.items():
                if value is not None and settings.is_secret(path):
                    return texts.refusal('settings_secret_value', key=Settings.format_path(path))
                if value is None:
                    settings.reset(path)
                else:
                    settings.set(path, value)
            for path, edit in sparse.items():
                if len(edit) == 4:
                    settings.set_entities(path, *edit)
                else:
                    _set_entity_field(settings, path, *edit)
            if _switches_critical_off(settings, target, ordinary):
                return texts.refusal('settings_module_critical', key='module.disabled', module=target)
            outcome = await state.CTX.kernel_write_settings_async(settings)
            if receipt and not outcome.refused:
                return state.CTX.kernel_dump_yaml_non_atomic({'written': True})
            return _outcome_text(outcome)
        except SettingsChangedError:
            continue
        except SettingsValueError as error:
            return texts.refusal('settings_bad_value', key=Settings.format_path(error.path or ()), error=error)
        except (ModuleError, KernelConfigError) as error:
            return texts.text('refused', reason=str(error))
    return texts.refusal('settings_stale')


WRITE_SETTINGS = dict(
    name='write_settings',
    description={'ru': 'Изменить настройки ядра (target = kernel) или модуля: changes — YAML «ключ: значение», ключи — '
                       'как в ответе read_settings, null — вернуть умолчание; одно неверное — не записано ничего.',
                 'en': 'Change the settings of the kernel (target = kernel) or of a module: changes is YAML «key: '
                       'value», keys as in a read_settings answer, null returns the default; one wrong — nothing is '
                       'written.'},
    arguments=(argument('target', 'kernel или имя модуля', 'kernel or a module name'),
               argument('changes', 'YAML «ключ: значение» или список операций {key, value} / {path, before, value}',
                        'YAML «key: value» or a list of field or entity operations'),
               argument('receipt', 'подтвердить запись в YAML', 'return a YAML write receipt', optional=True)),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=300)


async def write_secret_setting(target, field, value, binding=None):
    module = _target(target)
    if module is None:
        return texts.refusal('secret_kernel')
    try:
        path = Settings.parse_path(field or '')
    except ValueError:
        return texts.refusal('secret_bad_field')
    try:
        await state.CTX.kernel_set_settings_secret_async(module, path, value, expected=binding)
    except ModuleError as error:
        return texts.text('refused', reason=str(error))
    if binding is not None:
        return state.CTX.kernel_dump_yaml_non_atomic({'written': True, 'binding': binding})
    dotted = Settings.format_path(path)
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
               secret_argument('value', 'значение секрета; "" — стереть', 'the secret value; "" erases it'),
               argument('binding', 'версия привязки из read_settings', 'binding version from read_settings', optional=True)),
    required=False, external=EXTERNAL, meta=ONLY_DIRECT, default_timeout=190)

TOOLS = ((CHANGE_LANGUAGE, change_language), (READ_SETTINGS, read_settings), (WRITE_SETTINGS, write_settings),
         (WRITE_SECRET_SETTING, write_secret_setting))
