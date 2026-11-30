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
from kernel.lib.settings_path import dotted_key, split_key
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
PendingChanges = namedtuple('PendingChanges', 'values resets cleared origins sources')

_MISSING = object()
_NUMBER_TYPES = ('int', 'float', 'percent', 'size', 'duration')


class SettingsNode:
    """Ключ настроек (лист или набор сущностей) — снимок на момент запроса: путь, значение, умолчание, изменён ли
    человеком (есть в текущем файле), разметка (только чтение), класс применения (у ядра), секрет."""
    __slots__ = ('path', 'value', 'default', 'changed', 'markup', 'apply_class', 'secret', 'secret_set', 'entities',
                 'entity_write')

    def __init__(self, path, value, default, changed, markup, apply_class, secret, secret_set, entity_write):
        for name, item in (('path', path), ('value', copy.deepcopy(value)), ('default', copy.deepcopy(default)),
                           ('changed', changed), ('markup', _frozen(markup)), ('apply_class', apply_class),
                           ('secret', secret), ('secret_set', secret_set), ('entities', entity_write is not None),
                           ('entity_write', _frozen(entity_write))):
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

    # Строковая запись пути для команд, событий и полей форм.
    format_path = staticmethod(dotted_key)
    parse_path = staticmethod(split_key)

    __slots__ = ('_target', '_stamp', '_defaults_path', '_current_path', '_changed_since_start', '_storage', '_header',
                 '_defaults', '_values', '_present', '_markup', '_sections', '_entities', '_spares', '_secret_patterns',
                 '_secrets_set', '_bindings', '_apply_class', '_caller', '_set', '_resets', '_cleared', '_origins', '_sources')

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
        if self.has_secret_field(path):
            return self._node(path, '')
        return self._node(path, self.get(path))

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

    def has_secret_field(self, path):
        """Секрет существует у сохранённой сущности и при отсутствии пустого поля в TOML."""
        path = _path(path)
        if not self._is_secret(path):
            return False
        if _lookup(self._values, path) is not _MISSING:
            return True
        root = self._entity_root(path)
        if root is None or len(path) != len(root) + 2:
            return False
        spec = (self._entity_template(root) or {}).get(path[-1], {})
        return spec.get('type') == 'secret' and isinstance(_lookup(self._values, path[:-1]), dict)

    def secret_binding(self, path):
        """Версия привязки без значения секрета для условной записи и использования."""
        return self._bindings.get(_path(path), 'initial')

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

    def set_entities(self, path, before, value, sources, bindings=None):
        """Сохранить именованные строки, указав исходное имя изменивших привязку строк (None — новая)."""
        path = _path(path)
        if self.entity_root(path) != path or not all(isinstance(item, dict) for item in (before, value, sources)):
            raise SettingsValueError('ожидался именованный набор сущностей', path)
        current = self.get(path, {})
        touched = {name for name in set(before) | set(value)
                   if not _unchanged(before.get(name, _MISSING), value.get(name, _MISSING))}
        touched.update(sources)
        if any(not isinstance(name, str) or not name or name not in value or
               (source is not None and (not isinstance(source, str) or source not in before))
               for name, source in sources.items()):
            raise SettingsValueError('неверное исходное имя сущности', path)
        used = [sources.get(name, name) for name in value if sources.get(name, name) is not None]
        if len(used) != len(set(used)):
            raise SettingsValueError('переименование использует одну сущность дважды', path)
        for name, source in sources.items():
            if source is not None and name != source and name in before and name not in used:
                raise SettingsValueError(f'имя «{name}» уже занято другой сущностью', path)
        touched.update(source for source in sources.values() if source is not None)
        if any(not _unchanged(current.get(name, _MISSING), before.get(name, _MISSING)) for name in touched):
            raise SettingsValueError('сущность изменилась с момента чтения; обновите настройки', path)
        if bindings and any(self.secret_binding((*path, *field)) != version for field, version in bindings.items()
                            if field[0] in touched):
            raise SettingsValueError('привязка сущности изменилась; обновите настройки', path)
        merged = dict(current)
        for name in touched:
            if name in value:
                merged[name] = value[name]
            else:
                merged.pop(name, None)
        self.set(path, merged)
        if sources:
            self._origins.setdefault(path, copy.deepcopy(current))
            self._set[path] = copy.deepcopy(merged)
            self._sources[path] = dict(sources)

    def entity_secret_fields(self, root, name, row):
        """Секретные поля сохранённой строки, включая пустые поля из шаблона."""
        template = self._entity_template(root) or {}
        return {key: template.get(key, {}) for key in row.keys() | template.keys()
                if self.is_secret((*root, name, key))}

    def reset(self, path):
        """Вернуть умолчание: в режиме «только изменённое» ключ уходит из текущего файла."""
        path = _path(path)
        self._writable(path)
        root = self._entity_root(path)
        if root is not None and root != path:
            self._check_entities(root, path, _MISSING, f'настройки {_name(self._target)}: «{_dotted(path)}»')
        default = self._default_of(path)
        if default is _MISSING:
            raise SettingsValueError(f'настройки {_name(self._target)}: у «{_dotted(path)}» нет умолчания', path)
        _assign(self._values, path, copy.deepcopy(default))
        self._set.pop(path, None)
        self._sources.pop(path, None)
        self._resets.add(path)

    def check_secret_write(self, path):
        path = _path(path)
        if not self.has_secret_field(path):
            raise SettingsValueError(f'настройки {_name(self._target)}: поля «{_dotted(path)}» нет в настройках '
                                     'либо оно не размечено секретом (#@ type = "secret")', path)
        self._writable(path)
        root = self._entity_root(path)
        if root is not None:
            self._check_entities(root, path, '', f'настройки {_name(self._target)}: «{_dotted(path)}»')

    def clear_secret(self, path):
        path = _path(path)
        self.check_secret_write(path)
        self._cleared.add(path)

    def pending_changes(self):
        return PendingChanges(copy.deepcopy(self._set), frozenset(self._resets), frozenset(self._cleared),
                              copy.deepcopy(self._origins), copy.deepcopy(self._sources))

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

    def _entity_template(self, root):
        return self._markup_of(root).get('template')

    def _entity_writable(self, root):
        value = _lookup(self._values, root)
        writable = (isinstance(value, dict) or
                    (value is _MISSING and not isinstance(self._markup_of(root).get('default'), list)))
        return writable and (self._caller == self._target or self._markup_of(root).get('readonly') is not True)

    def _entity_write(self, root):
        template = self._entity_template(root)
        writable = self._entity_writable(root)
        readonly = {}
        if self._caller != self._target:
            for path, markup in self._markup.items():
                if path[:-2] == root and markup.get('readonly') is True:
                    readonly.setdefault(path[-2], []).append(path[-1])
        return {'writable': writable, 'other_fields': writable and template is None,
                'fields': {field: writable and self._entity_field_writable(spec) for field, spec in
                           (template or {}).items()}, 'readonly': readonly}

    def _entity_field_writable(self, spec):
        return isinstance(spec, dict) and (spec.get('readonly') is not True or self._caller == self._target)

    def _check_entities(self, root, path, value, where):
        self._writable(root)
        template = self._entity_template(root)
        current = self.get(root, {})
        if not self._entity_writable(root):
            raise SettingsValueError(f'{where}: этот набор сущностей доступен только для чтения', path)
        rest = path[len(root):]
        if not rest:
            if not isinstance(value, dict):
                raise SettingsValueError(f'{where} — набор сущностей: значение — таблица «имя → поля»', path)
            if self._markup_of(root).get('name_casefold') is True:
                names = {}
                for name in value:
                    if not isinstance(name, str) or not name.strip():
                        raise SettingsValueError(f'{where}: имя сущности — непустая строка', path)
                    folded = name.casefold()
                    if folded in names:
                        raise SettingsValueError(f'{where}: имена «{names[folded]}» и «{name}» совпадают '
                                                 f'без учёта регистра', path)
                    names[folded] = name
            for name, fields in value.items():
                if not isinstance(fields, dict):
                    raise SettingsValueError(f'{where}: сущность «{name}» — таблица полей', path)
                before = current.get(name)
                before = before if isinstance(before, dict) else {}
                for field, item in fields.items():
                    if field not in before or not _unchanged(before[field], item):
                        self._check_entity_field(template, root + (name, field), field, item, where)
                for field in before.keys() - fields.keys():
                    self._check_entity_field(template, root + (name, field), field, _MISSING, where)
            return
        if len(rest) != 2:
            raise SettingsValueError(f'{where}: поле сущности — путь «набор.имя.поле»', path)
        if rest[0] not in current:
            raise SettingsValueError(f'{where}: сущности «{rest[0]}» нет — новую сущность задают набором целиком', path)
        self._check_entity_field(template, path, rest[1], value, where)

    def _check_entity_field(self, template, path, field, value, where):
        self._writable(path)
        spec = template.get(field) if template is not None else {}
        if template is not None and not isinstance(spec, dict):
            raise SettingsValueError(f'{where}: поля «{field}» нет в шаблоне сущности', path)
        if not self._entity_field_writable(spec):
            raise SettingsValueError(f'{where}: поле «{field}» только для чтения — его пишет сам модуль', path)
        if value is _MISSING:
            return
        if spec.get('type') == 'secret' or self._is_secret(path):
            if value not in ('', None):
                raise SettingsValueError(f'{where}: поле «{field}» — секрет, значением не задаётся', path)
            return
        if 'default' in spec:
            _check_scalar(f'{where}, поле «{field}»', path, spec['default'], value, spec)
        elif spec.get('type') == 'int':
            _check_scalar(f'{where}, поле «{field}»', path, 0, value, spec)

    # --- внутреннее ---

    def _node(self, path, value):
        root = self._entity_root(path)
        entities = root == path
        secret = self._is_secret(path)
        default = self._default_of(path)
        if entities:
            value = self._entity_for_read(path, value)
            default = self._entity_for_read(path, default)
        return SettingsNode(path, '' if secret else value, None if default is _MISSING else default,
                            self._is_present(path), self._markup_of(path),
                            self._apply_class(_dotted(path)) if self._apply_class is not None else None,
                            secret, secret and tuple(str(part) for part in path) in self._secrets_set,
                            self._entity_write(path) if entities else None)

    def _entity_for_read(self, path, value):
        def row(name, fields):
            return ({key: '' if self._is_secret((*path, name, key)) else item for key, item in fields.items()}
                    if isinstance(fields, dict) else fields)

        if isinstance(value, dict):
            return {name: row(name, fields) for name, fields in value.items()}
        if isinstance(value, list):
            return [row(index, fields) for index, fields in enumerate(value)]
        return value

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
                   changed_since_start, secrets_set=frozenset(), bindings=None, apply_class=None, caller=None):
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
            if base != block.path:
                markup[base] = data
    _check_shipped_entities(defaults, markup, entities, defaults_path)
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
                       ('_secrets_set', frozenset(secrets_set)), ('_bindings', bindings or {}), ('_apply_class', apply_class), ('_caller', caller),
                       ('_set', {}), ('_resets', set()), ('_cleared', set()), ('_origins', {}), ('_sources', {})):
        object.__setattr__(settings, name, item)
    return settings, result


def _check_shipped_entities(defaults, markup, entities, defaults_path):
    for root in sorted(entities):
        template = markup[root].get('template')
        where = f'умолчания настроек «{defaults_path}»: «{_dotted(root)}»'
        if template is not None and (not isinstance(template, dict) or
                                     not all(isinstance(spec, dict) for spec in template.values())):
            raise ModuleSettingsError(f'{where}: шаблон — таблица описаний полей сущности')
        rows = _lookup(defaults, root)
        if rows is _MISSING:
            continue
        if not isinstance(rows, (dict, list)):
            raise ModuleSettingsError(f'{where}: набор сущностей — таблица или массив таблиц')
        for name, fields in (rows.items() if isinstance(rows, dict) else enumerate(rows)):
            if not isinstance(fields, dict):
                raise ModuleSettingsError(f'{where}: сущность «{name}» — таблица полей')
            if template is not None:
                missing = fields.keys() - template.keys()
                if missing:
                    paths = ', '.join(_dotted(root + (name, field)) for field in sorted(missing))
                    raise ModuleSettingsError(f'{where}: в шаблоне отсутствуют поля {paths}')


def _unchanged(before, after):
    if isinstance(before, dict) and isinstance(after, dict):
        return before.keys() == after.keys() and all(_unchanged(before[key], after[key]) for key in before)
    if isinstance(before, (list, tuple)) and isinstance(after, (list, tuple)):
        return len(before) == len(after) and all(_unchanged(a, b) for a, b in zip(before, after))
    return _fits(before, after) and before == after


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

