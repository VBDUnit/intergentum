# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `global.var.*` — глобальные переменные в разделяемой памяти машины (арх 040 §5.2; навык `globals-manager`).

Разделяемая память — внешняя среда (догма 1 навыка), поэтому доступ к переменным — акты, а память и её замки —
здесь, в поставщике ядра. Публичные акты — атомарная ступень (только память; ожидание замка кластера —
квантованные микросекунды): их можно звать из-под `KernelLock` и из синхронных обработчиков. Тела — функции без
замыканий; хранилища (обычное и ядерное) и крючки менеджера — в карантине ядра.

Маршрут: имя на `kernel_` (casefold) → ядерное хранилище, иначе обычное (правило несмешивания, арх 040 §5.1).
Префиксный запрет: запись/удаление `kernel_*` модульным вызывающим (`ActionContext`: модуль, не ядро) — отказ.
Тела событий не рождают (арх 041 §7): изменение дописывается в журнал крючков под воротами хранилища, в той же
критической секции, что и запись (порядок журнала = порядок изменений; ТЗ 1.15ж, пакет 1.9), сток будится после
отпуска ворот — событие и зеркалирование делает задача менеджера.

Имя пакета — `global` (из канона); это ключевое слово Python, поэтому внутри — относительные импорты, а снаружи —
`importlib.import_module('kernel.acts.builtin.global')`.
"""
from kernel.acts.errors import ActRefusedTypeError
import os
import secrets
import time

from kernel.action_context import KERNEL_IDENTITY, current_identity
from kernel.acts import names as act_names
from kernel.acts.model import KIND_ATOMIC, KIND_BARE, PRIVATE, PUBLIC, SYNC, ActArgument
from kernel.globals.errors import (GlobalStoreCorruptedError, GlobalStoreStateError, GlobalVariableAccessError,
                                   GlobalVariableNotFoundError)
from kernel.globals.values import (HOOKS_KEY, KERNEL_PREFIX, PAUSE_CLOCK_KEY, is_kernel_name, normalize_name,
                                   validate_value)
from kernel.serialization import (SerializationError, kernel_deserialize_value_non_atomic,
                                  kernel_serialize_value_non_atomic)
from sync.atomic import coerce_to_int
from sync.os_world import os_world

from .store import KIND_KERNEL, KIND_ORDINARY, GlobalStore, cleanup_orphans, snapshot_stores

#: Ключи карантина ядра.
ORDINARY_KEY = 'global.var.store.ordinary'
KERNEL_KEY = 'global.var.store.kernel'
#: Первая ядерная переменная — глобальная пауза мира (арх 040 §5.1); есть с порога, снята.
PAUSE_NAME = 'kernel_pause'
CATEGORIES = ('system', 'local')


# --- служебное ---

def _store(quarantine, key):
    found, store = quarantine.try_get(key)
    if not found:
        raise GlobalStoreStateError('хранилище глобальных переменных не подключено (global.var.open не звался или '
                                    'ядро завершено)')
    return store


def _route(quarantine, folded):
    return _store(quarantine, KERNEL_KEY if is_kernel_name(folded) else ORDINARY_KEY)


def _caller():
    return current_identity()


def _guard_write(folded):
    """Модульному вызывающему запись/удаление `kernel_*` запрещены (регистронезависимо — имя уже casefold)."""
    caller = current_identity()
    if is_kernel_name(folded) and caller != KERNEL_IDENTITY:
        raise GlobalVariableAccessError(f'модуль «{caller}» не может менять глобальную переменную «{folded}»: имена '
                                        f'на «{KERNEL_PREFIX}» (регистронезависимо) пишет только ядро; читать — можно')


def _hooks(quarantine):
    found, hooks = quarantine.try_get(HOOKS_KEY)
    return hooks if found else None


def _note(hooks, folded, value, deleted, generation, previous=(False, None)):
    """Под воротами хранилища (`after` мутации): запись в журналы крючков; `generation` — поколение зеркала после
    изменения (`None` — изменение волной не едет)."""
    hooks.note_change(folded, value, deleted, _caller(), previous[1], previous[0], generation=generation)


def _read_noted(quarantine, act, names):
    """Чтение — в журнал, только если события чтений включены настройкой (выкл по умолчанию: шторм)."""
    hooks = _hooks(quarantine)
    if hooks is not None and hooks.want_reads:
        hooks.note_read(act, names, _caller())


def _write(quarantine, folded, value):
    """Записать и отметить изменение под теми же воротами; старое значение — только если его просит настройка
    (атомарно с записью); сток разбудить после ворот."""
    blob = _encode(value)
    store = _route(quarantine, folded)
    hooks = _hooks(quarantine)
    if hooks is None:
        store.write(folded, blob)
        return
    advance = hooks.mirrors(folded)
    if hooks.want_previous:
        store.update(folded, lambda found, old: (blob, (found, _decode(folded, old) if found else None)),
                     after=lambda previous, generation: _note(hooks, folded, value, False, generation, previous),
                     advance=advance)
    else:
        store.write(folded, blob, after=lambda _result, generation: _note(hooks, folded, value, False, generation),
                    advance=advance)
    hooks.wake()


def _encode(value):
    return kernel_serialize_value_non_atomic(validate_value(value))


def _decode(folded, blob):
    try:
        return kernel_deserialize_value_non_atomic(blob)
    except SerializationError as error:
        raise GlobalStoreCorruptedError(f'байты глобальной переменной «{folded}» не сходятся: {error}') from None


def _pause_flag(quarantine):
    """Взведена ли пауза мира в своём хранилище — без журнала чтений (событие чтения раз в период опроса — шторм).
    Хранилища нет (до открытия, после закрытия) — паузы нет."""
    found, store = quarantine.try_get(KERNEL_KEY)
    if not found:
        return False
    blob = store.read(PAUSE_NAME)
    return blob is not None and bool(_decode(PAUSE_NAME, blob))


def pause_observe(*, quarantine):
    """Наблюдение паузы мира (ТЗ 1.15з §2.1–2.2): прочитать флаг своего хранилища и отметить переход в рабочих часах
    процесса (карантин ядра, `PAUSE_CLOCK_KEY`) → `(флаг, переход)`; переход — `True` (встали), `False` (пошли), `None`
    (нет). Момент — монотонные часы ОС, тот же источник, что у тела `sys.time.work`: чтение часов — арифметика,
    переходы отмечает только это наблюдение."""
    paused = _pause_flag(quarantine)
    found, clock = quarantine.try_get(PAUSE_CLOCK_KEY)
    changed = clock.observe(time.monotonic(), paused) if found else None
    return paused, changed


# --- публичные атомарные акты ---

def get(name, *, quarantine):
    """Значение переменной; нет — `GlobalVariableNotFoundError`."""
    folded = normalize_name(name)
    blob = _route(quarantine, folded).read(folded)
    _read_noted(quarantine, act_names.GLOBAL_VAR_GET_ACT_NAME, (folded,))
    if blob is None:
        raise GlobalVariableNotFoundError(f'глобальной переменной «{folded}» нет')
    return _decode(folded, blob)


def try_get(name, *, quarantine):
    """`(True, значение)` или `(False, None)`."""
    folded = normalize_name(name)
    blob = _route(quarantine, folded).read(folded)
    _read_noted(quarantine, act_names.GLOBAL_VAR_TRY_GET_ACT_NAME, (folded,))
    return (False, None) if blob is None else (True, _decode(folded, blob))


def exists(name, *, quarantine):
    folded = normalize_name(name)
    found = _route(quarantine, folded).contains(folded)
    _read_noted(quarantine, act_names.GLOBAL_VAR_EXISTS_ACT_NAME, (folded,))
    return found


def set_value(name, value, *, quarantine):
    """Записать значение (проверка набора концепта 040 — до записи)."""
    folded = normalize_name(name)
    _guard_write(folded)
    _write(quarantine, folded, value)
    return None


def delete(name, *, quarantine):
    """Удалить → было ли."""
    folded = normalize_name(name)
    _guard_write(folded)
    store = _route(quarantine, folded)
    hooks = _hooks(quarantine)
    if hooks is None:
        return store.remove(folded)
    previous = (False, None)
    if hooks.want_previous:
        blob = store.read(folded)                          # по настройке: лишнее чтение (арх 040 §5.3)
        previous = (blob is not None, None if blob is None else _decode(folded, blob))
    removed = store.remove(folded, after=lambda was, generation: was and _note(hooks, folded, None, True, generation,
                                                                                previous),
                           advance=hooks.mirrors(folded))
    if removed:
        hooks.wake()
    return removed


def _both(quarantine):
    return _store(quarantine, ORDINARY_KEY), _store(quarantine, KERNEL_KEY)


def keys(*, quarantine):
    """Имена всех переменных (снимок обоих хранилищ одного мгновения)."""
    ordinary, kernel = _both(quarantine)
    parts = snapshot_stores(((ordinary, None), (kernel, None)))
    _read_noted(quarantine, act_names.GLOBAL_VAR_KEYS_ACT_NAME, ())
    return tuple(name for part in parts for name, _blob in part)


def pairs(*, quarantine):
    """Пары `(имя, значение)` всех переменных — снимок-кортеж одного мгновения."""
    ordinary, kernel = _both(quarantine)
    parts = snapshot_stores(((ordinary, None), (kernel, None)))
    _read_noted(quarantine, act_names.GLOBAL_VAR_PAIRS_ACT_NAME, ())
    return tuple((name, _decode(name, blob)) for part in parts for name, blob in part)


def mirror_snapshot(*, quarantine):
    """Слепок для зеркала (ТЗ 1.15ж, пакет 6.6; решение к отчёту — вопрос 3): `(идентичность пары, поколение,
    записи)` одним захватом обоих хранилищ — поколение прочитано под теми же замками, что и записи. Запись —
    `(имя, значение, автор, поколение)`: автор — идентичность хранилища-источника значения, пришедшего волной или
    слепком, `None` — своя запись этого хранилища. Значения хранилища (`local_…`) — в записях: отбрасывает получатель
    (у него своё)."""
    ordinary, kernel = _both(quarantine)
    generation = []
    parts = snapshot_stores(((ordinary, None), (kernel, None)), generation, attributed=True)
    return (ordinary.identity, generation[0],
            tuple((name, _decode(name, blob), _origin(origin), written)
                  for part in parts for name, (blob, written, origin) in part))


def _origin(raw):
    if not raw:
        return None
    try:
        return tuple(kernel_deserialize_value_non_atomic(raw))
    except SerializationError as error:
        raise GlobalStoreCorruptedError(f'автор записи глобальной переменной не сходится: {error}') from None


def mirror_apply(name, value, deleted, origin, generation, *, quarantine):
    """Применить изменение из волны или слепка (внутренний путь менеджера; решение к отчёту 1.15ж — вопрос 3): запись
    несёт автора — хранилище-источник — и его поколение, своё поколение не растёт (применённое обратно не едет).
    Удаление записи не оставляет: порядок удалений помнит упорядочиватель получателя."""
    folded = normalize_name(name)
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 0:
        raise ActRefusedTypeError(f'поколение изменения «{folded}» — неотрицательное целое, получено {generation!r:.40}')
    origin = kernel_serialize_value_non_atomic(tuple(origin))
    store = _route(quarantine, folded)
    hooks = _hooks(quarantine)
    previous = (False, None)
    if hooks is not None and hooks.want_previous:
        blob = store.read(folded)
        previous = (blob is not None, None if blob is None else _decode(folded, blob))
    if deleted:
        removed = store.remove(folded, after=None if hooks is None else
                               lambda was, _generation: was and _note(hooks, folded, None, True, None, previous))
        if removed and hooks is not None:
            hooks.wake()
        return removed
    store.write(folded, _encode(value), after=None if hooks is None else
                lambda _result, _generation: _note(hooks, folded, value, False, None, previous),
                origin=origin, origin_generation=generation)
    if hooks is not None:
        hooks.wake()
    return True


def read_batch(names, *, quarantine):
    """Согласованный снимок `((есть, значение), …)` по именам: замки кластеров — по возрастанию номеров."""
    if not isinstance(names, (list, tuple)):
        raise ActRefusedTypeError(f'read_batch ждёт список или кортеж имён, получено {type(names).__name__}')
    folded = tuple(normalize_name(name) for name in names)
    ordinary, kernel = _both(quarantine)
    plain = tuple(dict.fromkeys(name for name in folded if not is_kernel_name(name)))
    core = tuple(dict.fromkeys(name for name in folded if is_kernel_name(name)))
    requests = tuple((store, wanted) for store, wanted in ((ordinary, plain), (kernel, core)) if wanted)
    got = {}
    for part in snapshot_stores(requests):
        got.update(part)
    _read_noted(quarantine, act_names.GLOBAL_VAR_READ_BATCH_ACT_NAME, folded)
    out = []
    for name in folded:
        blob = got.get(name)
        out.append((False, None) if blob is None else (True, _decode(name, blob)))
    return tuple(out)


def _interlocked(name, quarantine, compute):
    """Interlocked над одной переменной (атомарность — write-замок кластера); вернуть предыдущее."""
    folded = normalize_name(name)
    _guard_write(folded)
    hooks = _hooks(quarantine)
    written = []

    def step(found, old_blob):
        written.clear()                                   # `step` зовётся до двух раз — верно последнее решение
        old = _decode(folded, old_blob) if found else None
        new, write = compute(old)
        if not write:
            return None, old
        written[:] = [new, found]
        return _encode(new), old

    def noted(previous, generation):
        if written:
            _note(hooks, folded, written[0], False, generation, (written[1], previous))
    previous = _route(quarantine, folded).update(folded, step, after=noted if hooks is not None else None,
                                                 advance=hooks is not None and hooks.mirrors(folded))
    if written and hooks is not None:
        hooks.wake()
    return previous


def add(name, delta, *, quarantine):
    """Прибавить (семантика `Meta`: не-число — 0, нецелое усекается); вернуть предыдущее."""
    step = coerce_to_int(delta)
    return _interlocked(name, quarantine, lambda old: (coerce_to_int(old) + step, True))


def increment(name, *, quarantine):
    return _interlocked(name, quarantine, lambda old: (coerce_to_int(old) + 1, True))


def decrement(name, *, quarantine):
    return _interlocked(name, quarantine, lambda old: (coerce_to_int(old) - 1, True))


def exchange(name, value, *, quarantine):
    """Заменить; вернуть предыдущее."""
    validate_value(value)
    return _interlocked(name, quarantine, lambda old: (value, True))


def compare_exchange(name, comparand, value, *, quarantine):
    """Заменить только при равенстве текущего `comparand` (нет переменной — текущее `None`); вернуть предыдущее."""
    validate_value(value)
    return _interlocked(name, quarantine, lambda old: (value, old == comparand))


# --- приватные акты ядра ---

def bypass_set(name, value, *, quarantine):
    """Запись в обход префиксного запрета (`kernel_set_global_variable_atomic`, пауза мира)."""
    _write(quarantine, normalize_name(name), value)
    return None


def _params(options, prefix):
    return {'cluster_bytes': options[prefix + 'cluster_bytes'], 'max_clusters': options[prefix + 'max_clusters'],
            'catalog_capacity': options[prefix + 'catalog_capacity'], 'reader_slots': options['reader_slots'],
            'writer_slots': options['writer_slots'], 'min_free': options['min_free_clusters'],
            'max_free': options['max_free_clusters'], 'long_hold': options['long_hold']}


def open_stores(segment, options, *, quarantine):
    """Корень (`segment=None`): убрать сирот, создать оба хранилища; ребёнок: подключиться по имени.
    → `(имя, идентичность обычного хранилища)` — идентичность едет в волнах зеркалирования (ТЗ 1.14 §1 п.16)."""
    if quarantine.contains(ORDINARY_KEY):
        raise GlobalStoreStateError('хранилище глобальных переменных уже подключено в этом процессе')
    found, hooks = quarantine.try_get(HOOKS_KEY)
    # Мир хранилища — ОС: тела актов и есть дверь во внешний мир, акт, зовущий акт `sys.*`, ушёл бы в рекурсию
    # (вердикт архитектора по вопросу 6 второго ревью: белый список — механики менеджера актов).
    world = os_world()
    if segment is None:
        cleanup_orphans(world)
        base = f'fm{os.getpid():x}_{secrets.token_hex(3)}'
        ordinary = GlobalStore.create(base, KIND_ORDINARY, _params(options, ''), world)
        try:
            kernel = GlobalStore.create(base, KIND_KERNEL, _params(options, KERNEL_PREFIX), world)
        except BaseException:
            ordinary.close()
            raise
    else:
        base = segment
        ordinary = GlobalStore.attach(base, KIND_ORDINARY, world)
        try:
            kernel = GlobalStore.attach(base, KIND_KERNEL, world)
        except BaseException:
            ordinary.close()
            raise
    kernel.share_generation(ordinary)
    if found:
        ordinary.hooks = kernel.hooks = hooks
        hooks.adopt_stores((ordinary.identity, kernel.identity))
    quarantine.set(ORDINARY_KEY, ordinary)
    quarantine.set(KERNEL_KEY, kernel)
    if segment is None:
        kernel.write(PAUSE_NAME, _encode(False))           # первый ядерный флаг есть с порога: пауза снята
    return (base, ordinary.identity)


def maintain(*, quarantine):
    """Фон корня: обслуживание пула обоих хранилищ → `(создано, снесено)`."""
    created = removed = 0
    for key in (ORDINARY_KEY, KERNEL_KEY):
        store = _store(quarantine, key)
        if store.is_root:
            made, gone = store.maintain()
            created += made
            removed += gone
    return (created, removed)


def close_stores(*, quarantine):
    """Отключиться (корень — снести сегменты и файл замков)."""
    closed = 0
    for key in (KERNEL_KEY, ORDINARY_KEY):
        found, store = quarantine.try_remove(key)
        if found:
            store.close()
            closed += 1
    return closed


def stats(*, quarantine):
    """Снимок обоих хранилищ для отладочной панели."""
    return {kind: _store(quarantine, key).stats() for kind, key in (('ordinary', ORDINARY_KEY), ('kernel', KERNEL_KEY))}


# --- паспорта ---

def _spec(name, body, description, arguments=(), kind=KIND_ATOMIC, visibility=PUBLIC):
    from kernel.acts.builtin.providers import ActSpec
    return ActSpec(name, body, CATEGORIES, arguments, SYNC, description, kind, visibility)


_NAME = ActArgument('name', kind='str', description='имя переменной (без учёта регистра)')
_VALUE = ActArgument('value', description='значение из набора концепта 040')


def _acts(kernel=None):
    return (
        _spec(act_names.GLOBAL_VAR_GET_ACT_NAME, get, 'значение глобальной переменной', (_NAME,)),
        _spec(act_names.GLOBAL_VAR_TRY_GET_ACT_NAME, try_get, '(есть, значение) глобальной переменной', (_NAME,)),
        _spec(act_names.GLOBAL_VAR_SET_ACT_NAME, set_value, 'записать глобальную переменную', (_NAME, _VALUE)),
        _spec(act_names.GLOBAL_VAR_EXISTS_ACT_NAME, exists, 'есть ли глобальная переменная', (_NAME,)),
        _spec(act_names.GLOBAL_VAR_DELETE_ACT_NAME, delete, 'удалить глобальную переменную → было ли', (_NAME,)),
        _spec(act_names.GLOBAL_VAR_KEYS_ACT_NAME, keys, 'имена всех глобальных переменных'),
        _spec(act_names.GLOBAL_VAR_PAIRS_ACT_NAME, pairs, 'пары (имя, значение) всех глобальных переменных'),
        _spec(act_names.GLOBAL_VAR_INCREMENT_ACT_NAME, increment, '+1 → предыдущее', (_NAME,)),
        _spec(act_names.GLOBAL_VAR_DECREMENT_ACT_NAME, decrement, '−1 → предыдущее', (_NAME,)),
        _spec(act_names.GLOBAL_VAR_ADD_ACT_NAME, add, '+delta → предыдущее', (_NAME, ActArgument('delta', kind='number'))),
        _spec(act_names.GLOBAL_VAR_EXCHANGE_ACT_NAME, exchange, 'заменить → предыдущее', (_NAME, _VALUE)),
        _spec(act_names.GLOBAL_VAR_COMPARE_EXCHANGE_ACT_NAME, compare_exchange, 'заменить при равенстве → предыдущее',
              (_NAME, ActArgument('comparand'), _VALUE)),
        _spec(act_names.GLOBAL_VAR_READ_BATCH_ACT_NAME, read_batch, 'согласованный снимок значений по именам',
              (ActArgument('names', kind='list'),)),
        _spec(act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME, bypass_set, 'запись в обход префиксного запрета (ядро)', (_NAME, _VALUE),
              visibility=PRIVATE),
        _spec(act_names.GLOBAL_VAR_OPEN_ACT_NAME, open_stores, 'создать (корень) или подключить хранилища',
              (ActArgument('segment'), ActArgument('options', kind='dict')), kind=KIND_BARE, visibility=PRIVATE),
        _spec(act_names.GLOBAL_VAR_MAINTAIN_ACT_NAME, maintain, 'обслуживание пула кусков (корень)', kind=KIND_BARE,
              visibility=PRIVATE),
        _spec(act_names.GLOBAL_VAR_CLOSE_ACT_NAME, close_stores, 'отключить хранилища (корень — снести)', kind=KIND_BARE,
              visibility=PRIVATE),
        _spec(act_names.GLOBAL_VAR_MIRROR_SNAPSHOT_ACT_NAME, mirror_snapshot,
              'слепок для зеркала: (хранилище, поколение, записи с автором) одним захватом', visibility=PRIVATE),
        _spec(act_names.GLOBAL_VAR_MIRROR_APPLY_ACT_NAME, mirror_apply,
              'применить изменение из волны или слепка: с автором и его поколением',
              (_NAME, _VALUE, ActArgument('deleted'), ActArgument('origin', kind='list'), ActArgument('generation')),
              visibility=PRIVATE),
        _spec(act_names.GLOBAL_VAR_STATS_ACT_NAME, stats, 'снимок хранилищ для отладочной панели', visibility=PRIVATE),
        _spec(act_names.GLOBAL_VAR_PAUSE_OBSERVE_ACT_NAME, pause_observe,
              'флаг паузы мира своего хранилища; переход — в рабочие часы процесса → (флаг, переход)',
              visibility=PRIVATE),
    )


#: Паспорта актов домена — функция (как у `sys`): `ActSpec` живёт в `providers`, который импортирует нас.
ACTS = _acts
