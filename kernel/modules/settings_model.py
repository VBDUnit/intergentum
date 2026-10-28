# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объект настроек `Settings` — значение-копия (ТЗ `TZ_kernel_settings_storage_and_timers` §3.2; решение архитектора
28.10: «как struct / record — ты получаешь копию, меняешь её и записываешь дверью»).

Дверь чтения собирает объект заново на каждый вызов (`build_settings`): значения — умолчания поставки, поверх них
текущий файл (`kernel.lib.settings_merge`); разметка `#@` — из умолчаний (`kernel.lib.settings_markup`). Внутри
только собственные данные: ни ссылок на структуры ядра, ни общих частей с другими копиями. Меняются только значения —
`set`, `reset`, `clear_secret` — с проверкой по разметке на месте вызова; цель, штамп, пути и разметка — только чтение.
Копия помнит, что в ней изменили (`pending_changes`), — дверь записи пишет только это. Значения секрета в объекте нет
вообще: у секрета — пустая строка и признак «задан ли».

Один класс на модуль и ядро (`target is None`): различия — в поведении дверей, не в данных (письмо gui 28.10, в. 2).
"""
import copy
import types
from collections import namedtuple

from kernel.lib.settings_markup import MarkupSyntaxError, blocks, matches_secret, scan, secret_patterns
from kernel.lib.settings_merge import merge_settings
from kernel.lib.settings_text import parse_toml
from kernel.modules.errors import ModuleSettingsError, SettingsValueError
from kernel.settings import SETTINGS_STORAGE_CHANGES, SETTINGS_STORAGE_FULL_COPY

__all__ = ('Settings', 'SettingsNode', 'SettingsSection', 'PendingChanges', 'build_settings', 'STORAGE_CHANGES',
           'STORAGE_FULL_COPY', 'STORAGE_MODES', 'KERNEL_SECTION_MODULE', 'MODULE_DISABLED_PATH')

#: Режимы хранения текущего файла (настройка ядра `settings_storage`, ТЗ §3.1); владелец значений — `kernel.settings`.
STORAGE_CHANGES = SETTINGS_STORAGE_CHANGES
STORAGE_FULL_COPY = SETTINGS_STORAGE_FULL_COPY
STORAGE_MODES = (STORAGE_CHANGES, STORAGE_FULL_COPY)
#: Паспорт модуля в его файле настроек — не настройка: меняться не может.
KERNEL_SECTION_MODULE = 'module'
#: Единственный ключ паспорта, который человек задаёт в текущих настройках: отключить модуль — его выбор, а не паспорт
#: (решение архитектора 28.10 по вопросу 1 отчёта захода).
MODULE_DISABLED_PATH = (KERNEL_SECTION_MODULE, 'disabled')

#: Что изменено в копии: значения по путям, сброшенные к умолчанию пути, стёртые секреты.
#: Изменения копии: `values` — заданные значения, `resets`, `cleared`; `origins` — значение каждого заданного пути на
#: момент чтения (для трёхстороннего слияния при `rebase`, ТЗ §10 п.3).
PendingChanges = namedtuple('PendingChanges', 'values resets cleared origins')

_MISSING = object()
_NUMBER_TYPES = ('int', 'float', 'percent', 'size', 'duration')


class SettingsNode:
    """Ключ настроек (лист или набор сущностей) — снимок на момент запроса: путь, значение, умолчание, изменён ли
    человеком (есть в текущем файле), разметка (только чтение), класс применения (у ядра), секрет."""
    __slots__ = ('path', 'value', 'default', 'changed', 'markup', 'apply_class', 'secret', 'secret_set', 'entities')

    def __init__(self, path, value, default, changed, markup, apply_class, secret, secret_set, entities):
        for name, item in (('path', path), ('value', copy.deepcopy(value)), ('default', copy.deepcopy(default)),
                           ('changed', changed), ('markup', _frozen(markup)), ('apply_class', apply_class),
                           ('secret', secret), ('secret_set', secret_set), ('entities', entities)):
            object.__setattr__(self, name, item)

    def __setattr__(self, name, value):
        raise AttributeError(f'узел настроек — снимок: поле «{name}» не меняется (меняйте копию Settings.set)')

    def __repr__(self):
        shown = '<секрет>' if self.secret else self.value
        return f'SettingsNode({".".join(map(str, self.path))}={shown!r})'


class SettingsSection:
    """Секция: путь и её разметка (свиток, вкладка, подписи)."""
    __slots__ = ('path', 'markup')

    def __init__(self, path, markup):
        object.__setattr__(self, 'path', path)
        object.__setattr__(self, 'markup', _frozen(markup))

    def __setattr__(self, name, value):
        raise AttributeError('секция настроек — снимок')


class Settings:
    """Копия настроек одной цели (`target` — имя модуля либо `None` — ядро)."""

    __slots__ = ('_target', '_stamp', '_defaults_path', '_current_path', '_changed_since_start', '_storage', '_header',
                 '_defaults', '_values', '_present', '_markup', '_sections', '_entities', '_spares', '_secret_patterns',
                 '_secrets_set', '_apply_class', '_caller', '_set', '_resets', '_cleared', '_origins')

    # --- только чтение ---

    @property
    def target(self):
        return self._target

    @property
    def stamp(self):
        """Штамп чтения (текущий файл и умолчания) — дверь записи сверяет его с диском."""
        return self._stamp

    @property
    def defaults_path(self):
        return self._defaults_path

    @property
    def current_path(self):
        """Путь текущего файла в папке настроек (файла может ещё не быть)."""
        return self._current_path

    @property
    def changed_since_start(self):
        return self._changed_since_start

    @property
    def storage(self):
        return self._storage

    @property
    def header(self):
        """Шапка файла умолчаний: `title`, `help`, `tabs`."""
        return _frozen(self._header)

    def __setattr__(self, name, value):
        if name.startswith('_') and name in Settings.__slots__:
            object.__setattr__(self, name, value)
            return
        raise AttributeError(f'настройки — копия: «{name}» не присваивается (значения меняют set / reset / clear_secret)')

    # --- значения ---

    def values(self):
        """Словарь значений — копия, как из `tomllib`; у секретов — пустая строка."""
        return copy.deepcopy(self._values)

    def get(self, path, default=_MISSING):
        path = _path(path)
        node = self._values
        for part in path:
            if not isinstance(node, dict) or part not in node:
                if default is _MISSING:
                    raise KeyError(f'настройки {_name(self._target)}: ключа «{_dotted(path)}» нет')
                return default
            node = node[part]
        return copy.deepcopy(node)

    def node(self, path):
        path = _path(path)
        value = self.get(path)
        return self._node(path, value)

    def nodes(self):
        """Листья и наборы сущностей в порядке файла; ключи «про запас» (без значения по умолчанию) — в конце."""
        out = []
        self._walk(self._values, (), out)
        for path in sorted(self._spares):
            if _lookup(self._values, path) is _MISSING:
                out.append(self._node(path, None))
        return tuple(out)

    def sections(self):
        return tuple(SettingsSection(path, markup) for path, markup in self._sections.items())

    def section_markup(self, path):
        return _frozen(self._sections.get(_path(path), {}))

    def markup(self, path):
        return _frozen(self._markup_of(_path(path)))

    def is_secret(self, path):
        """Ключ размечен секретом в умолчаниях (сам ключ, поле сущности или поле варианта)."""
        return self._is_secret(_path(path))

    def entity_root(self, path):
        """Путь набора сущностей, внутри которого лежит `path` (сам набор — тоже), либо `None`."""
        return self._entity_root(_path(path))

    def default(self, path):
        """Умолчание ключа (копия); ключа в умолчаниях нет — `KeyError`."""
        value = self._default_of(_path(path))
        if value is _MISSING:
            raise KeyError(f'настройки {_name(self._target)}: у «{_dotted(_path(path))}» нет умолчания')
        return copy.deepcopy(value)

    # --- изменения ---

    def set(self, path, value):
        """Задать значение (проверка по разметке — всегда); то же значение, что уже в копии, — не изменение: до двери
        записи такая копия не доходит (ТЗ `TZ_kernel_settings_storage_and_timers` §10 п.2)."""
        path = _path(path)
        self.check_value(path, value)
        before = _lookup(self._values, path)
        if before == value:
            return
        if path not in self._origins:
            self._origins[path] = None if before is _MISSING else copy.deepcopy(before)
        _assign(self._values, path, copy.deepcopy(value))
        self._set[path] = copy.deepcopy(value)
        self._resets.discard(path)

    def reset(self, path):
        """Вернуть умолчание: в режиме «только изменённое» ключ уходит из текущего файла."""
        path = _path(path)
        self._writable(path)
        default = self._default_of(path)
        if default is _MISSING:
            raise SettingsValueError(f'настройки {_name(self._target)}: у «{_dotted(path)}» нет умолчания', path)
        _assign(self._values, path, copy.deepcopy(default))
        self._set.pop(path, None)
        self._resets.add(path)

    def clear_secret(self, path):
        path = _path(path)
        if not self._is_secret(path):
            raise SettingsValueError(f'настройки {_name(self._target)}: «{_dotted(path)}» не секрет', path)
        self._writable(path)
        self._cleared.add(path)

    def pending_changes(self):
        return PendingChanges(copy.deepcopy(self._set), frozenset(self._resets), frozenset(self._cleared),
                              copy.deepcopy(self._origins))

    def copy(self):
        twin = object.__new__(Settings)
        for name in Settings.__slots__:
            object.__setattr__(twin, name, copy.deepcopy(getattr(self, name)) if not callable(getattr(self, name))
                               else getattr(self, name))
        return twin

    # --- проверка ---

    def check_value(self, path, value):
        """Значение `value` годится ключу `path` по разметке умолчаний — иначе `SettingsValueError` с причиной."""
        path = _path(path)
        self._writable(path)
        where = f'настройки {_name(self._target)}: «{_dotted(path)}»'
        entity_root = self._entity_root(path)
        if entity_root is not None:
            self._check_entities(entity_root, path, value, where)
            return
        if self._is_secret(path):
            raise SettingsValueError(f'{where} — секрет: значение задаётся только дверью секретного поля, стереть — '
                                     f'clear_secret', path)
        if self._target is not None and path == MODULE_DISABLED_PATH:
            if not isinstance(value, bool):
                raise SettingsValueError(f'{where}: отключение модуля — булево', path)
            return
        default = self._default_of(path)
        if default is _MISSING and path in self._spares:
            if not isinstance(value, (str, int, float, bool, list, tuple)):
                raise SettingsValueError(f'{where}: значение — строка, число, булево или массив', path)
            return
        if default is _MISSING:
            raise SettingsValueError(f'{where}: такого ключа в настройках нет', path)
        _check_scalar(where, path, default, value, self._markup_of(path))

    def _writable(self, path):
        if not path:
            raise SettingsValueError(f'настройки {_name(self._target)}: путь ключа пуст', path)
        if self._target is not None and path[0] == KERNEL_SECTION_MODULE and path != MODULE_DISABLED_PATH:
            raise SettingsValueError(f'настройки {_name(self._target)}: секция [module] — паспорт модуля, не настройка '
                                     f'(человеку доступен только [module].disabled)', path)
        markup = self._markup_of(path)
        if markup.get('readonly') is True and self._caller != self._target:
            raise SettingsValueError(f'настройки {_name(self._target)}: «{_dotted(path)}» только для чтения — его пишет '
                                     f'сам модуль', path)

    def _check_entities(self, root, path, value, where):
        template = self._markup_of(root).get('template')
        template = template if isinstance(template, dict) else None
        rest = path[len(root):]
        if not rest:
            items = value.items() if isinstance(value, dict) else None
            if items is None:
                raise SettingsValueError(f'{where} — набор сущностей: значение — таблица «имя → поля»', path)
            for name, fields in items:
                if not isinstance(fields, dict):
                    raise SettingsValueError(f'{where}: сущность «{name}» — таблица полей', path)
                for field, item in fields.items():
                    self._check_entity_field(template, root + (name, field), field, item, where)
            return
        if len(rest) != 2:
            raise SettingsValueError(f'{where}: поле сущности — путь «набор.имя.поле»', path)
        current = self.get(root, {})
        if not isinstance(current, dict) or rest[0] not in current:
            raise SettingsValueError(f'{where}: сущности «{rest[0]}» нет — новую сущность задают набором целиком', path)
        self._check_entity_field(template, path, rest[1], value, where)

    def _check_entity_field(self, template, path, field, value, where):
        spec = template.get(field) if template is not None else {}
        if template is not None and not isinstance(spec, dict):
            raise SettingsValueError(f'{where}: поля «{field}» нет в шаблоне сущности', path)
        spec = spec or {}
        if spec.get('type') == 'secret':
            if value not in ('', None):
                raise SettingsValueError(f'{where}: поле «{field}» — секрет, значением не задаётся', path)
            return
        if 'default' in spec:
            _check_scalar(f'{where}, поле «{field}»', path, spec['default'], value, spec)

    # --- внутреннее ---

    def _node(self, path, value):
        root = self._entity_root(path)
        entities = root == path
        secret = self._is_secret(path)
        default = self._default_of(path)
        return SettingsNode(path, '' if secret else value, None if default is _MISSING else default,
                            self._is_present(path), self._markup_of(path),
                            self._apply_class(_dotted(path)) if self._apply_class is not None else None,
                            secret, secret and tuple(str(part) for part in path) in self._secrets_set, entities)

    def _walk(self, tree, path, out):
        for key, value in tree.items():
            here = path + (key,)
            if here in self._entities or not isinstance(value, dict):
                out.append(self._node(here, value))
            else:
                self._walk(value, here, out)

    def _markup_of(self, path):
        return self._markup.get(path, {})

    def _default_of(self, path):
        return _lookup(self._defaults, path)

    def _is_present(self, path):
        node = self._present
        for part in path:
            if not isinstance(node, dict) or part not in node:
                return False
            node = node[part]
        return True

    def _entity_root(self, path):
        for length in range(len(path), 0, -1):
            if path[:length] in self._entities:
                return path[:length]
        return None

    def _is_secret(self, path):
        return matches_secret(path, self._secret_patterns)


def build_settings(*, target, defaults_text, current_values, storage, defaults_path, current_path, stamp,
                   changed_since_start, secrets_set=frozenset(), apply_class=None, caller=None):
    """Собрать копию: умолчания (текст с разметкой) + текущие значения (разобранный текущий файл, `{}` — файла нет).
    `secrets_set` — пути секретов (части строками), у которых значение задано; `apply_class(имя)` — класс применения ключа ядра;
    `caller` — кто читает (поле «только для чтения» пишет только сам модуль). Вернуть `(Settings, MergeResult)`."""
    if storage not in STORAGE_MODES:
        raise ModuleSettingsError(f'режим хранения настроек — {", ".join(STORAGE_MODES)}, получено {storage!r}')
    defaults, failure = parse_toml(defaults_text)
    if failure is not None:
        raise ModuleSettingsError(f'умолчания настроек «{defaults_path}» не TOML: строка {failure[1]}: {failure[0]}')
    try:
        block_list = blocks(scan(defaults_text))
    except MarkupSyntaxError as error:
        raise ModuleSettingsError(f'умолчания настроек «{defaults_path}» не разбираются: {error}') from None
    header, markup, sections, entities, spares = {}, {}, {}, set(), set()
    for block in block_list:
        if block.error:
            continue
        data = dict(block.data)
        if block.kind == 'header':
            header = data
        elif block.kind == 'section':
            sections[block.path] = data
            markup[block.path] = data
        elif block.kind in ('key', 'spare'):
            markup[block.path] = data
            if block.kind == 'spare' and data.get('type') != 'entities':
                spares.add(block.path)
        if data.get('type') == 'entities' and block.kind in ('key', 'section', 'spare'):
            base = block.path
            if base and isinstance(base[-1], int):
                base = base[:-1]
            entities.add(base)
    patterns = secret_patterns(block_list)
    # Ключ «про запас» умолчания не имеет: значение из текущего файла принимается как есть (как набор сущностей); так же —
    # отключение модуля человеком (в умолчаниях ключа может не быть).
    accepted = entities | spares | ({MODULE_DISABLED_PATH} if target is not None else set())
    result = merge_settings(defaults, current_values, accepted, report_missing=storage == STORAGE_FULL_COPY)
    values = result.values
    for path in _secret_paths(values, patterns):
        _assign(values, path, '')
    settings = object.__new__(Settings)
    for name, item in (('_target', target), ('_stamp', stamp), ('_defaults_path', defaults_path),
                       ('_current_path', current_path), ('_changed_since_start', changed_since_start),
                       ('_storage', storage), ('_header', header), ('_defaults', defaults), ('_values', values),
                       ('_present', copy.deepcopy(current_values)), ('_markup', markup), ('_sections', sections),
                       ('_entities', frozenset(entities)), ('_spares', frozenset(spares)),
                       ('_secret_patterns', frozenset(patterns)),
                       ('_secrets_set', frozenset(secrets_set)), ('_apply_class', apply_class), ('_caller', caller),
                       ('_set', {}), ('_resets', set()), ('_cleared', set()), ('_origins', {})):
        object.__setattr__(settings, name, item)
    return settings, result


# --- проверка значения по разметке ---

def _check_scalar(where, path, default, value, markup):
    kind = markup.get('type')
    if not _fits(default, value):
        raise SettingsValueError(f'{where}: тип {type(value).__name__}, ожидается {type(default).__name__}', path)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and (kind in _NUMBER_TYPES or kind is None):
        low, high = markup.get('min'), markup.get('max')
        if isinstance(low, (int, float)) and value < low:
            raise SettingsValueError(f'{where}: {value} меньше минимума {low}', path)
        if isinstance(high, (int, float)) and value > high:
            raise SettingsValueError(f'{where}: {value} больше максимума {high}', path)
    allowed = markup.get('values')
    if isinstance(allowed, list) and kind in ('enum', 'variant', None) and isinstance(value, str) and allowed \
            and value not in allowed:
        raise SettingsValueError(f'{where}: «{value}» — не из вариантов {allowed}', path)
    if isinstance(value, str):
        limit = markup.get('max_len')
        if isinstance(limit, int) and len(value) > limit:
            raise SettingsValueError(f'{where}: длиннее {limit} символов', path)
    if isinstance(value, (list, tuple)):
        low, high = markup.get('min_items'), markup.get('max_items')
        if isinstance(low, int) and len(value) < low:
            raise SettingsValueError(f'{where}: элементов меньше {low}', path)
        if isinstance(high, int) and len(value) > high:
            raise SettingsValueError(f'{where}: элементов больше {high}', path)
        if markup.get('unique') is True and len(set(map(repr, value))) != len(value):
            raise SettingsValueError(f'{where}: элементы повторяются', path)


def _fits(default, value):
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float))
    if isinstance(default, int):
        return isinstance(value, int)
    if isinstance(default, (list, tuple)):
        return isinstance(value, (list, tuple))
    if isinstance(default, dict):
        return isinstance(value, dict)
    return type(value) is type(default)


# --- пути ---

def _path(path):
    if isinstance(path, str):
        return tuple(path.split('.')) if path else ()
    if isinstance(path, (tuple, list)) and all(isinstance(part, (str, int)) for part in path):
        return tuple(path)
    raise TypeError(f'путь ключа настроек — кортеж частей или строка через точку, получено {path!r}')


def _dotted(path):
    return '.'.join(str(part) for part in path)


def _name(target):
    return 'ядра' if target is None else f'модуля «{target}»'


def _lookup(tree, path):
    """Значение по пути в дереве словарей либо `_MISSING` (у `get` этот же маркер — «умолчания вызывающий не дал»,
    поэтому «нет ключа» внутри объекта ищется здесь, не через `get`)."""
    node = tree
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _assign(tree, path, value):
    node = tree
    for part in path[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[path[-1]] = value


def _secret_paths(tree, patterns, path=()):
    if not patterns:
        return []
    out = []
    for key, value in tree.items():
        here = path + (key,)
        if isinstance(value, dict):
            out.extend(_secret_paths(value, patterns, here))
        elif isinstance(value, str) and matches_secret(here, patterns):
            out.append(here)
    return out


def _frozen(value):
    """Только чтение снаружи: словари — прокси без записи (вложенные тоже), списки — кортежи."""
    if isinstance(value, dict):
        return types.MappingProxyType({key: _frozen(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_frozen(item) for item in value)
    return value

