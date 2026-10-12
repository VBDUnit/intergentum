# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель мирового лока (арх 040 §5б; навык `kernel-lock` §7–§9; записка `design_snapshots_and_world_lock.md` §1, §10):
грант-токен, виды запросов, ошибки.

С 1.15е (ТЗ §2.7) служебные сообщения лока — запросы слоя запросов (`WorldRequest` / `WorldReply`), не волны: «замри»,
«делай X», «отомри» — охватом «всё дерево» с ответами «залочился» / «сделано» / «разлочился» и переписью по
`forwarded`; запрос гранта, освобождение и отзыв — адресно корню с ответом арбитра (грант — отложенный ответ на
запрос); «отмер» — адресно инициатору без ответа. Нагрузка запроса — словарь значений 078 с ключами ниже.
"""
import dataclasses

#: Длина значения грант-токена: 16 случайных байт процесса-просителя (как номер запроса).
TOKEN_BYTES = 16
#: Потолок декоратора носителей класса `_long_atomic`: собственный дедлайн операции несёт токен и соблюдается
#: ожиданиями фазы; потолок — страховка от бесконечности, как у любого `_long_atomic`. Здесь, а не в менеджере:
#: носители других подсистем (снимки) берут его без импорта менеджера — иначе кольцо импортов через каналы.
CARRIER_DEADLINE_CEILING = 3600.0

KIND_REQUEST = 'world_lock.request'      # проситель → арбитр: token, deadline, world; ответ — грант (отложенный)
KIND_RELEASE = 'world_lock.release'      # держатель гранта → арбитр: token; ответ — подтверждение | ошибка
KIND_WITHDRAW = 'world_lock.withdraw'    # проситель → арбитр: token (не дождался гранта — отзыв, ТЗ §1 п.30)
KIND_FREEZE = 'world_lock.freeze'        # инициатор → каждый мир: token, self_release; ответ — «залочился»
KIND_DO = 'world_lock.do'                # инициатор → каждый мир: token, operation, arguments; ответ — «сделано»
KIND_THAW = 'world_lock.thaw'            # инициатор → каждый мир: token; ответ — «разлочился»
KIND_EXPIRED = 'world_lock.expired'      # мир, отпустивший сам → инициатор: token, world (без ответа)
REQUEST_KINDS = (KIND_REQUEST, KIND_RELEASE, KIND_WITHDRAW, KIND_FREEZE, KIND_DO, KIND_THAW, KIND_EXPIRED)

KEY_TOKEN = 'token'
KEY_DEADLINE = 'deadline'
KEY_WORLD = 'world'
KEY_SELF_RELEASE = 'self_release'
KEY_OPERATION = 'operation'
KEY_ARGUMENTS = 'arguments'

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


class NotFrozenError(WorldLockError):
    """«Делай X» или «отомри» пришли в мир, который этим токеном не замер: честный отказ вместо молчания (1.15е §2.7),
    чтобы перепись инициатора не ждала его до дедлайна."""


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
