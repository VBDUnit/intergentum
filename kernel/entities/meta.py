# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Meta` — дополнительная информация сущностей (концепт 010 «Дополнительная информация»; арх 011; навык §5).

Один класс на всю систему поверх `ConcurrentDict` слоя 006 (профиль «пишут и читают равноправно»): разбор
префиксов областей, фильтрация по идентичности вызывающего, Interlocked-операции, скоупы ключей. Разделение
ответственности (вердикт архитектора по F-02 ревизии 1.1–1.10): потокобезопасная работа с ключами и значениями —
дело словаря слоя (его Interlocked-методы и многоключевые мутации), области видимости, владение и скоупы — дело
меты, а что значат конкретные ключи и значения — дело того, кто метой пользуется. Хранилище наружу не отдаётся,
к его внутренностям мета не прикасается.

Раскладка хранилища (вердикт архитектора по вопросу 1 второго ревью, R-02): ключ — `(область, пространство, имя)`,
где пространство — владелец только у локальных ключей (его собственная кухня: одно имя у разных модулей — разные
ключи), у глобальных и полулокальных — `None`; значение — запись `MetaRecord(владелец, значение)`. Политика доступа
— область ключа плюс владелец из записи: глобальный пишут все (владельца нет), локальный видит только владелец,
полулокальный читают все, пишет владелец. Поэтому инвариант «одно полулокальное имя — один владелец» держится
одним захватом замка словаря: запись существует — владелец сверяется под тем же замком, записи нет — пишущий
становится владельцем; ни индекса имён, ни арбитра, ни окна между двумя захватами. Полное имя `*module/key` /
`module/key` / `key` — ПРЕДСТАВЛЕНИЕ ключа (`MetaKey.full`) для снимков, документов и диагностики, не ключ
хранилища. Префикс в нём клеит ядро из идентичности вызывающего (`ActionContext`: имя модуля на вершине стека либо
`kernel`) — строку `другой/ключ` модуль физически не пишет: `/` и `*` вне алфавита имён, значит подделка
отвергается на разборе имени.

Замок меты — самый внутренний уровень иерархии (`LEVEL_META`): под ним ничего не берётся и наружу ничего не
зовётся. Дверь носителя (ТЗ 1.15и, пакет В; вердикт архитектора «для любого словаря есть событие ядра»): мета
рождается только с дверью своего носителя (`DOOR_ACTIVITY`, `DOOR_MESSAGE`, `DOOR_CHUNK`, `DOOR_MODULE`; словарь-
значение вне сущностей объявляет себя `DOOR_DETACHED` — без события), и любое изменение идёт через неё в атомарную
операцию ядра носителя: замок ядра → событие «перед» (вето) → мутация под замком меты со сбором «было → стало»
(`MetaChange`) → замок меты отпущен → событие «после» с этим описанием, всё ещё под замком ядра. Порядок захвата
«ядро снаружи, мета внутри» соблюдён по построению, а событие рождается не под замком меты: обработчик вправе брать
замки лент, пока соседний поток читает мету под замком ленты. Маршрут двери в ядро ставит подсистема-владелец
носителя при старте (`set_meta_route`); в процессе без ядра (воркер пула) маршрута нет — мутация применяется сразу.
Наполнение свежего словаря рождающейся сущности (`initialize_raw`: распаковка, копия чанка) — инициализация, не
изменение: без замка ядра и без события.

`Value` — замкнутый набор (арх 011 §1): `int`, `float`, `bool`, `str`, `None`, `Decimal`, `Fraction`,
`datetime`, `timedelta`, `list`, `tuple`, `set`, `dict`; `bytes` отсутствует намеренно — байты живут в блоке.
Ключи верхнего уровня — только `str`; ключи вложенных словарей — `int`, `str`, `bool` и кортежи из них.
Циклы отвергаются здесь (иначе бесконечная рекурсия проверки); лимиты глубины и длины строк принуждает
сериализация (078), не мета.
"""
import collections
import dataclasses
import datetime
import decimal
import fractions
import numbers

from kernel import system_acts
from kernel.action_context import KERNEL_IDENTITY, current_identity, in_kernel_frame
from kernel.entities import epoch as world_epoch
from sync.atomic import coerce_to_int
from sync.base import LEVEL_META
from sync.collections_concurrent import ConcurrentDict
from kernel.entities.base import MutableObjectWithSubscribers

AREA_GLOBAL = 'global'
AREA_LOCAL = 'local'
AREA_SEMILOCAL = 'semilocal'
AREAS = (AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL)

#: Виды носителей меты — для записей изменений меты в кадре снимка (1.15б): у активности, сообщения и чанка носитель
#: — контейнер меты (`container()`), у модуля контейнера нет — носитель задаётся при рождении (`carrier=`).
CARRIER_ACTIVITY = 'activity'
CARRIER_MESSAGE = 'message'
CARRIER_CHUNK = 'chunk'
CARRIER_MODULE = 'module'
CARRIERS = (CARRIER_ACTIVITY, CARRIER_MESSAGE, CARRIER_CHUNK, CARRIER_MODULE)

#: Владелец, когда в контексте действия нет модуля: само ядро (его ключи — служебные, как `simple_category`).
#: Алфавит имён ключей (арх 011 §2): латиница, цифры и `_.,;-+!^%&()[]{}#`; `/` и `*` — служебные, вне алфавита.
KEY_ALPHABET = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.,;-+!^%&()[]{}#')
#: Скаляры замкнутого набора `Value`.
SCALAR_TYPES = (bool, int, float, str, type(None), decimal.Decimal, fractions.Fraction, datetime.datetime,
                datetime.timedelta)
#: Ключи вложенных словарей: `int`, `str`, `bool` и кортежи из них.
NESTED_KEY_TYPES = (bool, int, str)

#: Операции мутации (данные, не callable: атомарная операция ядра исполняет их по имени).
OP_SET = 'set'
OP_SET_MANY = 'set_many'
OP_DELETE = 'delete'
OP_TRY_DELETE = 'try_delete'
OP_ADD = 'add'
OP_EXCHANGE = 'exchange'
OP_COMPARE_EXCHANGE = 'compare_exchange'
OP_SCOPE_ENTER = 'scope_enter'
OP_SCOPE_EXIT = 'scope_exit'
OP_REPLACE_OWN = 'replace_own'
OP_CLEAN = 'clean'
#: Записи с владельцами как в записи — сырая дверь ядра (`restore_pairs_raw`): снимок, накат хвоста.
OP_RESTORE = 'restore'
OP_COPY = 'copy'
MERGE_OVERWRITE = 'merge_overwrite'
MERGE_KEEP = 'merge_keep'
MERGE_STRICT = 'merge_strict'
OPERATIONS = frozenset((OP_SET, OP_SET_MANY, OP_DELETE, OP_TRY_DELETE, OP_ADD, OP_EXCHANGE, OP_COMPARE_EXCHANGE,
                        OP_SCOPE_ENTER, OP_SCOPE_EXIT, OP_REPLACE_OWN, OP_CLEAN, OP_RESTORE, OP_COPY))

#: Одно изменение ключа в событии «после»: область, имя, владелец записи (новой при записи, прежней при удалении; у
#: глобальных `None`), было ли и прежнее значение, осталось ли и новое (`keep=False` — удаление). Значения — как их
#: видит модуль (без записей скоупов: ключ только со скоупами — «нет»); `raw` — `None`, если сырое значение то же,
#: иначе `(found, old, keep, new)` хранилища — для журнала снимков (ядро), не для модулей.
MetaChange = collections.namedtuple('MetaChange', 'area name owner found old keep new raw', defaults=(None,))

#: Метка записи скоупа внутри значения ключа (арх 011 §4; решение архитектора 28.10): по ней мета узнаёт запись,
#: а не по форме «словарь в списке» — список словарей модуля остаётся обычным значением. Словарь с этим ключом модуль
#: записать не может (`validate_value`): записи рождает только вход в скоуп, ввозят — сырые двери ядра (снимки).
SCOPE_MARK = 'kernel.scope'


class MetaDoor:
    """Дверь носителя меты: куда уходит каждое изменение словаря. Вид — носитель (`CARRIER_*`); у словаря-значения
    вне сущностей вида нет (`DOOR_DETACHED`: без события — объявлено при рождении, а не забыто)."""

    __slots__ = ('kind',)

    def __init__(self, kind):
        self.kind = kind

    def apply(self, meta, mutation):
        _require_kernel_frame('MetaDoor.apply')
        return self._dispatch(meta, mutation)

    def _dispatch(self, meta, mutation):
        route = _routes.get(self.kind) if self.kind is not None else None
        if route is None:
            return meta._apply(mutation, None)
        return route(meta, mutation)

    def __repr__(self):
        return f'MetaDoor({self.kind})'


DOOR_ACTIVITY = MetaDoor(CARRIER_ACTIVITY)
DOOR_MESSAGE = MetaDoor(CARRIER_MESSAGE)
DOOR_CHUNK = MetaDoor(CARRIER_CHUNK)
DOOR_MODULE = MetaDoor(CARRIER_MODULE)
DOOR_DETACHED = MetaDoor(None)
DOORS = (DOOR_ACTIVITY, DOOR_MESSAGE, DOOR_CHUNK, DOOR_MODULE, DOOR_DETACHED)
#: Маршруты дверей в ядро по виду носителя: `route(meta, mutation)` — атомарная операция носителя. Ставит и снимает
#: подсистема-владелец при старте и остановке (один процесс — одно ядро); читаются без замка (замена значения целиком).
_routes = {}


class MetaError(ValueError):
    """Общий предок ошибок меты."""


class MetaValueError(MetaError, TypeError):
    """Значение вне замкнутого набора `Value` (в том числе `bytes`), недопустимый ключ вложенного словаря, цикл."""


class MetaKeyError(MetaError, KeyError):
    """Имя ключа вне алфавита, подделка префикса области, отсутствующий или невидимый ключ."""

    def __str__(self):
        return self.args[0] if self.args else ''


class MetaAccessError(MetaError, PermissionError):
    """Запись в чужой полулокальный или локальный ключ (правило владения — без исключений, арх 011 §3)."""


class MetaScopeHeldError(MetaError):
    """Запись значения целиком (`set`, `delete`, `exchange`, …) по ключу, который держат живые скоупы (решение
    архитектора 28.10): переписать — значит стереть чужие записи посреди их скоупов; число меняется через `add`."""


def _require_kernel_frame(door):
    if not in_kernel_frame():
        raise MetaAccessError(f'сырая дверь меты «{door}» — только под кадром ядра: модуль пишет мету своими '
                              f'методами (set, set_many, …), владелец берётся из контекста действия; вызывающий — '
                              f'«{current_identity()}»')


def validate_value(value, _seen=None, *, scopes=False, _memo=None):
    """Проверить значение на замкнутый набор `Value`; при переданном кеше одновременно отделить контейнеры. Циклы и `bytes` — `MetaValueError`. Словарь с
    меткой записи скоупа — только сырым дверям ядра (`scopes=True`): модуль запись скоупа не подделает."""
    if isinstance(value, SCALAR_TYPES):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise MetaValueError('bytes в мете отсутствует намеренно: байты живут в блоке байт (арх 011 §1)')
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        seen = _seen if _seen is not None else set()
        marker = id(value)
        if marker in seen:
            raise MetaValueError('цикл в значении меты: взаимные ссылки эквивалентны бесконечной вложенности')
        if _memo is not None and marker in _memo:
            return _memo[marker]
        seen.add(marker)
        try:
            if isinstance(value, dict):
                if not scopes and SCOPE_MARK in value:
                    raise MetaValueError(f'ключ «{SCOPE_MARK}» во вложенном словаре — метка записи скоупа меты: '
                                         f'записи рождает только вход в скоуп (`with meta.scope(...)`, арх 011 §4)')
                result = {}
                for key, item in value.items():
                    if not isinstance(key, NESTED_KEY_TYPES) and not _is_nested_tuple_key(key):
                        raise MetaValueError(f'ключ вложенного словаря — int, str, bool или кортеж из них, '
                                             f'получено {type(key).__name__}')
                    result[key] = validate_value(item, seen, scopes=scopes, _memo=_memo)
            else:
                items = (validate_value(item, seen, scopes=scopes, _memo=_memo) for item in value)
                if _memo is None:
                    for _ in items:
                        pass
                else:
                    kind = next(t for t in (list, tuple, set, frozenset) if isinstance(value, t))
                    result = kind(items)
            if _memo is not None:
                _memo[marker] = result
                return result
        finally:
            seen.discard(marker)
        return value
    raise MetaValueError(f'тип {type(value).__name__} вне набора Value меты (арх 011 §1)')


def isolated_value(value, *, scopes=False):
    """Проверить и отделить коллекции за один обход. Скаляры неизменяемы."""
    return value if isinstance(value, SCALAR_TYPES) else validate_value(value, scopes=scopes, _memo={})


def identical_value(left, right):
    """Равенство сохранённых значений, включая типы ключей и элементов."""
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return (len(left) == len(right) and all(identical_value(k, l) and identical_value(v, w)
                for (k, v), (l, w) in zip(left.items(), right.items())))
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(identical_value(x, y) for x, y in zip(left, right))
    if isinstance(left, (set, frozenset)):
        return {_typed_item(x) for x in left} == {_typed_item(x) for x in right}
    if isinstance(left, (float, decimal.Decimal)):
        return repr(left) == repr(right)
    if isinstance(left, datetime.datetime):
        return left.isoformat() == right.isoformat() and left.fold == right.fold
    return left == right


def _typed_item(value):
    if isinstance(value, tuple):
        return tuple(_typed_item(item) for item in value)
    if isinstance(value, frozenset):
        return frozenset(_typed_item(item) for item in value)
    return type(value), repr(value)


def _is_nested_tuple_key(key):
    return isinstance(key, tuple) and all(isinstance(part, NESTED_KEY_TYPES) or _is_nested_tuple_key(part) for part in key)


def validate_key_name(name):
    """Голое имя ключа: непустое, из алфавита, первый символ не цифра. Возвращает casefold-форму."""
    if not isinstance(name, str) or not name:
        raise MetaKeyError('имя ключа меты — непустая строка')
    if name[0].isdigit():
        raise MetaKeyError(f'имя ключа меты не начинается с цифры: {name!r}')
    for char in name:
        if char not in KEY_ALPHABET:
            if char in '/*':
                raise MetaKeyError(f'символ {char!r} в имени ключа {name!r} служебный: префикс области клеит ядро из '
                                   f'идентичности вызывающего, руками его не пишут (арх 011 §2)')
            raise MetaKeyError(f'символ {char!r} недопустим в имени ключа меты {name!r} (алфавит арх 011 §2)')
    return name.casefold()


_identity = current_identity


@dataclasses.dataclass(frozen=True, slots=True)
class MetaKey:
    """Видимый ключ: область, имя (casefold), владелец (`None` у глобальных). `full` — представление."""

    area: str
    name: str
    owner: str | None

    @property
    def full(self):
        """Полное имя `key` / `module/key` / `*module/key` — представление для снимков и документов, не ключ хранилища."""
        if self.area == AREA_GLOBAL:
            return self.name
        if self.area == AREA_LOCAL:
            return f'{self.owner}/{self.name}'
        return f'*{self.owner}/{self.name}'


@dataclasses.dataclass(frozen=True, slots=True)
class MetaRecord:
    """Запись хранилища: владелец (`None` у глобальных) и значение; политика доступа — область ключа + владелец."""

    owner: str | None
    value: object
    # Скопированное поле не написано телом эффектора. Обычная запись создаст новую запись без признака.
    inherited: bool = dataclasses.field(default=False, compare=False, repr=False)


def storage_key(area, name, owner):
    """Ключ хранилища `(область, пространство, имя)`: пространство — владелец только у локальных (сантехника меты)."""
    return (area, owner if area == AREA_LOCAL else None, name)


def visible_key(slot, record):
    """Ключ хранилища и запись → видимый `MetaKey`."""
    area, _space, name = slot
    return MetaKey(area, name, record.owner)


@dataclasses.dataclass(frozen=True, slots=True)
class MetaMutation:
    """Мутация меты как данные: операция, область, голое имя, аргументы, идентичность вызывающего; `pairs` —
    `((MetaKey, значение), …)` у многоключевых операций. Ключи хранилища мутация не несёт — это кухня меты."""

    op: str
    area: str | None
    name: str | None
    owner: str
    value: object = None
    comparand: object = None
    delta: int = 0
    pairs: tuple = ()
    clear: bool = False
    on_owner_conflict: str | None = None
    record: dict | None = None              # запись скоупа: эпоха · флаг · метка входа (арх 011 §4)

    @property
    def description(self):
        return f'{self.op} {self.area}:{self.name}' if self.name is not None else self.op


def _scope_record(legit_across_epochs):
    """Запись скоупа (арх 011 §4): эпоха мира · флаг «пережить смену эпохи» · метка входа (`datetime` с поясом;
    до старта актов — `None`). Метка — данные для сторожей хозяев ключей, не для меты."""
    return {SCOPE_MARK: True, 'epoch': world_epoch.current(), 'across_epochs': bool(legit_across_epochs),
            'entered': system_acts.local_datetime_or_none()}


def _is_scope_record(item):
    return isinstance(item, dict) and item.get(SCOPE_MARK) is True


def _record_alive(record, epoch):
    return record.get('epoch') == epoch or bool(record.get('across_epochs'))


def split_value(value):
    """Значение хранилища → `(есть ли значение, значение, записи скоупов)` (арх 011 §4). Гибридный ключ — список,
    в котором есть записи скоупа; в нём не больше одного элемента-значения (его ставят `add` и прежнее значение при
    входе в скоуп). Список без записей — обычное значение модуля."""
    if isinstance(value, list):
        records = tuple(item for item in value if _is_scope_record(item))
        if records:
            rest = [item for item in value if not _is_scope_record(item)]
            return (True, rest[0], records) if rest else (False, None, records)
    return True, value, ()


def _assembled(has, value, records):
    """`(оставить, значение хранилища)` из частей: без записей — само значение (нет и его — ключ уходит)."""
    if not records:
        return (True, value) if has else (False, None)
    return True, ([value] if has else []) + list(records)


def _public(found, value):
    """Как ключ видит модуль: значение без записей скоупов; ключ только со скоупами — «нет»."""
    if not found:
        return False, None
    has, plain, _records = split_value(value)
    return (True, plain) if has else (False, None)


class Meta(MutableObjectWithSubscribers):
    """Дополнительная информация сущности; поведение одинаково у сообщения, чанка, активности, тула, модуля."""

    __slots__ = ('_store', '_host', '_carrier', '_door')

    def __init__(self, door, name=None, *, carrier=None):
        if not isinstance(door, MetaDoor):
            raise TypeError(f'метасловарь рождается с дверью своего носителя (DOOR_ACTIVITY, DOOR_MESSAGE, DOOR_CHUNK, '
                            f'DOOR_MODULE или DOOR_DETACHED) — получено {type(door).__name__}: словаря без события '
                            f'ядра не бывает')
        MutableObjectWithSubscribers.__init__(self)
        self._door = door
        self._store = ConcurrentDict(name if name is not None else f'meta@{id(self):x}', level=LEVEL_META)
        self._host = None
        #: Носитель меты без контейнерного ребра (модуль: `('module', имя)`) — для репортёра изменений (1.15б); у
        #: активности, сообщения, чанка носитель — контейнер (`container()`), здесь `None`.
        self._carrier = carrier

    @property
    def carrier(self):
        return self._carrier

    @property
    def door(self):
        return self._door

    @property
    def binding(self):
        """Привязка к ленте (ставит менеджер активностей у сообщения в ленте) или `None`."""
        return self._host

    # --- привязка к сущности в ленте (ставит менеджер активностей) ---

    def _bind(self, host):
        self._host = host

    def _unbind(self):
        self._host = None

    @property
    def is_bound(self):
        return self._host is not None

    # --- разбор ключей ---

    @staticmethod
    def _name(area, key):
        """Проверить область и имя; вернуть casefold-имя. Владение здесь не проверяется: оно решается под замком
        словаря по записи (одним захватом с самой мутацией)."""
        if area not in AREAS:
            raise MetaKeyError(f'область ключа меты — одна из {AREAS}, получено {area!r}')
        return validate_key_name(key)

    def _read_raw(self, slot):
        """`(найдено, значение хранилища)` — с записями скоупов; только для самой меты."""
        found, record = self._store.try_get(slot)
        return (True, record.value) if found else (False, None)

    def _read(self, slot):
        """`(найдено, значение)` по ключу хранилища, как его видит модуль: без записей скоупов (решение архитектора
        28.10); читают все, кому ключ виден (чужой локальный недостижим по ключу)."""
        found, value = _public(*self._read_raw(slot))
        return found, isolated_value(value)

    def _visible_pairs(self, owner):
        """Снимок видимых пар: все глобальные, все полулокальные, свои локальные (арх 011 §2); значения без записей
        скоупов, ключ только со скоупами не виден."""
        out = []
        for slot, record in self._store.snapshot():
            if slot[0] == AREA_LOCAL and slot[1] != owner:
                continue
            has, value = _public(True, record.value)
            if has:
                out.append((visible_key(slot, record), isolated_value(value)))
        return tuple(out)

    # --- чтения (read: под замком хранилища, без событий) ---

    def try_get(self, area, key):
        return self._read(storage_key(area, self._name(area, key), _identity()))

    def get(self, area, key):
        found, value = self.try_get(area, key)
        if not found:
            raise MetaKeyError(f'ключа «{key}» области {area} нет или он не виден вызывающему «{_identity()}»')
        return value

    def has(self, area, key):
        return self.try_get(area, key)[0]

    def get_many(self, area, keys):
        return tuple(self.try_get(area, key) for key in keys)

    def keys(self):
        """Отфильтрованный снимок: все глобальные, все полулокальные, свои локальные (арх 011 §2)."""
        return tuple(key for key, _ in self._visible_pairs(_identity()))

    def pairs(self):
        return self._visible_pairs(_identity())

    def values(self):
        return tuple(value for _, value in self.pairs())

    def size(self):
        return len(self.keys())

    def find_visible(self, name):
        """`(найдено, значение)` по видимому имени в любой области: глобальный, полулокальный любого владельца,
        свой локальный — для поиска по ключу меты (040 §3.1)."""
        owner = _identity()
        name = validate_key_name(name)
        for area in (AREA_GLOBAL, AREA_SEMILOCAL, AREA_LOCAL):
            found, value = self._read(storage_key(area, name, owner))
            if found:
                return True, value
        return False, None

    def _has_records(self):
        """Признак потери данных при склейке и текстовом транспорте. Сами записи остаются закрыты."""
        return self._store.size() != 0

    def all_pairs_raw(self):
        """Все пары без фильтра — для снимков, снимаемых ядром (постулат снимков), не для модулей. Пустая мета —
        без замка (подсказка словаря): у чанков и большинства сообщений меты нет, а снимок мира снимает их тысячами."""
        _require_kernel_frame("all_pairs_raw")
        if self._store.is_empty_hint():
            return ()
        return tuple((visible_key(slot, record), record.value) for slot, record in self._store.snapshot())

    def held_keys_raw(self):
        """Ключи, которые сейчас держат живые скоупы (`MetaKey`), — для проверок ядра до правок (замена содержимого
        сообщения меняет чанки раньше меты: отказ меты должен случиться до них). Не для модулей."""
        _require_kernel_frame("held_keys_raw")
        if self._store.is_empty_hint():
            return ()
        epoch = world_epoch.current_or_none()           # до захвата замка словаря: у эпохи свой замок
        return tuple(visible_key(slot, record) for slot, record in self._store.snapshot() if _held(record.value, epoch))

    def all_value_pairs_raw(self):
        """Все пары без фильтра по владельцу, но без записей скоупов — для копий меты ядром на НОВУЮ сущность (копия
        чанка, склейка, результат эффектора, слияние при замене содержимого): скоуп принадлежит словарю, на котором
        его открыли, и на копии его никто не снимет (решение архитектора 28.10). Не для модулей."""
        return tuple((key, value) for key, value, _ in self._value_entries_raw())

    def _value_entries_raw(self):
        _require_kernel_frame('_value_entries_raw')
        if self._store.is_empty_hint():
            return ()
        out = []
        for slot, record in self._store.snapshot():
            has, plain = _public(True, record.value)
            if has:
                out.append((visible_key(slot, record), plain, record.inherited))
        return tuple(out)

    def restore_pairs_raw(self, entries, *, clear=False):
        """Положить записи с владельцами КАК В ЗАПИСИ одним захватом словаря — зеркало `all_pairs_raw` для ядра
        (копия чанка с хвостом, восстановление из снимка и из структурной записи — заход 1.11а), не для модулей:
        `set`/`set_many` подставляют владельца из контекста действия и чужого положить не могут. `entries` —
        `(область, имя, владелец|None, значение)`; имя и значение проверяются как у обычной записи, у глобальных
        владельца нет, у остальных он обязателен; при clear заменяется весь набор. Только под кадром ядра
        (ТЗ 1.15ж, пакет 6.13): модулю дверь мимо правила владения недоступна."""
        _require_kernel_frame('restore_pairs_raw')
        items = self._prepared_records(entries)
        if items or clear:
            self._door.apply(self, MetaMutation(OP_RESTORE, None, None, KERNEL_IDENTITY, pairs=tuple(items), clear=clear))

    def initialize_raw(self, entries, *, inherited=False):
        """Наполнить СВЕЖИЙ словарь рождающейся сущности записями с владельцами, как в записи (распаковка, копия
        чанка): инициализация, не изменение — без двери, без замка ядра, без события (сущность ещё ничья: её
        рождение и есть событие). Словарь, который уже менялся, — отказ: дальше только изменения через дверь."""
        _require_kernel_frame('initialize_raw')
        if self.change_counter != 0 or not self._store.is_empty_hint():
            raise MetaError('инициализация — только свежего словаря: он уже менялся, изменения идут через дверь')
        items = self._prepared_records(entries, inherited=inherited)
        if items:
            self._apply(MetaMutation(OP_RESTORE, None, None, KERNEL_IDENTITY, pairs=tuple(items)), None)

    def _copy_from(self, source, *, clear, on_owner_conflict, initialize=False):
        """Снять источник до захвата назначения. Записи временных областей не переходят к копии."""
        _require_kernel_frame('_copy_from')
        if type(clear) is not bool or on_owner_conflict not in (MERGE_STRICT, MERGE_OVERWRITE, MERGE_KEEP):
            raise MetaError('требуются явный режим очистки и политика конфликта владельцев')
        if self is source:
            return
        entries = tuple((key.area, key.name, key.owner, value) for key, value in source.all_value_pairs_raw())
        if initialize:
            self.initialize_raw(entries, inherited=True)
            return
        pairs = tuple(self._prepared_records(entries, inherited=True))
        if clear or pairs:
            self.apply_raw(MetaMutation(OP_COPY, None, None, KERNEL_IDENTITY, pairs=pairs,
                                        clear=clear, on_owner_conflict=on_owner_conflict))

    def _prepared_records(self, entries, *, inherited=False):
        items = []
        for area, name, owner, value in entries:
            name = self._name(area, name)
            value = isolated_value(value, scopes=True)      # сырая дверь ядра: записи скоупов едут как есть (снимки)
            if area == AREA_GLOBAL:
                owner = None
            elif not isinstance(owner, str) or not owner:
                raise MetaKeyError(f'у ключа «{name}» области {area} владелец обязателен, получено {owner!r}')
            items.append((storage_key(area, name, owner), MetaRecord(owner, value, inherited)))
        return items

    # --- мутации ---

    def _run(self, mutation):
        return isolated_value(self._door._dispatch(self, mutation))

    def set(self, area, key, value):
        value = isolated_value(value)
        owner = _identity()
        name = self._name(area, key)
        return self._run(MetaMutation(OP_SET, area, name, owner, value=value))

    def set_many(self, area, pairs):
        owner = _identity()
        prepared = tuple((MetaKey(area, self._name(area, key), None if area == AREA_GLOBAL else owner),
                          isolated_value(value)) for key, value in pairs)
        return self._run(MetaMutation(OP_SET_MANY, area, None, owner, pairs=prepared))

    def delete(self, area, key):
        owner = _identity()
        name = self._name(area, key)
        return self._run(MetaMutation(OP_DELETE, area, name, owner))

    def try_delete(self, area, key):
        owner = _identity()
        name = self._name(area, key)
        return self._run(MetaMutation(OP_TRY_DELETE, area, name, owner))

    def add(self, area, key, delta):
        owner = _identity()
        name = self._name(area, key)
        return self._run(MetaMutation(OP_ADD, area, name, owner, delta=coerce_to_int(delta)))

    def increment(self, area, key):
        return self.add(area, key, 1)

    def decrement(self, area, key):
        return self.add(area, key, -1)

    def exchange(self, area, key, value):
        value = isolated_value(value)
        owner = _identity()
        name = self._name(area, key)
        return self._run(MetaMutation(OP_EXCHANGE, area, name, owner, value=value))

    def compare_exchange(self, area, key, comparand, value):
        value = isolated_value(value)
        owner = _identity()
        name = self._name(area, key)
        return self._run(MetaMutation(OP_COMPARE_EXCHANGE, area, name, owner, value=value, comparand=comparand))

    def scope(self, area, key, legit_across_epochs=False):
        owner = _identity()
        name = self._name(area, key)
        return _KeyScope(self, area, name, owner, legit_across_epochs)

    def is_in_scope(self, area, key):
        """Активен ли ключ: значение активно (число > 0, `true`) ИЛИ есть живая запись скоупа; трупы чужих эпох
        вычищаются лениво."""
        owner = _identity()
        name = self._name(area, key)
        found, value = self._read_raw(storage_key(area, name, owner))
        if not found:
            return False
        has, plain, records = split_value(value)
        if records:
            epoch = world_epoch.current()
            live = tuple(record for record in records if _record_alive(record, epoch))
            if len(live) != len(records):
                # Ленивая чистка — мутация состояния: если мета привязана, идёт через ядро, как любая другая.
                self._run(MetaMutation(OP_CLEAN, area, name, owner, value=epoch))
            if live:
                return True
        return has and _active(plain)

    # --- применение мутаций к хранилищу (под замком меты; зовёт либо сама мета, либо атомарная операция ядра) ---

    def apply_raw(self, mutation):
        """Мутация от имени ядра (владелец — из полей мутации, не из контекста): через дверь носителя, как любая
        другая; только под кадром ядра (ТЗ 1.15ж, пакет 6.13)."""
        _require_kernel_frame('apply_raw')
        return self._door.apply(self, mutation)

    def apply_to_store(self, mutation, changes):
        """Шаг атомарной операции носителя (её дверь): применить мутацию к хранилищу и сложить «было → стало» в
        `changes`. Только под кадром ядра: мимо двери — без события, а этого не бывает."""
        _require_kernel_frame('apply_to_store')
        return self._apply(mutation, changes)

    def _apply(self, mutation, changes):
        """Применить мутацию к хранилищу публичными методами словаря: каждая операция по ключу — один захват его
        замка, и под этим же захватом сверяется владелец записи (Interlocked по построению, арбитра нет); каждое
        изменение ключа — в `changes` (`MetaChange`), если список дан. Запись значения целиком по ключу с живыми
        записями скоупов — `MetaScopeHeldError` под тем же захватом, ничего не применено (решение архитектора 28.10);
        мёртвые записи такая запись снимает. Наружу операции отдают значение без записей скоупов."""
        op, area, owner = mutation.op, mutation.area, mutation.owner
        if op in (OP_RESTORE, OP_COPY):
            by_slot = dict(mutation.pairs)
            epoch = world_epoch.current_or_none() if op == OP_COPY else None
            changed = False

            def restored(slot, found, record):
                nonlocal changed
                new = by_slot.get(slot)
                before = record.value if found else None
                swap = found and new is not None and record.owner != new.owner
                if swap and op == OP_COPY:
                    if mutation.on_owner_conflict == MERGE_KEEP:
                        return True, record
                    if mutation.on_owner_conflict == MERGE_STRICT:
                        raise MetaAccessError(f'у полулокального имени «{slot[2]}» разные владельцы')
                if op == OP_COPY and found:
                    if new is not None and not swap and identical_value(before, new.value):
                        return True, record
                    _released(slot[2], True, before, epoch)
                if changes is not None:
                    if swap or new is None:
                        changes.append(_change(slot[0], slot[2], record.owner, True, before, False, None))
                    if new is not None:
                        changes.append(_change(slot[0], slot[2], new.owner, found and not swap,
                                               None if swap else before, True, new.value))
                changed = True
                return new is not None, new

            self._store.update_or_remove_many(tuple(by_slot), restored, include_existing=mutation.clear)
            if changed:
                self._tick()
            return None
        if op == OP_SET:
            self._mutate(changes, area, mutation.name, owner,
                         _whole(mutation.name, lambda found, old: (True, mutation.value)))
            self._tick()
            return None
        if op == OP_SET_MANY:
            if mutation.pairs:
                self._mutate_many(changes, tuple((key, _whole(key.name, lambda found, old, value=value: (True, value)))
                                                 for key, value in mutation.pairs), owner)
                self._tick()
            return None
        if op == OP_DELETE:
            found, value = _public(*self._mutate(changes, area, mutation.name, owner, _deleting(mutation.name)))
            if not found:
                raise MetaKeyError(f'ключа «{mutation.name}» нет: удалять нечего')
            self._tick()
            return value
        if op == OP_TRY_DELETE:
            found, value = _public(*self._mutate(changes, area, mutation.name, owner, _deleting(mutation.name)))
            if found:
                self._tick()
            return found, value
        if op == OP_ADD:
            delta = mutation.delta
            found, previous = self._mutate(changes, area, mutation.name, owner,
                                           lambda found, old: (True, _add_to(found, old, delta)))
            self._tick()
            return _public(found, previous)[1]
        if op == OP_EXCHANGE:
            found, previous = self._mutate(changes, area, mutation.name, owner,
                                           _whole(mutation.name, lambda found, old: (True, mutation.value)))
            self._tick()
            return _public(found, previous)[1]
        if op == OP_COMPARE_EXCHANGE:
            comparand, value = mutation.comparand, mutation.value
            found, previous = _public(*self._mutate(
                changes, area, mutation.name, owner,
                _whole(mutation.name, lambda found, old: (True, value) if old == comparand else (found, old))))
            if previous == comparand:
                self._tick()
            return previous
        if op == OP_SCOPE_ENTER:
            record = mutation.record
            self._mutate(changes, area, mutation.name, owner, lambda found, old: (True, _with_record(found, old, record)))
            self._tick()
            return None
        if op == OP_SCOPE_EXIT:
            outcome = []
            record = mutation.record
            self._mutate(changes, area, mutation.name, owner, lambda found, old: _without_record(found, old, record, outcome))
            if outcome:
                self._tick()
            return bool(outcome)
        if op == OP_CLEAN:
            epoch = mutation.value
            changed = []
            self._mutate(changes, area, mutation.name, owner, lambda found, old: _without_dead(found, old, epoch, changed))
            if changed:
                self._tick()
            return None
        if op == OP_REPLACE_OWN:
            # Замена содержимого сообщения (040 §3.1): снять все свои ключи (области `area`, если задана) и положить
            # пары — одним захватом; чужое полулокальное имя среди пар — отказ владения, ничего не применено. Ключ,
            # который держат живые скоупы, — и среди пар, и среди снимаемых — отказ всей замены, как `set` (решение
            # архитектора 28.10): замена переписывает значение целиком.
            incoming = {storage_key(key.area, key.name, key.owner): value for key, value in mutation.pairs}
            removable = tuple(slot for slot, record in self._store.snapshot()
                              if slot not in incoming and _writable(slot, record, owner)
                              and (area is None or slot[0] == area))
            epoch = world_epoch.current_or_none()

            def decide(slot, found, record):
                if slot in incoming:
                    _check_owner(slot, found, record, owner)
                    if found:
                        _released(slot[2], True, record.value, epoch)
                    if changes is not None:
                        changes.append(_change(slot[0], slot[2], _record_owner(slot, owner), found,
                                               record.value if found else None, True, incoming[slot]))
                    return True, MetaRecord(_record_owner(slot, owner), incoming[slot])
                if found and _writable(slot, record, owner):
                    _released(slot[2], True, record.value, epoch)
                    if changes is not None:
                        changes.append(_change(slot[0], slot[2], record.owner, True, record.value, False, None))
                    return False, None
                return found, record
            self._store.update_or_remove_many(removable + tuple(incoming), decide)
            self._tick()
            return None
        raise MetaError(f'операция меты {op!r} не существует')

    def _mutate(self, changes, area, name, owner, fn):
        """Одна операция по ключу под одним захватом: сверка владельца записи, затем `fn(найдено, прежнее значение)
        → (оставить, новое значение)`. Вернуть `(найдено, прежнее значение)` хранилища (с записями скоупов)."""
        slot = storage_key(area, name, owner)

        def step(found, record):
            _check_owner(slot, found, record, owner)
            old = record.value if found else None
            keep, value = fn(found, old)
            if changes is not None and (keep or found):
                changes.append(_change(area, name, _record_owner(slot, owner) if keep else record.owner, found, old,
                                       keep, value if keep else None))
            return keep, (MetaRecord(_record_owner(slot, owner), value) if keep else None)
        found, record = self._store.update_or_remove(slot, step)
        return found, (record.value if found else None)

    def _mutate_many(self, changes, items, owner):
        """`items` — `((MetaKey, fn), …)`: та же сверка владельца у каждого ключа, всё под одним захватом, всё или ничего."""
        by_slot = {storage_key(key.area, key.name, key.owner): fn for key, fn in items}

        def decide(slot, found, record):
            _check_owner(slot, found, record, owner)
            old = record.value if found else None
            keep, value = by_slot[slot](found, old)
            if changes is not None and (keep or found):
                changes.append(_change(slot[0], slot[2], _record_owner(slot, owner) if keep else record.owner, found,
                                       old, keep, value if keep else None))
            return keep, (MetaRecord(_record_owner(slot, owner), value) if keep else None)
        return self._store.update_or_remove_many(tuple(by_slot), decide)

    def _tick(self):
        self.notify_change()

    def debug_snapshot(self):
        return {'store': self._store.debug_snapshot(), 'bound': self._host is not None,
                'change_counter': self.change_counter}


def _record_owner(slot, owner):
    """Владелец в записи: у глобальных — нет, у остальных — пишущий."""
    return None if slot[0] == AREA_GLOBAL else owner


def _check_owner(slot, found, record, owner):
    """Под замком словаря: существующую полулокальную запись пишет только её владелец (арх 011 §2)."""
    if found and slot[0] == AREA_SEMILOCAL and record.owner != owner:
        raise MetaAccessError(f'полулокальный ключ «{slot[2]}» принадлежит «{record.owner}»: пишет только владелец, '
                              f'«{owner}» может лишь читать (арх 011 §2)')


def _writable(slot, record, owner):
    return slot[0] == AREA_GLOBAL or record.owner == owner


def _change(area, name, owner, found, old, keep, new):
    """`MetaChange` события: значения, как их видит модуль (без записей скоупов), и сырые — в `raw`, если они другие
    (журнал снимков пишет хранилище как есть)."""
    public_found, public_old = _public(found, old)
    public_keep, public_new = _public(keep, new)
    if (public_found, public_keep) == (bool(found), bool(keep)) and public_old is old and public_new is new:
        return MetaChange(area, name, owner, found, old, keep, new)
    return MetaChange(area, name, owner, public_found, public_old, public_keep, public_new, (found, old, keep, new))


def _held(value, epoch):
    """Живые записи скоупов в значении хранилища (кортеж; пусто — ключ никто не держит). Эпохи нет (процесс без
    ядра) — живой считается каждая запись: судить о трупе не по чему."""
    if epoch is None:
        return split_value(value)[2]
    return tuple(record for record in split_value(value)[2] if _record_alive(record, epoch))


def _released(name, found, old, epoch):
    """Под замком словаря, перед записью значения целиком: живые записи скоупов — отказ (решение архитектора 28.10);
    иначе `(найдено, значение)` без записей — мёртвые записи уходят вместе с прежним значением."""
    if not found:
        return False, None
    held = _held(old, epoch)
    if held:
        raise MetaScopeHeldError(f'ключ «{name}» держат скоупы ({len(held)} живых записей): значение целиком не '
                                 f'переписать и не удалить — чужая защита пропала бы посреди скоупа; число меняй '
                                 f'через add, а скоуп снимает его держатель выходом из with (арх 011 §4)')
    return _public(True, old)


def _whole(name, fn):
    """Обёртка шага записи значения целиком: сначала `_released` (отказ при живых скоупах), потом сам шаг. Эпоха
    читается до захвата замка словаря (у неё свой замок, а замок меты — самый внутренний)."""
    epoch = world_epoch.current_or_none()

    def step(found, old):
        return fn(*_released(name, found, old, epoch))
    return step


def _deleting(name):
    """Шаг удаления: живые скоупы — отказ; значения нет (ключ только с мёртвыми записями) — ключ не трогается,
    операция скажет «нет» (как у отсутствующего)."""
    epoch = world_epoch.current_or_none()

    def step(found, old):
        if _released(name, found, old, epoch)[0]:
            return False, None
        return found, old
    return step


def _active(value):
    """Активно ли значение ключа: `true` или число > 0 (не-число и составные — нет; арх 011 §4)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, numbers.Number):
        return coerce_to_int(value) > 0
    return False


def _with_record(found, previous, record):
    """Вход в скоуп: запись добавляется к записям ключа; значение (если было) остаётся первым элементом списка."""
    if not found:
        return [record]
    has, value, records = split_value(previous)
    return _assembled(has, value, records + (record,))[1]


def _without_record(found, previous, record, outcome):
    """Выход из скоупа: своя запись снимается по значению (одна — экземпляр мультимножества); `outcome` получает
    отметку, если запись была; ключ без записей и значения снимается, одно значение остаётся значением."""
    if not found:
        return False, None
    has, value, records = split_value(previous)
    if record not in records:
        return True, previous
    rest = list(records)
    rest.remove(record)
    outcome.append(True)
    return _assembled(has, value, tuple(rest))


def _without_dead(found, previous, epoch, changed):
    """Ленивая чистка записей чужих эпох; `changed` получает отметку, если что-то снято; ключа нет — нет."""
    if not found:
        return False, None
    has, value, records = split_value(previous)
    live = tuple(record for record in records if _record_alive(record, epoch))
    if len(live) == len(records):
        return True, previous
    changed.append(True)
    return _assembled(has, value, live)


def _add_to(found, previous, delta):
    """Interlocked-сложение значения ключа (не-число = 0); записи скоупов остаются при нём — список новый, не мутация."""
    has, value, records = split_value(previous) if found else (False, None, ())
    return _assembled(True, coerce_to_int(value if has else None) + delta, records)[1]


class _KeyScope:
    """`with meta.scope(...)`: вход и выход атомарны, выход гарантирован; брошенный скоуп ловит финализатор."""

    __slots__ = ('_meta', '_area', '_name', '_owner', '_legit', '_record', '_entered', '__weakref__')

    def __init__(self, meta, area, name, owner, legit):
        self._meta = meta
        self._area = area
        self._name = name
        self._owner = owner
        self._legit = legit
        self._record = None
        self._entered = False

    def __enter__(self):
        if self._entered:
            raise MetaError('скоуп ключа не входится повторно: возьми новый with')
        self._record = _scope_record(self._legit)
        self._meta._run(MetaMutation(OP_SCOPE_ENTER, self._area, self._name, self._owner, record=self._record))
        self._entered = True
        return self

    def __exit__(self, *exc):
        if self._entered:
            self._entered = False
            self._meta._run(MetaMutation(OP_SCOPE_EXIT, self._area, self._name, self._owner, record=self._record))
        return False

    def __del__(self):
        if self._entered:
            # Страховка от протечки (арх 011 §4): предупредить и убрать свою запись; на сборщик не полагаемся.
            self._entered = False
            reporter = _leak_reporter
            if reporter is not None:
                reporter(f'скоуп ключа «{self._name}» брошен без выхода владельцем «{self._owner}»: '
                         f'запись удалена финализатором')
            try:
                self._meta._run(MetaMutation(OP_SCOPE_EXIT, self._area, self._name, self._owner, record=self._record))
            except (MetaError, RuntimeError) as error:
                # Финализатор не имеет права ронять сборщик: вторую беду (ядро уже мертво, событие отвергнуто)
                # докладываем тем же оповещением, а не молчим.
                if reporter is not None:
                    reporter(f'финализатор скоупа не смог убрать запись: {type(error).__name__}: {error}')


_leak_reporter = None


def set_leak_reporter(reporter):
    """Куда финализатор брошенного скоупа шлёт предупреждение (ставит менеджер активностей: `_notify`)."""
    global _leak_reporter
    _leak_reporter = reporter


def set_meta_route(kind, route):
    """Поставить маршрут двери носителя `kind` в ядро (`route(meta, mutation)` — атомарная операция носителя);
    `None` — снять. Ставит подсистема-владелец носителя при старте, снимает при остановке."""
    if kind not in CARRIERS:
        raise ValueError(f'вид носителя меты — один из {CARRIERS}, получено {kind!r}')
    if route is None:
        _routes.pop(kind, None)
    else:
        _routes[kind] = route


def meta_route(kind):
    """Текущий маршрут двери носителя `kind` (`None` — нет): подсистема снимает только свой."""
    return _routes.get(kind)
