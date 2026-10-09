# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель мирового лока (арх 040 §5б; навык `kernel-lock` §7–§9; записка `design_snapshots_and_world_lock.md` §1):
грант-токен, типы волн, ошибки.

Все служебные сообщения лока — волны рассылки 1.14 с типами `world_lock.*` (записка §1.1): новых видов объектов
канала нет, доставку и пересылку делает механика рассылки, дедуп по номеру волны гасит эхо. Нагрузка волны — словарь
значений 078 с ключами ниже.
"""
import dataclasses

#: Длина значения грант-токена: 16 случайных байт процесса-просителя (как номер волны).
TOKEN_BYTES = 16

WAVE_REQUEST = 'world_lock.request'      # проситель → арбитр: token, deadline, world
WAVE_GRANT = 'world_lock.grant'          # арбитр → проситель: token
WAVE_RELEASE = 'world_lock.release'      # держатель гранта → арбитр: token
WAVE_FREEZE = 'world_lock.freeze'        # инициатор → каждый мир: token, self_release («замри»)
WAVE_FROZEN = 'world_lock.frozen'        # мир → инициатор: token, world, children («залочился»)
WAVE_DO = 'world_lock.do'                # инициатор → каждый мир: token, operation, arguments («делай X»)
WAVE_DONE = 'world_lock.done'            # мир → инициатор: token, world, result | error
WAVE_THAW = 'world_lock.thaw'            # инициатор → каждый мир: token («отомри»)
WAVE_THAWED = 'world_lock.thawed'        # мир → инициатор: token, world («разлочился»)
WAVE_EXPIRED = 'world_lock.expired'      # мир, отпустивший сам: token, world («отмер по таймауту»)
WAVE_WITHDRAW = 'world_lock.withdraw'    # проситель → арбитр: token (не дождался гранта — отзыв запроса, ТЗ §1 п.30)
WAVE_KINDS = (WAVE_REQUEST, WAVE_GRANT, WAVE_RELEASE, WAVE_FREEZE, WAVE_FROZEN, WAVE_DO, WAVE_DONE, WAVE_THAW,
              WAVE_THAWED, WAVE_EXPIRED, WAVE_WITHDRAW)

KEY_TOKEN = 'token'
KEY_DEADLINE = 'deadline'
KEY_WORLD = 'world'
KEY_CHILDREN = 'children'
KEY_SELF_RELEASE = 'self_release'
KEY_OPERATION = 'operation'
KEY_ARGUMENTS = 'arguments'
KEY_RESULT = 'result'
KEY_ERROR = 'error'

#: Имя операции держателя замка на время «замри» (видно в `kernel.lock.current_operation()` и диагностике).
FREEZE_OPERATION = 'world_lock.freeze'


class WorldLockError(RuntimeError):
    """Общая ошибка мирового лока; наследники — диагностируемые частные случаи."""


class WorldLockNestedError(WorldLockError):
    """Вложенный захват: проситель уже держит грант (арх 040 §5б: вложенные захваты запрещены)."""


class WorldLockTokenError(WorldLockError):
    """Токен не выдан этому миру, протух или уже отдан: освобождение или операция с чужим токеном."""


class WorldLockTimeoutError(WorldLockError):
    """Проситель не дождался гранта за свой таймаут очереди (ТЗ 1.15 §1 п.30); запрос у арбитра отозван."""


class WorldLockAbortedError(WorldLockError):
    """Исполнительная фаза отменена: не все миры подтвердили «замри» к дедлайну; X не исполнялся нигде."""

    def __init__(self, text, missing=()):
        super().__init__(text)
        self.missing = tuple(missing)


@dataclasses.dataclass(frozen=True, slots=True)
class GrantToken:
    """Грант арбитра: значение (16 байт) и дедлайн операции — длительность в секундах от момента выдачи."""

    value: bytes
    deadline: float

    def __post_init__(self):
        if type(self.value) is not bytes or len(self.value) != TOKEN_BYTES:
            raise ValueError(f'значение токена — {TOKEN_BYTES} байт, получено {self.value!r:.40}')
        if not isinstance(self.deadline, (int, float)) or isinstance(self.deadline, bool) or self.deadline <= 0:
            raise ValueError(f'дедлайн операции — положительные секунды, получено {self.deadline!r}')
        object.__setattr__(self, 'deadline', float(self.deadline))
