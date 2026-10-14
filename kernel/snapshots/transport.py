# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объекты подсистемы снимков, едущие по каналам миров (ТЗ 1.15 §2.7; записка `design_snapshots_and_world_lock.md`
§9.2, §9.4): команда каскада `CaptureCommand` (родитель → зеркало в дочернем мире), кадр ребёнка `ChildFrame` (вверх),
снимок ребёнку `ApplySnapshot` (в поле заказа комнаты — «снимок при старте»; сам по себе — горячая загрузка).

Раскладка в записи 078 и регистрация видов (зона 0x0400) — `kernel/channels/kinds.py`: канал решает, чьё это
(ядерные — команда и кадр, владельческий — снимок), смысл — здесь. Раскладка одна, совместимости нет (ТЗ п.32).
"""
import dataclasses

from kernel.channels.identity import WorldIdentity, check_world_identity
from kernel.channels.scopes import REQUEST_ID_BYTES
from kernel.snapshots.model import (ACTION_CAPTURE, ACTION_CREATE, ACTION_RELEASE, ACTION_UPDATE, ACTIONS,
                                    COHERENCE_AFTER_TIMEOUT, FRAME_I, FRAME_KINDS, REQUEST_ANY, REQUEST_FULL, REQUESTS)
from kernel.snapshots.settings import CaptureSettings, LoadParams

#: Вид ящика ответа на горячую загрузку (номер запроса едет в самом `ApplySnapshot`, ответ ребёнка — `WorldReply`).
APPLY_SNAPSHOT_REPLY = 'snapshots.apply_snapshot'
#: Длина пометки замера (токен мирового лока) у кадра ребёнка под freeze.
FREEZE_TOKEN_BYTES = 16


@dataclasses.dataclass(frozen=True, slots=True)
class ApplySnapshot:
    """Снимок ребёнку (записка §9.4): в поле заказа — «снимок при старте» (бутстрап вместо создания корневой зовёт
    загрузку), сам по себе — горячая загрузка живому миру. Байты I-кадра, байты хвоста P, коллекция тел «знак → байты |
    путь» (`None` — тела вложены), параметры загрузки. Горячая загрузка — запрос с ответом (записка
    `design_bootstrap_and_run.md` §3, вердикт 1(в)): номер запроса и инициатор, по ним ребёнок отвечает `WorldReply`
    «применил» или «отказ: причина»; у снимка при старте их нет — исход старта виден по самому ребёнку."""

    i_frame: bytes
    p_frames: tuple = ()
    bodies: dict | None = None
    params: LoadParams = dataclasses.field(default_factory=LoadParams)
    request_id: bytes | None = None
    initiator: WorldIdentity | None = None

    def __post_init__(self):
        if type(self.i_frame) is not bytes:
            raise TypeError(f'I-кадр снимка — байты, получено {type(self.i_frame).__name__}')
        if not isinstance(self.p_frames, tuple) or not all(type(frame) is bytes for frame in self.p_frames):
            raise TypeError('хвост P снимка — кортеж байтов кадров')
        if self.bodies is not None and (not isinstance(self.bodies, dict) or not all(
                isinstance(token, str) and (type(value) is bytes or isinstance(value, str))
                for token, value in self.bodies.items())):
            raise TypeError('коллекция тел — словарь «знак (текст) → байты | путь к файлу» либо None')
        if not isinstance(self.params, LoadParams):
            raise TypeError(f'параметры загрузки — LoadParams, получено {type(self.params).__name__}')
        if (self.request_id is None) != (self.initiator is None):
            raise ValueError('номер запроса и инициатор горячей загрузки — оба или ни одного')
        if self.request_id is not None:
            if type(self.request_id) is not bytes or len(self.request_id) != REQUEST_ID_BYTES:
                raise ValueError(f'номер запроса — {REQUEST_ID_BYTES} байт, получено {self.request_id!r:.40}')
            object.__setattr__(self, 'initiator', check_world_identity(self.initiator, 'инициатор горячей загрузки'))

    @property
    def awaits_reply(self):
        """Горячая загрузка, ждущая ответа (у снимка при старте номера нет)."""
        return self.request_id is not None


@dataclasses.dataclass(frozen=True, slots=True)
class CaptureCommand:
    """Команда сквозного контекста дочернему миру (ТЗ 1.15 §2.7; записка §9.2): `context_id` — id контекста
    **родителя** (ключ зеркала), `action` — `ACTION_*`; у `create` — `settings` (зеркальные `CaptureSettings`), у
    `capture` — `request` (`REQUEST_*`) и подсказка когерентности, у `update` — словарь меняемых настроек."""

    context_id: str
    action: str
    settings: CaptureSettings | None = None
    request: str | None = None
    changes: dict | None = None
    coherence: str | None = None

    def __post_init__(self):
        if not isinstance(self.context_id, str) or not self.context_id:
            raise ValueError('id контекста — непустая строка')
        if self.action not in ACTIONS:
            raise ValueError(f'действие команды каскада — одно из {ACTIONS}, получено {self.action!r}')
        if self.settings is not None and not isinstance(self.settings, CaptureSettings):
            raise TypeError(f'настройки зеркала — CaptureSettings, получено {type(self.settings).__name__}')
        if self.action == ACTION_CREATE and self.settings is None:
            raise ValueError('команда «создать» несёт настройки зеркального контекста')
        if self.action == ACTION_CAPTURE and self.request not in REQUESTS:
            raise ValueError(f'команда «снять» несёт запрос — одно из {REQUESTS}, получено {self.request!r}')
        if self.action != ACTION_CAPTURE and self.request is not None:
            raise ValueError(f'запрос кадра — только у команды «снять», не у «{self.action}»')
        if self.changes is not None and (not isinstance(self.changes, dict)
                                         or not all(isinstance(name, str) for name in self.changes)):
            raise TypeError('изменения настроек — словарь «имя → значение»')
        if self.action == ACTION_UPDATE and not self.changes:
            raise ValueError('команда «обновить» несёт непустой словарь меняемых настроек')
        if self.coherence not in (None, COHERENCE_AFTER_TIMEOUT):
            raise ValueError(f'подсказка когерентности — None или {COHERENCE_AFTER_TIMEOUT!r}, получено {self.coherence!r}')


@dataclasses.dataclass(frozen=True, slots=True)
class ChildFrame:
    """Кадр ребёнка вверх (ТЗ 1.15 §1 п.22; записка §9.2): id родительского контекста, вид, номер, база, байты кадра
    целиком (вырожденный P — 4 байта `EMPTY_MAGIC`); `token` — пометка замера под freeze (токен лока) либо `None`."""

    context_id: str
    kind: str
    number: int
    base: int | None
    data: bytes
    token: bytes | None = None

    def __post_init__(self):
        if not isinstance(self.context_id, str) or not self.context_id:
            raise ValueError('id контекста — непустая строка')
        if self.kind not in FRAME_KINDS:
            raise ValueError(f'вид кадра — одно из {FRAME_KINDS}, получено {self.kind!r}')
        if type(self.number) is not int or self.number < 1:
            raise ValueError(f'номер кадра — целое ≥ 1, получено {self.number!r}')
        if self.kind == FRAME_I:
            if self.base is not None:
                raise ValueError('у I-кадра базы нет')
        elif type(self.base) is not int or self.base < 0:
            raise ValueError(f'база P-кадра — целое ≥ 0, получено {self.base!r}')
        if type(self.data) is not bytes:
            raise TypeError(f'байты кадра — bytes, получено {type(self.data).__name__}')
        if self.token is not None and (type(self.token) is not bytes or len(self.token) != FREEZE_TOKEN_BYTES):
            raise ValueError(f'пометка замера — {FREEZE_TOKEN_BYTES} байт токена либо None')

__all__ = ['APPLY_SNAPSHOT_REPLY', 'ApplySnapshot', 'CaptureCommand', 'ChildFrame', 'FREEZE_TOKEN_BYTES', 'ACTION_CREATE', 'ACTION_CAPTURE',
           'ACTION_UPDATE', 'ACTION_RELEASE', 'ACTIONS', 'REQUEST_ANY', 'REQUEST_FULL', 'REQUESTS',
           'COHERENCE_AFTER_TIMEOUT']
