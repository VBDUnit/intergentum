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
#: Волна заявки корню на толстый кусок (ТЗ 1.14 §2.8): ребёнок хранилища → корень хранилища.
FAT_REQUEST_WAVE = 'globals.fat_request'


def mirror_wave_payload(store, name, value=None, deleted=False):
    """Нагрузка волны зеркалирования: идентичность хранилища-источника `(имя, pid корня, жетон)`, имя (casefold),
    значение или признак удаления."""
    return {'store': tuple(store), 'name': name, 'value': None if deleted else value, 'deleted': bool(deleted)}


def fat_request_payload(store, pid, token, need):
    """Нагрузка волны заявки на толстый кусок: хранилище, личность заявителя (pid + жетон старта), байт нагрузки."""
    return {'store': tuple(store), 'pid': pid, 'token': token, 'need': need}
