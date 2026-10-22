# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель менеджера модулей (ТЗ 1.13 §2.1): манифест `[module]`, табель, справка о модуле, дескриптор публичной
функции, отчёт загрузки, состояния, классы публичных функций, события жизненного цикла и их нагрузки.

События — смысловые, под замком (ТЗ §1 п.1): эмитятся атомарными тактами менеджера, объявляются при импорте —
менеджер событий заводит типы при своём старте (он стартует раньше менеджера модулей).
"""
import copy
import dataclasses

from kernel.events import EventPayload, SCOPE_UNDER_LOCK, declare_event_kind
from kernel.lib.validation import validate

#: Состояния записи модуля.
STATE_DISCOVERED = 'discovered'
STATE_DISABLED = 'disabled'
#: Модуль грузится: объявлено «грузится», init ещё не закончился (ТЗ 1.15ж, пакет 6.21; вердикт 5.5 а).
STATE_LOADING = 'loading'
STATE_FAILED = 'failed'
STATE_LOADED = 'loaded'
STATE_UNLOADING = 'unloading'
STATE_UNLOADED = 'unloaded'
STATES = (STATE_DISCOVERED, STATE_DISABLED, STATE_LOADING, STATE_FAILED, STATE_LOADED, STATE_UNLOADING, STATE_UNLOADED)


class _Missing:
    """Знак «функция состояния упала — результата нет» (1.15б): отличим от честного `None` («не менялось»)."""

    __slots__ = ()

    def __repr__(self):
        return 'STATE_MISSING'


STATE_MISSING = _Missing()

#: Классы публичных функций — самодекларация автора (арх 060 «Публичные функции»).
FUNCTION_ATOMIC = 'atomic'
FUNCTION_NON_ATOMIC = 'non_atomic'
FUNCTION_ASYNC = 'async'
FUNCTION_CLASSES = (FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC, FUNCTION_ASYNC)

#: Восемь обязательных функций модуля (арх 060 «Обязательные функции модуля»), все синхронные.
PROTOCOL_FUNCTIONS = ('init', 'unload', 'get_i_state', 'get_p_state', 'restore_state', 'get_tool_i_state',
                      'get_tool_p_state', 'restore_tool_state')
#: Число позиционных аргументов каждой функции протокола (060; описание захвата — второй аргумент функций состояния,
#: ТЗ 1.15е-0 §2): модуль прежней формы не грузится, а не падает на первом кадре.
PROTOCOL_ARITY = {'init': 1, 'unload': 1, 'get_i_state': 3, 'get_p_state': 5, 'restore_state': 4,
                  'get_tool_i_state': 3, 'get_tool_p_state': 5, 'restore_tool_state': 5}
#: Необязательная стадия «асинхронная подготовка к выгрузке» (арх 060; ТЗ 1.15ж, пакет 1.18): `async def` с одним
#: аргументом (контекст); есть в `main` — зовётся задачей модуля после пометки «выгружается», до остановки его
#: сущностей и `unload`, в пределах дедлайна выгрузки (модуль дописывает очереди — bootstrap: хвост вывода).
PREPARE_UNLOAD = 'prepare_unload_async'
OPTIONAL_FUNCTIONS = (PREPARE_UNLOAD,)
OPTIONAL_ARITY = {PREPARE_UNLOAD: 1}
#: Имя главного файла модуля и корень внутренних имён пакетов (ТЗ §1 п.3).
MAIN_FILE = 'main.py'
SETTINGS_FILE = 'settings.toml'
PACKAGE_ROOT = 'modules'
#: Секции `settings.toml`, которые читает ядро; модулю через контекст они не отдаются и не пишутся.
KERNEL_SECTIONS = ('module', 'tool_timeouts')
#: Приоритет по умолчанию (ТЗ §1 п.2: больше — раньше).
DEFAULT_PRIORITY = 0.0

#: События жизненного цикла (ТЗ §1 п.1).
MODULE_LOADING = declare_event_kind('module_loading_atomic', SCOPE_UNDER_LOCK, 'модуль объявлен, сейчас будет init')
MODULE_LOADED = declare_event_kind('module_loaded_atomic', SCOPE_UNDER_LOCK, 'init модуля отработал, модуль загружен')
MODULE_UNLOADING = declare_event_kind('module_unloading_atomic', SCOPE_UNDER_LOCK,
                                      'модуль выгружается: двери закрыты, сейчас остановка его сущностей и unload')
MODULE_UNLOADED = declare_event_kind('module_unloaded_atomic', SCOPE_UNDER_LOCK, 'модуль выгружен, контекст погашен')
ALL_MODULES_LOADED = declare_event_kind('all_modules_loaded_atomic', SCOPE_UNDER_LOCK,
                                        'все модули загружены (один раз после последнего init)')
SYSTEM_SHUTTING_DOWN = declare_event_kind('system_shutting_down_atomic', SCOPE_UNDER_LOCK,
                                          'система завершается (без вето): форточка для статистики и снимка на выходе')
LIFECYCLE_EVENTS = (MODULE_LOADING, MODULE_LOADED, MODULE_UNLOADING, MODULE_UNLOADED, ALL_MODULES_LOADED,
                    SYSTEM_SHUTTING_DOWN)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ModuleEventPayload(EventPayload):
    """Нагрузка событий одного модуля: имя, состояние после такта, причина (у сбоев)."""

    module: str = ''
    state: str = ''
    reason: str | None = None


#: Файл настроек изменился (ТЗ `TZ_kernel_settings_live` К3; решение архитектора 21.10): правка руками или запись
#: дверью ядра. Ядро копию модуля не подменяет — решает модуль (дверь «принял»); секцию `[tool_timeouts]` ядро
#: применяет само. Модуль `kernel` — файл `global_settings.toml` ядра. Под замком, без вето.
MODULE_SETTINGS_CHANGED = declare_event_kind('module_settings_changed_atomic', SCOPE_UNDER_LOCK,
                                             'файл настроек модуля (или ядра — модуль «kernel») изменился')


#: Имя «модуля» в событии изменения файла настроек ядра (`global_settings.toml`).
KERNEL_SETTINGS_TARGET = 'kernel'


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ModuleSettingsChangedPayload(EventPayload):
    """Новые значения файла настроек (копия без секций ядра), изменённые ключи `секция.ключ`; `validated(schema)` —
    те же значения через валидатор ядра, как у `kernel_get_module_settings_atomic(schema)`."""

    module: str = ''
    values: dict = dataclasses.field(default_factory=dict)
    changed: tuple = ()

    def validated(self, schema):
        from kernel.lib.validation import validate
        return validate(copy.deepcopy(self.values), schema, where=SETTINGS_FILE)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ModulesPayload(EventPayload):
    """Нагрузка «все модули загружены» / «система завершается»: имена загруженных в порядке загрузки, код выхода."""

    modules: tuple = ()
    exit_code: int | None = None


@dataclasses.dataclass(frozen=True)
class ModuleManifest:
    """Секция `[module]` из `settings.toml` (арх 060 «Метаданные модуля»; ТЗ §1 п.4 — правило включения)."""

    name: str | None = None
    priority: float = DEFAULT_PRIORITY
    requires_modules: list[str] = dataclasses.field(default_factory=list)
    disabled: bool = False
    hash_include: list[str] = dataclasses.field(default_factory=list)
    hash_exclude: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class ModuleTableEntry:
    """Строка табеля: две независимые оси — критичность и перечень файлов с хешами (ТЗ §1 п.5)."""

    critical: bool = False
    files: dict[str, str] | None = None


@dataclasses.dataclass(frozen=True)
class _TableShape:
    """Служебная схема табеля целиком для валидатора: имя → строка."""

    entries: dict[str, ModuleTableEntry] = dataclasses.field(default_factory=dict)


class ModulesTable:
    """Табель `modules_table.toml` — имена казённые (casefold); модуль вне табеля — некритический, без хеша."""

    __slots__ = ('_entries',)

    def __init__(self, entries=None):
        self._entries = {name.casefold(): entry for name, entry in (entries or {}).items()}

    @classmethod
    def from_raw(cls, raw):
        """Из словаря после `tomllib` (или уже готового `ModulesTable`); ошибка валидатора — `ValidationError`."""
        if isinstance(raw, ModulesTable):
            return raw
        if not isinstance(raw, dict):
            raise TypeError(f'табель — таблица «имя → строка», получено {type(raw).__name__}')
        return cls(validate({'entries': raw}, _TableShape, where='modules_table').entries)

    def entry(self, name):
        """Строка табеля модуля или умолчание (некритический, без перечня)."""
        return self._entries.get(name.casefold(), ModuleTableEntry())

    def critical_names(self):
        return tuple(sorted(name for name, entry in self._entries.items() if entry.critical))

    def names(self):
        return tuple(sorted(self._entries))


@dataclasses.dataclass(frozen=True, slots=True)
class ModuleInfo:
    """Справка о модуле наружу (frozen; арх 060 `kernel_get_module_info_atomic`); мета — отдельной дверью."""

    name: str
    path: str
    critical: bool
    hashed: bool
    unsafe: bool
    priority: float
    requires_modules: tuple
    disabled: bool
    state: str
    failure: str | None
    #: Живые вызовы публичных функций модуля на момент снимка (выгрузка ждёт нуля до дедлайна).
    active_public_calls: int


@dataclasses.dataclass(frozen=True, slots=True)
class PublicFunctionInfo:
    """Дескриптор публичной функции: модуль, имя, описание прозой, класс, словесная сигнатура, ловит ли ядро её
    ошибки (вердикт 1 открытия 1.16)."""

    module: str
    name: str
    description: str
    function_class: str
    signature: str
    catch_errors: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class LoadReport:
    """Итог двери загрузки: загруженные в порядке загрузки; не загруженные — имя → причина."""

    loaded: tuple
    failed: dict


# --- текст файла настроек (заход К-1 ТЗ 2.6; арх 060 «Двери контекста»; записка головной сессии 17.10) ---

@dataclasses.dataclass(frozen=True, slots=True)
class SettingsStamp:
    """Штамп файла настроек на момент чтения: размер и момент изменения — для `expect` («пиши, только если файл ещё
    такой»); BOM и стиль переводов строк — чтобы запись целиком сохранила вид файла. Текстовую форму `mtime:size`
    для ответа тула делает тул."""
    size: int
    modified: object
    bom: bool
    newline: str

    def same_file(self, other):
        """Тот же файл по размеру и моменту изменения (вид файла в сравнение не входит)."""
        return self.size == other.size and self.modified == other.modified


@dataclasses.dataclass(frozen=True, slots=True)
class SettingsText:
    """Ответ чтения: чьи настройки (`None` — ядра), путь, текст целиком как есть (без BOM, переводы строк — `\\n`),
    штамп, изменялся ли файл дверями ядра после старта системы (ждёт перезапуска)."""
    target: str | None
    path: str
    text: str
    stamp: SettingsStamp
    changed_since_start: bool


@dataclasses.dataclass(frozen=True, slots=True)
class SettingsWriteOutcome:
    """Исход записи целиком: штамп записанного файла; у ядра — что применено сразу (`live`), что вступит после
    перезапуска (`restart` и `fixed`), что отклонено; у модуля — изменённые ключи `секция.ключ` в `pending` (вступают
    после перезапуска), `applied` и `refused` пусты."""
    target: str | None
    stamp: SettingsStamp
    applied: tuple
    pending: tuple
    refused: tuple
