# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Meta` — дополнительная информация сущностей (концепт 010 «Дополнительная информация»; арх 011; навык §5).

Один класс на всю систему поверх `ConcurrentDict` слоя 006 (профиль «пишут и читают равноправно»): разбор
префиксов областей, фильтрация по идентичности вызывающего, Interlocked-операции, скоупы ключей. Разделение
ответственности (вердикт архитектора по F-02 ревизии 1.1–1.10): потокобезопасная работа с ключами и значениями —
дело словаря слоя (его Interlocked-методы и многоключевые мутации), области видимости, владение и скоупы — дело
меты, а что значат конкретные ключи и значения — дело того, кто метой пользуется. Хранилище наружу не отдаётся,
к его внутренностям мета не прикасается; индекс полулокальных имён (имя → владелец) живёт в том же хранилище
служебными ключами `*/имя` — форма с пустым владельцем недостижима для ключей пользователей по алфавиту имён. Три области
ключей верхнего уровня: глобальные (`key`), локальные (`module/key` — только владелец, для остальных не
существуют), полулокальные (`*module/key` — читают все, пишет владелец). Префикс клеит ядро из идентичности
вызывающего (`ActionContext`: имя модуля на вершине стека либо `kernel`) — строку `другой/ключ` модуль
физически не пишет: `/` и `*` вне алфавита имён, значит подделка отвергается на разборе имени.

Замок меты — самый внутренний уровень иерархии (`LEVEL_META`): под ним ничего не берётся и наружу ничего не
зовётся. Мутация меты сущности, лежащей в ленте, есть изменение сущности (арх 011 «Мета и события»): такая
мета несёт привязку (`_host`), и её мутирующие методы уходят в атомарную операцию ядра, которая берёт замок
ядра, рождает события «перед/после» и уже внутри применяет мутацию к хранилищу под замком меты — порядок
захвата «ядро снаружи, мета внутри» соблюдён по построению. Мета без привязки (чанк, активность, тул,
сообщение вне ленты) применяет мутацию сразу.

`Value` — замкнутый набор (арх 011 §1): `int`, `float`, `bool`, `str`, `None`, `Decimal`, `Fraction`,
`datetime`, `timedelta`, `list`, `tuple`, `set`, `dict`; `bytes` отсутствует намеренно — байты живут в блоке.
Ключи верхнего уровня — только `str`; ключи вложенных словарей — `int`, `str`, `bool` и кортежи из них.
Циклы отвергаются здесь (иначе бесконечная рекурсия проверки); лимиты глубины и длины строк принуждает
сериализация (078), не мета.
"""
import dataclasses
import datetime
import decimal
import fractions
import numbers

from kernel import system_acts
from kernel.action_context import KERNEL_IDENTITY, current_identity
from kernel.entities import epoch as world_epoch
from sync.atomic import coerce_to_int
from sync.base import LEVEL_META
from sync.collections_concurrent import ConcurrentDict
from kernel.entities.base import MutableObjectWithSubscribers

AREA_GLOBAL = 'global'
AREA_LOCAL = 'local'
AREA_SEMILOCAL = 'semilocal'
AREAS = (AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL)

#: Владелец, когда в контексте действия нет модуля: само ядро (его ключи — служебные, как `simple_category`).
KERNEL_OWNER = KERNEL_IDENTITY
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
OPERATIONS = frozenset((OP_SET, OP_SET_MANY, OP_DELETE, OP_TRY_DELETE, OP_ADD, OP_EXCHANGE, OP_COMPARE_EXCHANGE,
                        OP_SCOPE_ENTER, OP_SCOPE_EXIT, OP_REPLACE_OWN, OP_CLEAN))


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


def validate_value(value, _seen=None):
    """Проверить значение на замкнутый набор `Value`; вернуть его же. Циклы и `bytes` — `MetaValueError`."""
    if isinstance(value, SCALAR_TYPES):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise MetaValueError('bytes в мете отсутствует намеренно: байты живут в блоке байт (арх 011 §1)')
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        seen = _seen if _seen is not None else set()
        marker = id(value)
        if marker in seen:
            raise MetaValueError('цикл в значении меты: взаимные ссылки эквивалентны бесконечной вложенности')
        seen.add(marker)
        try:
            if isinstance(value, dict):
                for key, item in value.items():
                    if not isinstance(key, NESTED_KEY_TYPES) and not _is_nested_tuple_key(key):
                        raise MetaValueError(f'ключ вложенного словаря — int, str, bool или кортеж из них, '
                                             f'получено {type(key).__name__}')
                    validate_value(item, seen)
            else:
                for item in value:
                    validate_value(item, seen)
        finally:
            seen.discard(marker)
        return value
    raise MetaValueError(f'тип {type(value).__name__} вне набора Value меты (арх 011 §1)')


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
    """Видимый ключ: область, имя (casefold), владелец (`None` у глобальных)."""

    area: str
    name: str
    owner: str | None

    @property
    def full(self):
        if self.area == AREA_GLOBAL:
            return self.name
        if self.area == AREA_LOCAL:
            return f'{self.owner}/{self.name}'
        return f'*{self.owner}/{self.name}'


def parse_full_key(full):
    """Хранимое имя → `MetaKey` (сантехника хранилища; снаружи не видна)."""
    if full.startswith('*'):
        owner, _, name = full[1:].partition('/')
        return MetaKey(AREA_SEMILOCAL, name, owner)
    if '/' in full:
        owner, _, name = full.partition('/')
        return MetaKey(AREA_LOCAL, name, owner)
    return MetaKey(AREA_GLOBAL, full, None)


@dataclasses.dataclass(frozen=True, slots=True)
class MetaMutation:
    """Мутация меты как данные: операция, область, имя, аргументы, идентичность вызывающего."""

    op: str
    area: str | None
    name: str | None
    owner: str
    value: object = None
    comparand: object = None
    delta: int = 0
    pairs: tuple = ()
    record: dict | None = None              # запись скоупа: эпоха · флаг · метка входа (арх 011 §4)

    @property
    def description(self):
        return f'{self.op} {self.area}:{self.name}' if self.name is not None else self.op


def _scope_record(legit_across_epochs):
    """Запись скоупа (арх 011 §4): эпоха мира · флаг «пережить смену эпохи» · метка входа (`datetime` с поясом;
    до старта актов — `None`). Метка — данные для сторожей хозяев ключей, не для меты."""
    return {'epoch': world_epoch.current(), 'across_epochs': bool(legit_across_epochs),
            'entered': system_acts.local_datetime_or_none()}


def _record_alive(record, epoch):
    return isinstance(record, dict) and (record.get('epoch') == epoch or bool(record.get('across_epochs')))


class Meta(MutableObjectWithSubscribers):
    """Дополнительная информация сущности; поведение одинаково у сообщения, чанка, активности, тула, модуля."""

    __slots__ = ('_store', '_host')

    def __init__(self, name=None):
        MutableObjectWithSubscribers.__init__(self)
        self._store = ConcurrentDict(name if name is not None else f'meta@{id(self):x}', level=LEVEL_META)
        self._host = None

    # --- привязка к сущности в ленте (ставит менеджер активностей) ---

    def _bind(self, host):
        self._host = host

    def _unbind(self):
        self._host = None

    @property
    def is_bound(self):
        return self._host is not None

    # --- разбор ключей ---

    def _resolve(self, area, key, owner, *, for_write):
        """Полное хранимое имя ключа для идентичности `owner`; при записи — проверка владения."""
        if area not in AREAS:
            raise MetaKeyError(f'область ключа меты — одна из {AREAS}, получено {area!r}')
        name = validate_key_name(key)
        if area == AREA_GLOBAL:
            return name
        if area == AREA_LOCAL:
            return f'{owner}/{name}'
        holder = self._semi_holder(name)
        if holder is None:
            return f'*{owner}/{name}'
        if for_write and holder != owner:
            raise MetaAccessError(f'полулокальный ключ «{key}» принадлежит «{holder}»: пишет только владелец, '
                                  f'«{owner}» может лишь читать (арх 011 §2)')
        return f'*{holder}/{name}'

    # --- служебные ключи индекса полулокальных имён ---

    @staticmethod
    def _service_key(name):
        return f'*/{name}'

    @staticmethod
    def _is_service(full):
        return full.startswith('*/')

    def _semi_holder(self, name):
        found, holder = self._store.try_get(self._service_key(name))
        return holder if found else None

    def _user_pairs(self):
        return tuple((full, value) for full, value in self._store.snapshot() if not self._is_service(full))

    # --- чтения (read: под замком хранилища, без событий) ---

    def try_get(self, area, key):
        owner = _identity()
        return self._store.try_get(self._resolve(area, key, owner, for_write=False))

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
        owner = _identity()
        return tuple(key for key in (parse_full_key(full) for full, _ in self._user_pairs())
                     if key.area != AREA_LOCAL or key.owner == owner)

    def pairs(self):
        owner = _identity()
        out = []
        for full, value in self._user_pairs():
            key = parse_full_key(full)
            if key.area != AREA_LOCAL or key.owner == owner:
                out.append((key, value))
        return tuple(out)

    def values(self):
        return tuple(value for _, value in self.pairs())

    def size(self):
        return len(self.keys())

    def find_visible(self, name):
        """`(найдено, значение)` по видимому имени в любой области: глобальный, полулокальный любого владельца,
        свой локальный — для поиска по ключу меты (040 §3.1)."""
        owner = _identity()
        name = validate_key_name(name)
        found, value = self._store.try_get(name)
        if found:
            return True, value
        holder = self._semi_holder(name)
        if holder is not None:
            found, value = self._store.try_get(f'*{holder}/{name}')
            if found:
                return True, value
        return self._store.try_get(f'{owner}/{name}')

    def all_pairs_raw(self):
        """Все пары без фильтра — для снимков, снимаемых ядром (постулат снимков), не для модулей."""
        return tuple((parse_full_key(full), value) for full, value in self._user_pairs())

    # --- мутации ---

    def _run(self, mutation):
        host = self._host
        if host is not None:
            return host.apply(mutation)
        return self.apply_raw(mutation)

    def set(self, area, key, value):
        validate_value(value)
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=True)
        return self._run(MetaMutation(OP_SET, area, full, owner, value=value))

    def set_many(self, area, pairs):
        owner = _identity()
        prepared = tuple((self._resolve(area, key, owner, for_write=True), validate_value(value)) for key, value in pairs)
        return self._run(MetaMutation(OP_SET_MANY, area, None, owner, pairs=prepared))

    def delete(self, area, key):
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=True)
        return self._run(MetaMutation(OP_DELETE, area, full, owner))

    def try_delete(self, area, key):
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=True)
        return self._run(MetaMutation(OP_TRY_DELETE, area, full, owner))

    def add(self, area, key, delta):
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=True)
        return self._run(MetaMutation(OP_ADD, area, full, owner, delta=coerce_to_int(delta)))

    def increment(self, area, key):
        return self.add(area, key, 1)

    def decrement(self, area, key):
        return self.add(area, key, -1)

    def exchange(self, area, key, value):
        validate_value(value)
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=True)
        return self._run(MetaMutation(OP_EXCHANGE, area, full, owner, value=value))

    def compare_exchange(self, area, key, comparand, value):
        validate_value(value)
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=True)
        return self._run(MetaMutation(OP_COMPARE_EXCHANGE, area, full, owner, value=value, comparand=comparand))

    def scope(self, area, key, legit_across_epochs=False):
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=True)
        return _KeyScope(self, area, full, owner, legit_across_epochs)

    def is_in_scope(self, area, key):
        """Активен ли ключ: число > 0 ИЛИ есть живая запись скоупа; трупы чужих эпох вычищаются лениво."""
        owner = _identity()
        full = self._resolve(area, key, owner, for_write=False)
        found, value = self._store.try_get(full)
        if not found:
            return False
        epoch = world_epoch.current()
        if isinstance(value, list):
            live = [item for item in value if not isinstance(item, dict) or _record_alive(item, epoch)]
            if len(live) != len(value):
                # Ленивая чистка — мутация состояния: если мета привязана, идёт через ядро, как любая другая.
                self._run(MetaMutation(OP_CLEAN, area, full, owner, value=epoch))
                value = live
        return _active(value)

    # --- применение мутаций к хранилищу (под замком меты; зовёт либо сама мета, либо атомарная операция ядра) ---

    def apply_raw(self, mutation):
        """Применить мутацию к хранилищу публичными методами словаря: каждая операция по ключу — один захват его
        замка (Interlocked по построению); захват полулокального имени — отдельный ключ-арбитр `*/имя`."""
        op, full, owner = mutation.op, mutation.name, mutation.owner
        store = self._store
        if op == OP_SET:
            self._claim_semi(full, owner)
            store.set(full, mutation.value)
            self._tick()
            return None
        if op == OP_SET_MANY:
            for full, _ in mutation.pairs:
                self._claim_semi(full, owner)
            store.set_many(mutation.pairs)
            if mutation.pairs:
                self._tick()
            return None
        if op == OP_DELETE:
            found, value = store.try_remove(full)
            if not found:
                raise MetaKeyError(f'ключа «{parse_full_key(full).name}» нет: удалять нечего')
            self._release_semi(full)
            self._tick()
            return value
        if op == OP_TRY_DELETE:
            found, value = store.try_remove(full)
            if found:
                self._release_semi(full)
                self._tick()
            return found, value
        if op == OP_ADD:
            self._claim_semi(full, owner)
            delta = mutation.delta
            found, previous = store.update_or_remove(full, lambda had, old: (True, _add_to(old if had else None, delta)))
            self._tick()
            return previous
        if op == OP_EXCHANGE:
            self._claim_semi(full, owner)
            found, previous = store.exchange(full, mutation.value)
            self._tick()
            return previous
        if op == OP_COMPARE_EXCHANGE:
            self._claim_semi(full, owner)
            found, previous = store.compare_exchange(full, mutation.comparand, mutation.value)
            if previous == mutation.comparand:
                self._tick()
            return previous
        if op == OP_SCOPE_ENTER:
            self._claim_semi(full, owner)
            record = mutation.record
            store.update_or_remove(full, lambda had, old: (True, _with_record(old if had else None, record)))
            self._tick()
            return None
        if op == OP_SCOPE_EXIT:
            outcome = []
            record = mutation.record
            store.update_or_remove(full, lambda had, old: _without_record(had, old, record, outcome))
            if outcome and not store.contains(full):
                self._release_semi(full)
            if outcome:
                self._tick()
            return bool(outcome)
        if op == OP_CLEAN:
            epoch = mutation.value
            changed = []
            store.update_or_remove(full, lambda had, old: _without_dead(had, old, epoch, changed))
            if changed and not store.contains(full):
                self._release_semi(full)
            if changed:
                self._tick()
            return None
        if op == OP_REPLACE_OWN:
            # Замена содержимого сообщения (040 §3.1): пары уже отобраны вызывающей операцией по правам владения.
            area = mutation.area
            for full_key, _ in mutation.pairs:
                self._claim_semi(full_key, owner)
            removed = store.replace_where(
                lambda key, value: not self._is_service(key) and _writable(parse_full_key(key), owner)
                and (area is None or parse_full_key(key).area == area),
                mutation.pairs)
            kept = {full_key for full_key, _ in mutation.pairs}
            for full_key, _ in removed:
                if full_key not in kept:
                    self._release_semi(full_key)
            self._tick()
            return None
        raise MetaError(f'операция меты {op!r} не существует')

    def _claim_semi(self, full, owner):
        """Захватить полулокальное имя за владельцем: ключ-арбитр `*/имя` берётся атомарно; имя чужое — отказ
        (гонка двух владельцев за новое имя решается здесь, а не записью под своим префиксом рядом)."""
        if full.startswith('*') and not self._is_service(full):
            holder, _, name = full[1:].partition('/')
            actual = self._store.get_or_add(self._service_key(name), lambda: holder)
            if actual != holder:
                raise MetaAccessError(f'полулокальный ключ «{name}» принадлежит «{actual}»: пишет только владелец, '
                                      f'«{holder}» может лишь читать (арх 011 §2)')

    def _release_semi(self, full):
        """Снять арбитра имени, если ключ владельца ушёл (чужого арбитра не трогаем)."""
        if full.startswith('*') and not self._is_service(full):
            holder, _, name = full[1:].partition('/')
            self._store.update_or_remove(self._service_key(name), lambda had, old: (had and old != holder, old))

    def _tick(self):
        self.notify_change()

    def debug_snapshot(self):
        return {'store': self._store.debug_snapshot(), 'bound': self._host is not None,
                'change_counter': self.change_counter}


def _writable(key, owner):
    return key.area == AREA_GLOBAL or key.owner == owner


def _active(value):
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                return True                      # живые записи (мёртвые вычищены до вызова)
            if isinstance(item, numbers.Number) and not isinstance(item, bool) and coerce_to_int(item) > 0:
                return True
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, numbers.Number):
        return coerce_to_int(value) > 0
    return False


def _with_record(previous, record):
    """Вход в скоуп: запись добавляется к списку записей; число — остаётся первым элементом гибридного ключа."""
    if isinstance(previous, list):
        return previous + [record]
    if previous is None:
        return [record]
    return [previous, record]


def _without_record(had, previous, record, outcome):
    """Выход из скоупа: своя запись снимается по значению (одна — экземпляр мультимножества); `outcome` получает
    отметку, если запись была; ключ без записей и чисел снимается, одно число остаётся числом; ключа нет — нет."""
    if not had or not isinstance(previous, list) or record not in previous:
        return had, previous
    current = list(previous)
    current.remove(record)
    outcome.append(True)
    return _collapsed(current)


def _without_dead(had, previous, epoch, changed):
    """Ленивая чистка записей чужих эпох; `changed` получает отметку, если что-то снято; ключа нет — нет."""
    if not had or not isinstance(previous, list):
        return had, previous
    live = [item for item in previous if not isinstance(item, dict) or _record_alive(item, epoch)]
    if len(live) == len(previous):
        return True, previous
    changed.append(True)
    return _collapsed(live)


def _collapsed(current):
    """`(оставить, значение)` для списка после снятия записи: пусто — ключ уходит; одно число — само число."""
    if not current:
        return False, None
    if len(current) == 1 and not isinstance(current[0], dict):
        return True, current[0]
    return True, current


def _add_to(previous, delta):
    if isinstance(previous, list):
        # Гибридный ключ: число живёт первым не-записным элементом списка (арх 011 §4); список — новый, не мутация.
        current = list(previous)
        for index, item in enumerate(current):
            if not isinstance(item, dict):
                current[index] = coerce_to_int(item) + delta
                return current
        current.insert(0, delta)
        return current
    return coerce_to_int(previous) + delta


class _KeyScope:
    """`with meta.scope(...)`: вход и выход атомарны, выход гарантирован; брошенный скоуп ловит финализатор."""

    __slots__ = ('_meta', '_area', '_full', '_owner', '_legit', '_record', '_entered', '__weakref__')

    def __init__(self, meta, area, full, owner, legit):
        self._meta = meta
        self._area = area
        self._full = full
        self._owner = owner
        self._legit = legit
        self._record = None
        self._entered = False

    def __enter__(self):
        if self._entered:
            raise MetaError('скоуп ключа не входится повторно: возьми новый with')
        self._record = _scope_record(self._legit)
        self._meta._run(MetaMutation(OP_SCOPE_ENTER, self._area, self._full, self._owner, record=self._record))
        self._entered = True
        return self

    def __exit__(self, *exc):
        if self._entered:
            self._entered = False
            self._meta._run(MetaMutation(OP_SCOPE_EXIT, self._area, self._full, self._owner, record=self._record))
        return False

    def __del__(self):
        if self._entered:
            # Страховка от протечки (арх 011 §4): предупредить и убрать свою запись; на сборщик не полагаемся.
            self._entered = False
            reporter = _leak_reporter
            if reporter is not None:
                reporter(f'скоуп ключа «{parse_full_key(self._full).name}» брошен без выхода владельцем «{self._owner}»: '
                         f'запись удалена финализатором')
            try:
                self._meta._run(MetaMutation(OP_SCOPE_EXIT, self._area, self._full, self._owner, record=self._record))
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
