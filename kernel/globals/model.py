# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Событие менеджера глобальных переменных (арх 040 §5.3; каталог событий, строка 12; реестр имён — арх 050)."""
import dataclasses

from kernel.events import SCOPE_OUTSIDE_LOCK, EventPayload, declare_event_kind

#: Одно событие на запись и удаление: эмит задачей после акта, вне замков кластера и вне `KernelLock`.
GLOBAL_VAR_CHANGED = declare_event_kind('global_var_changed_non_atomic', SCOPE_OUTSIDE_LOCK,
                                        'глобальная переменная изменена или удалена (после акта, вне замков)')


#: Чтения — по настройке `globals_read_events` (выкл): для отладки и аудита (вердикт 1.8, вопрос 8).
GLOBAL_VAR_READ = declare_event_kind('global_var_read_non_atomic', SCOPE_OUTSIDE_LOCK,
                                     'глобальные переменные прочитаны (после акта чтения, вне замков; по настройке)')


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class GlobalVarReadPayload(EventPayload):
    """Какой акт чтения (`global.var.get` …) и какие имена он читал (casefold; у `keys`/`pairs` — пусто: читал всё)."""

    act: str = ''
    names: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class GlobalVarChangedPayload(EventPayload):
    """Имя (casefold), новое значение или метка удаления; старое — только при настройке `globals_old_value_in_event`.

    Инициатор (модуль, чей акт записал) — поле базы `initiator`: эмит идёт в его кадре контекста действия."""

    name: str = ''
    value: object = None
    deleted: bool = False
    previous: object = None
    has_previous: bool = False


#: Волна зеркалирования глобальных (ТЗ 1.14 §1 п.16; записка `design_process_rooms.md` §6): изменение в хранилище
#: одного мира — всем остальным; применяют только миры с другим хранилищем (контейнер со своим сегментом).
MIRROR_WAVE = 'global_var_changed'
#: Запрос корню хранилища на толстый кусок (ТЗ 1.15е §2.11; раньше — волна): адресно миру-корню хранилища
#: (его идентичность вычислима из идентичности хранилища: pid корня — её часть), поточный обработчик у корня с
#: отложенным ответчиком, ответ — статус слота доски после обслуживания; сама доска — в сегменте, как и была.
FAT_REQUEST = 'globals.fat'
#: Запрос слепка зеркала у корня хранилища-источника (ТЗ 1.15ж, пакет 6.6): дыра в нумерации волн, не закрывшаяся за
#: срок `globals_mirror_gap_timeout`, и страховка контейнера после старта. Нагрузка — `{store, since}` (`since` —
#: последнее поколение, которое получатель уже покрыл, или `None`); ответ — `{store, generation, pairs}`, где `pairs`
#: — `None`, если у источника с `since` ничего нового.
GLOBALS_SNAPSHOT_REQUEST = 'globals.snapshot'
KEY_SINCE = 'since'
KEY_GENERATION = 'generation'
KEY_PAIRS = 'pairs'
KEY_STORE = 'store'
#: Что отвечающий уже применил от чужих источников: `((хранилище, поколение), …)` (решение к отчёту 1.15ж, вопрос 3).
KEY_FRONTIERS = 'frontiers'
KEY_PID = 'pid'
KEY_TOKEN = 'token'
KEY_NEED = 'need'
#: Ответ корня на заявку: кусок готов / отказ / заявка не обслужена этим проходом (повтор уже в работе, заявитель
#: мёртв) — заявитель в любом случае смотрит доску.
FAT_ANSWER_READY = 'ready'
FAT_ANSWER_REFUSED = 'refused'
FAT_ANSWER_PENDING = 'pending'


def mirror_wave_payload(store, name, value=None, deleted=False, *, generation):
    """Нагрузка волны зеркалирования: идентичность хранилища-источника `(имя, pid корня, жетон)`, имя (casefold),
    значение или признак удаления, поколение зеркала источника после изменения (ТЗ 1.15ж, пакет 6.6)."""
    check_generation(generation, 'поколение волны зеркала')
    return {'store': tuple(store), 'name': name, 'value': None if deleted else value, 'deleted': bool(deleted),
            'generation': generation}


def check_generation(value, what):
    """Поколение зеркала — неотрицательное целое (не `bool`); иное — `TypeError` с именем поля."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TypeError(f'{what} — неотрицательное целое, получено {value!r:.40}')
    return value


def store_root_identity(store):
    """Идентичность мира-корня хранилища `(имя, pid корня, жетон)` — та же тройка плюс pid корня (идентичность мира
    — идентичность его хранилища плюс собственный pid, `KernelChannelManager.world_identity`)."""
    store = tuple(store)
    return store + (store[1],)
