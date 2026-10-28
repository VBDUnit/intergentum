# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelWorldLockManager` — мировой лок (арх 040 §5б; навык `kernel-lock` §7–§9; ТЗ 1.15 §2.2, ТЗ 1.15е §2.7;
записка `design_snapshots_and_world_lock.md` §1, §10).

Обобщение процессных `KernelLock` над деревом миров: подготовительная фаза — асинхронная (грант у арбитра корня,
ожидание живым), исполнительная — синхронная под своим замком в четыре такта: «замри» → все «залочились» → «делай X»
→ все «сделали» → «отомри» → все «разлочились». Транспорт — слой запросов (1.15е): такты — запросы охватом «всё
дерево» с переписью по `forwarded`, грант-запросы — адресно корню; инициатор ждёт поточной тропой ящика запросов
(`request_from_thread`, луп стоит намеренно); «замри» / «делай X» / «отомри» принимает поточный обработчик в потоке
читателя канала и отдаёт потоку-держателю (`ack_thread.py`); грант — отложенный ответ арбитра.
"""
import asyncio
import collections
import dataclasses

from kernel import system_acts
from kernel.atomic import atomic_operation, long_atomic_operation
from kernel.channels.errors import ChannelError, ReplyError, error_text
from kernel.channels.identity import check_world_identity
from kernel.channels.scopes import SCOPE_ROOT, SCOPE_TREE, SCOPE_WORLD
from kernel.entities.identifiers import Identifier
from kernel.entities.random import process_random_bytes
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from kernel.tasks import schedule_or_defer_detached_kernel_task, spawn_detached_kernel_task, stop_kernel_timer_async
from kernel.world_lock.ack_thread import COMMAND_DO, COMMAND_NOTE, COMMAND_THAW, FreezeHolder
from kernel.world_lock.arbiter import Arbiter
from kernel.world_lock.model import (CARRIER_DEADLINE_CEILING, KEY_ARGUMENTS, KEY_DEADLINE, KEY_OPERATION, KEY_SELF_RELEASE, KEY_TOKEN,
                                     KEY_WORLD, KIND_DO, KIND_EXPIRED, KIND_FREEZE, KIND_RELEASE, KIND_REQUEST,
                                     KIND_THAW, KIND_WITHDRAW, TOKEN_BYTES, GrantToken, NotFrozenError,
                                     WorldLockAbortedError, WorldLockError, WorldLockNestedError,
                                     WorldLockTimeoutError, WorldLockTokenError)
from sync.atomic import Atomic
from sync.collections_rw import ReadWriteDict
from sync.mailbox import Mailbox
from sync.tasks import TaskHandle
from sync.threads import spawn_thread
from sync.timers import AsyncPeriodicTimer

#: Операция «есть ли активности» по текстам идентификаторов — первый носитель мирового лока (040 §5б).
OPERATION_EXISTS_MANY = 'activities.exists_many'
#: Итог исполнительной фазы: `done` — `{идентичность мира: (результат, ошибка)}` без своего мира, `missing` —
#: перечень миров без «сделано» (источники молчавших каналов и идентичности замерших, но не ответивших),
#: `local_result` — итог локальной части инициатора (`None`, если её не было).
LockedOutcome = collections.namedtuple('LockedOutcome', 'done missing local_result')
#: Ошибки арбитра, которые проситель получает текстом в ответе и поднимает своим классом.
_REPLY_ERRORS = {cls.__name__: cls for cls in (WorldLockNestedError, WorldLockTokenError, NotFrozenError)}


def _check_seconds(name, value, what):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        raise ValueError(f'{what} ({name}) — положительные секунды, получено {value!r}')


def _payload_world(payload):
    """Мир из нагрузки запроса лока: на проводе текст (вердикт 2.11) — внутри `WorldIdentity`; нет — `None`."""
    world = payload.get(KEY_WORLD)
    return None if world is None else check_world_identity(world, 'мир в нагрузке лока')


def _world_text(world):
    return check_world_identity(world, 'мир').text


class _LocalGrant:
    """Проситель-корень ждёт грант у своего же арбитра без запросов и задач (040 §5б: корень сам себе — вырожденный
    вызов арбитра): ответчик, кладущий грант в почтовый ящик просителя."""

    __slots__ = ('_box',)

    def __init__(self, box):
        self._box = box

    def reply(self, result=None, *, error=None, forwarded=0):
        self._box.post(error if error is not None else result)


def _raise_reply_error(error, default=WorldLockError):
    """Ошибка мира из ответа — своим классом, если он известен лока; иначе общей."""
    text = str(error)
    name, _sep, _rest = text.partition(':')
    raise _REPLY_ERRORS.get(name, default)(text)


class KernelWorldLockManager(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'world_lock')
        settings = kernel.settings
        self._grant_deadline = settings.world_lock_grant_deadline
        self._margin = settings.world_lock_expiry_margin
        self._ack_deadline = settings.world_lock_ack_deadline
        self._self_release = settings.world_lock_self_release
        self._arbiter = None
        self._timer = None
        self._grant = None                                  # GrantToken, который держит этот мир
        #: Момент получения гранта по своим монотонным часам (ТЗ 1.15ж, пакет 2.11: WL-06, вердикт 2.6): ребёнок
        #: оценивает протухание сам — операция после «дедлайн с момента гранта» отказывает, не ходя к арбитру.
        self._granted_at = None
        #: Захват идёт (между проверкой «уже держу» и гантом есть `await`): вторая корутина мира — вложенный захват.
        self._acquiring = False
        #: Ящик текущего такта исполнительной фазы: в него «отмер» мира кладёт ответ-ошибку за этот мир (WL-04).
        self._tact_box = None
        #: Корень: ответчики просителей, стоящих в очереди арбитра (значение токена → ответчик) — грант отвечает им.
        self._waiting = ReadWriteDict('world_lock.waiting')
        #: FreezeHolder на время «замри»; ставится и снимается CompareExchange — «замри» приходят из потоков
        #: читателей разных каналов (ТЗ 1.15ж, пакет 1.15: WL-05).
        self._holder = Atomic(None)
        self._initiating = None                             # значение токена идущей исполнительной фазы инициатора
        #: Закрытый реестр операций «делай X» (записка §1.7): имя → вызываемое над ядром и аргументами.
        self._operations = {OPERATION_EXISTS_MANY: self._exists_many}
        #: Имя операции → `children(arguments)`: аргументы «делай X» для пересылки детям (заполняется при старте подсистем).
        self._children_arguments = {}

    # --- жизнь ---

    def _start(self):
        channels = self._kernel.channels
        for kind, handler in ((KIND_REQUEST, self._on_request), (KIND_RELEASE, self._on_release),
                              (KIND_WITHDRAW, self._on_withdraw), (KIND_FREEZE, self._on_freeze),
                              (KIND_DO, self._on_do), (KIND_THAW, self._on_thaw)):
            channels.register_request_handler(kind, handler, threaded=True)
        channels.register_request_handler(KIND_EXPIRED, self._on_expired, threaded=True)
        if not channels.has_channel_up():
            self._arbiter = Arbiter()
            self._timer = AsyncPeriodicTimer(self._margin / 2, self._expire_tick_async, name='world_lock.expiry',
                                             sanity=self._kernel.is_alive, on_error=self._tick_failed)

    def _on_event_loop_attached(self, loop):
        if self._timer is not None:
            self._timer.start(loop, spawn=spawn_detached_kernel_task)
        return 0

    async def _shutdown_async(self):
        await stop_kernel_timer_async(self._kernel, self._timer)

    def _shutdown(self):
        if self._timer is not None:
            self._timer.stop()

    @property
    def kernel(self):
        return self._kernel

    @property
    def channels(self):
        return self._kernel.channels

    @property
    def is_arbiter(self):
        """Корень дерева (нет канала вверх с объектами) — арбитр грантов."""
        return self._arbiter is not None

    @property
    def world_identity(self):
        """Идентичность мира — одно место правды у менеджера каналов (1.15е §2.5): адрес лока, кадра и запросов."""
        return self._kernel.channels.world_identity

    def world_identity_value(self):
        return self._kernel.channels.world_identity_value()

    def note(self, severity, code, text):
        """Оповещение из потока-держателя (замок у него — вход реентерабельный) или из цикла."""
        if self._kernel.is_alive():
            self._notify(severity, code, text)

    def _tick_failed(self, error):
        self.note(SEVERITY_WARNING, 'world_lock.expiry_tick_failed', f'такт протухания грантов упал: {error!r}')

    # --- арбитр: атомарные операции под KernelLock корня ---

    @atomic_operation('world_lock.arbiter_request')
    def _arbiter_request_atomic(self, token_value, deadline, world):
        return self._arbiter.request(token_value, deadline, world, system_acts.monotonic())

    @atomic_operation('world_lock.arbiter_release')
    def _arbiter_release_atomic(self, token_value):
        return self._arbiter.release(token_value, system_acts.monotonic())

    @atomic_operation('world_lock.arbiter_withdraw')
    def _arbiter_withdraw_atomic(self, token_value):
        return self._arbiter.withdraw(token_value, system_acts.monotonic())

    @atomic_operation('world_lock.arbiter_expire')
    def _arbiter_expire_atomic(self):
        return self._arbiter.expire(system_acts.monotonic(), self._margin)

    async def _expire_tick_async(self, woken):
        if self._arbiter is None or self._arbiter.holder is None:
            return
        expired, following = self._arbiter_expire_atomic()
        if expired is not None:
            self.note(SEVERITY_WARNING, 'world_lock.grant_expired',
                      f'грант мирового лока {expired.hex()} протух: держатель не освободил его за дедлайн + запас '
                      f'{self._margin} с; грант ушёл следующему' if following is not None else
                      f'грант мирового лока {expired.hex()} протух: держатель не освободил его за дедлайн + запас '
                      f'{self._margin} с; очередь пуста')
            self._deliver_grant(following)

    def _deliver_grant(self, token_value):
        """Грант следующему: отложенный ответ на его запрос; просителя, отозвавшего запрос, уже нет — тишина."""
        if token_value is None:
            return
        found, responder = self._waiting.try_remove(token_value)
        if found:
            responder.reply(result=True)

    # --- двери: подготовительная фаза ---

    async def _ask_root_async(self, kind, payload, deadline):
        """Запрос арбитру корня адресно; ошибка арбитра — своим классом. Корень сам себе — вырожденный вызов арбитра
        без запросов (040 §5б): грант сразу либо ожидание в почтовом ящике просителя."""
        if self._arbiter is not None:
            return await self._ask_self_async(kind, payload, deadline)
        outcome = await self._kernel.channels.kernel_request_async(kind, payload, scope=SCOPE_ROOT, deadline=deadline)
        for result in outcome.replies.values():
            if isinstance(result, ReplyError):
                _raise_reply_error(result)
            return result
        return None

    async def _ask_self_async(self, kind, payload, deadline):
        token_value = payload[KEY_TOKEN]
        if kind == KIND_REQUEST:
            if self._arbiter_request_atomic(token_value, float(payload[KEY_DEADLINE]),
                                            check_world_identity(payload[KEY_WORLD], 'мир просителя')):
                return True
            box = Mailbox('world_lock.grant_wait', loop=asyncio.get_running_loop())
            self._waiting.set(token_value, _LocalGrant(box))
            try:
                if not await box.wait_async(lambda inbox: inbox.size() > 0, self._kernel.is_alive, deadline):
                    return None
            finally:
                self._waiting.try_remove(token_value)
            return box.drain()[0]
        if kind == KIND_RELEASE:
            self._deliver_grant(self._arbiter_release_atomic(token_value))
            return True
        self._waiting.try_remove(token_value)
        self._deliver_grant(self._arbiter_withdraw_atomic(token_value))
        return True

    async def kernel_world_lock_acquire_async(self, queue_timeout, deadline=None):
        """Захват мирового лока (арх 040 §5б): грант у арбитра корня — сразу или по очереди; ожидание — живым.
        `queue_timeout` — сколько секунд ждать гранта в очереди (обязателен, ТЗ §1 п.30: сколько готов стоять
        вызывающий, ядро не знает); не дождался — запрос отозван у арбитра, `WorldLockTimeoutError`.
        `deadline` — длительность операции под локом в секундах (умолчание — настройка `world_lock_grant_deadline`)."""
        _check_seconds('queue_timeout', queue_timeout, 'таймаут ожидания гранта в очереди')
        if deadline is None:
            deadline = self._grant_deadline
        _check_seconds('deadline', deadline, 'дедлайн операции под мировым локом')
        if self._grant is not None or self._acquiring:      # проверка и пометка — без `await` между ними (WL-07)
            raise WorldLockNestedError('вложенный захват мирового лока: этот мир уже держит грант или ждёт его '
                                       '(арх 040 §5б: вложенные захваты запрещены)')
        self._acquiring = True
        try:
            token = GrantToken(process_random_bytes(TOKEN_BYTES), float(deadline))
            granted = await self._ask_root_async(KIND_REQUEST, {KEY_TOKEN: token.value, KEY_DEADLINE: token.deadline,
                                                                KEY_WORLD: self.world_identity_value()},
                                                 float(queue_timeout))
            if not granted:
                await self._ask_root_async(KIND_WITHDRAW, {KEY_TOKEN: token.value}, self._ack_deadline)
                raise WorldLockTimeoutError(f'мировой лок: грант не получен за {queue_timeout} с ожидания в очереди '
                                            f'арбитра — запрос отозван (ТЗ 1.15 §1 п.30)')
            self._grant = token
            self._granted_at = system_acts.monotonic()
            return token
        finally:
            self._acquiring = False

    async def kernel_world_lock_release_async(self, token):
        """Освобождение мирового лока держателем; чужой или уже отданный токен — `WorldLockTokenError`."""
        self._check_own_token(token, expiry=False)        # протухший у себя — всё равно отдать арбитру
        self._grant = self._granted_at = None
        await self._ask_root_async(KIND_RELEASE, {KEY_TOKEN: token.value}, None)

    def _check_own_token(self, token, *, expiry=True):
        if not isinstance(token, GrantToken):
            raise WorldLockTokenError(f'грант-токен — GrantToken, получено {type(token).__name__}')
        if self._grant is None or self._grant.value != token.value:
            raise WorldLockTokenError('токен мирового лока не выдан этому миру, протух или уже отдан')
        if expiry and self._granted_at is not None and system_acts.monotonic() > self._granted_at + token.deadline:
            raise WorldLockTokenError(f'грант мирового лока протух по своим часам: дедлайн {token.deadline} с с '
                                      f'момента гранта вышел (WL-06) — операция под ним невозможна, отдай и захвати '
                                      f'заново')
        if self._arbiter is not None and self._arbiter.holder != token.value:
            self._grant = self._granted_at = None
            raise WorldLockTokenError('грант мирового лока протух у арбитра: операция под ним невозможна, '
                                      'захвати заново')

    # --- двери: носители операций ---

    @long_atomic_operation('world_lock.check_activities_exist', CARRIER_DEADLINE_CEILING)
    def kernel_check_activities_exist_long_atomic(self, activity_ids, grant_token=None):
        """Есть ли активности (арх 040 §5б): без токена — в этом мире под процессным замком; с токеном — по всему
        дереву под мировым локом (мир не подтвердил — операции не было: `WorldLockAbortedError`)."""
        ids = tuple(activity_ids)
        texts = tuple(item.value if isinstance(item, Identifier) else item for item in ids)
        for text in texts:
            if not isinstance(text, str) or not text:
                raise TypeError(f'идентификатор активности — Identifier или его текст, получено {text!r}')
        found = self._exists_many(texts)
        if grant_token is not None:
            outcome = self._run_locked(grant_token, OPERATION_EXISTS_MANY, list(texts))
            for world, (result, error) in outcome.done.items():
                if error is not None:
                    raise WorldLockError(f'мир {world}: проверка существования активностей упала: {error}')
                for text, flag in dict(result).items():
                    found[text] = found.get(text, False) or bool(flag)
        return {item: found[text] for item, text in zip(ids, texts)}

    @long_atomic_operation('world_lock.run_under', CARRIER_DEADLINE_CEILING)
    def kernel_run_under_world_lock_long_atomic(self, token, operation, arguments, *, local=None,
                                                abort_on_incomplete=True):
        """Исполнительная фаза мирового лока для носителя операции другой подсистемы ядра (снимок под замером,
        ТЗ 1.15ж, пакет 4.7: X-08): четыре такта по дереву под токеном гранта, `LockedOutcome`. `local(done, missing)`
        — часть инициатора после сбора «сделано» и до «отомри». Только ядру (`KERNEL_ONLY_DOORS`): модуль носит
        операции через свои двери-носители."""
        return self._run_locked(token, operation, arguments, local=local, abort_on_incomplete=abort_on_incomplete)

    def _exists_many(self, texts, token=None):
        return self._kernel.activities.kernel_activities_exist_by_text_atomic(tuple(texts))

    def register_operation(self, name, operation, *, children=None):
        """Операция «делай X» другой подсистемы ядра (записка §9.5: снимок под freeze) — `operation(arguments, token)`
        исполняется потоком-держателем под его замком; реестр закрыт для модулей, имя занято — ошибка. `children` —
        `children(arguments) → arguments` для пересылки детям: что мир передаёт ниже, решает операция (снимок
        укорачивает срок ожидания кадров на каждом уровне); без неё «делай X» уходит вниз как пришло."""
        if not isinstance(name, str) or not name:
            raise ValueError('имя операции мирового лока — непустая строка')
        if not callable(operation):
            raise TypeError(f'операция «{name}» мирового лока — вызываемое (аргументы, токен)')
        if children is not None and not callable(children):
            raise TypeError(f'аргументы детям операции «{name}» — вызываемое (аргументы) → аргументы')
        if name in self._operations:
            raise ValueError(f'операция «{name}» мирового лока уже зарегистрирована')
        self._operations[name] = operation
        if children is not None:
            self._children_arguments[name] = children

    def execute_operation(self, name, arguments, token=None):
        """Операция «делай X» по имени из закрытого реестра (записка §1.7); чужое имя — отказ с оповещением.
        `token` — байты токена замера (у держателя), по нему операция снимка помечает кадры."""
        operation = self._operations.get(name)
        if operation is None:
            self.note(SEVERITY_WARNING, 'world_lock.unknown_operation',
                      f'операция «{name}» мирового лока неизвестна этому миру: версии миров разошлись')
            raise WorldLockError(f'операция «{name}» неизвестна этому миру')
        return operation(arguments, token)

    # --- исполнительная фаза инициатора (под своим KernelLock, из тела носителя класса _long_atomic) ---

    def _tact(self, kind, payload, deadline, reply=True):
        """Такт исполнительной фазы: запрос дереву поточной тропой (луп стоит намеренно); ящик такта — на время такта
        у менеджера: «отмер» мира кладёт в него ответ-ошибку за этот мир (WL-04, вердикт 2.5)."""
        try:
            return self._kernel.channels.request_from_thread(kind, payload, scope=SCOPE_TREE,
                                                             deadline=max(0.0, deadline), reply=reply,
                                                             on_box=self._set_tact_box)
        finally:
            self._tact_box = None

    def _set_tact_box(self, box):
        self._tact_box = box

    def _run_locked(self, token, operation, arguments, *, local=None, abort_on_incomplete=True):
        """Четыре такта по дереву; вернуть `LockedOutcome`: ответы миров без своего, перечень миров без «сделано» и
        итог локальной части. `local(done, missing)` — вызываемое инициатора, исполняется **после** сбора «сделано»
        и **до** «отомри» (снимок: кадры детей уже в журнале, дети ещё стоят). `abort_on_incomplete` — свойство
        операции (ТЗ 1.15 §1 п.37): неполный первый такт отменяет её (`WorldLockAbortedError`, «отомри»
        подтвердившим) либо нет — «делай X» уходит замершим, неответившие — в перечень, «отомри» — всем."""
        self._check_own_token(token)
        if self._initiating is not None:
            raise WorldLockError('исполнительная фаза мирового лока уже идёт в этом мире')
        if not self._kernel.channels.world_channels():
            return LockedOutcome({}, (), local({}, ()) if local is not None else None)
        granted_at = self._granted_at if self._granted_at is not None else system_acts.monotonic()
        self._initiating = token.value
        try:
            freeze = self._tact(KIND_FREEZE, {KEY_TOKEN: token.value, KEY_SELF_RELEASE: self._self_release},
                                self._ack_deadline)
            frozen = tuple(world for world, result in freeze.replies.items() if not isinstance(result, ReplyError))
            # Ответ-ошибка на «замри» — не подтверждение (WL-01): отказавший мир — как неответивший, с причиной.
            refused = {world: str(result) for world, result in freeze.replies.items() if isinstance(result, ReplyError)}
            # Мир в перечнях — источником канала, по которому пришёл его ответ, тем же словом, что каналы без доклада:
            # по нему инициатор адресует опоздавшему «полный» (ТЗ 1.15ж, пакет 4.8); без источника — текстом.
            def name(world):
                return freeze.sources.get(world) or _world_text(world)
            if (freeze.missing or freeze.pending or refused) and abort_on_incomplete:
                self._tact(KIND_THAW, {KEY_TOKEN: token.value}, 0.0, reply=False)
                refusals = '; '.join(f'{_world_text(world)}: {reason}' for world, reason in refused.items())
                text = (f'мировой лок: за {self._ack_deadline} с не подтвердили «замри» '
                        f'{len(freeze.missing) + freeze.pending + len(refused)} мир(ов); каналы без доклада: '
                        f'{list(freeze.missing)}; отказали: {refusals or "никто"}; '
                        f'операция «{operation}» отменена, подтвердившим послано «отомри»')
                self.note(SEVERITY_WARNING, 'world_lock.aborted', text)
                raise WorldLockAbortedError(text, missing=tuple(freeze.missing) + tuple(name(world) for world in refused))
            done = {}
            if frozen:
                outcome = self._tact(KIND_DO, {KEY_TOKEN: token.value, KEY_OPERATION: operation,
                                               KEY_ARGUMENTS: arguments},
                                     granted_at + token.deadline - system_acts.monotonic())
                for world, result in outcome.replies.items():
                    if world in frozen:
                        done[world] = (None, str(result)) if isinstance(result, ReplyError) else (result, None)
                if len(done) < len(frozen):
                    self.note(SEVERITY_WARNING, 'world_lock.results_incomplete',
                              f'мировой лок: к дедлайну операции ответили {len(done)} из {len(frozen)} миров')
            missing = list(freeze.missing)
            for world in tuple(frozen) + tuple(refused):
                if world not in done and name(world) not in missing:
                    missing.append(name(world))
            missing = tuple(missing)
            local_result = local(dict(done), missing) if local is not None else None
            thaw = self._tact(KIND_THAW, {KEY_TOKEN: token.value}, self._ack_deadline)
            thawed = sum(1 for world, result in thaw.replies.items()
                         if world in frozen and not isinstance(result, ReplyError))
            if frozen and thawed < len(frozen):
                self.note(SEVERITY_WARNING, 'world_lock.thaw_incomplete',
                          f'мировой лок: «разлочился» прислали {thawed} из {len(frozen)} миров '
                          f'(остальные отпустят замок сами по длительности)')
            return LockedOutcome(dict(done), missing, local_result)
        finally:
            self._initiating = None

    # --- запросы: обработчики (поточные — в потоке читателя; арбитр — задачей цикла под замком корня) ---

    def _later(self, fn, *args, reason):
        handle = TaskHandle(f'world_lock:{fn.__name__}')
        schedule_or_defer_detached_kernel_task(self._kernel, handle, fn, args, reason=reason)

    def _on_request(self, request, source, responder):
        if self._arbiter is None:
            responder.reply(error=error_text(WorldLockError('запрос гранта пришёл не корню: маршрут к арбитру нарушен')))
            return
        self._later(self._handle_request_async, request, responder, reason='запросе мирового лока')

    async def _handle_request_async(self, request, responder):
        payload = request.payload
        try:
            granted = self._arbiter_request_atomic(payload[KEY_TOKEN], float(payload[KEY_DEADLINE]),
                                                   _payload_world(payload) or ())
        except WorldLockNestedError as error:
            responder.reply(error=error_text(error))
            return
        if granted:
            responder.reply(result=True)
        else:
            self._waiting.set(payload[KEY_TOKEN], responder)

    def _on_release(self, request, source, responder):
        if self._arbiter is None:
            responder.reply(error=error_text(WorldLockError('освобождение пришло не корню: маршрут к арбитру нарушен')))
            return
        self._later(self._handle_release_async, request, responder, reason='освобождении мирового лока')

    async def _handle_release_async(self, request, responder):
        token_value = request.payload[KEY_TOKEN]
        try:
            following = self._arbiter_release_atomic(token_value)
        except WorldLockTokenError as error:
            self.note(SEVERITY_WARNING, 'world_lock.stale_release',
                      f'освобождение мирового лока чужим или протухшим токеном {token_value.hex()} — отказано')
            responder.reply(error=error_text(error))
            return
        responder.reply(result=True)
        self._deliver_grant(following)

    def _on_withdraw(self, request, source, responder):
        if self._arbiter is None:
            responder.reply(error=error_text(WorldLockError('отзыв пришёл не корню: маршрут к арбитру нарушен')))
            return
        self._later(self._handle_withdraw_async, request, responder, reason='отзыве запроса мирового лока')

    async def _handle_withdraw_async(self, request, responder):
        token_value = request.payload[KEY_TOKEN]
        following = self._arbiter_withdraw_atomic(token_value)
        self._waiting.try_remove(token_value)               # отозвавший грант не ждёт — ответчик забыт без ответа
        responder.reply(result=True)
        self._deliver_grant(following)

    def _on_freeze(self, request, source, responder):
        current = self._holder.get()
        if current is not None and not current.finished:
            self._refuse_freeze(current, request, responder)
            return
        holder = FreezeHolder(self, request, responder.channel, responder)
        if self._holder.compare_exchange(current, holder) != current:   # второе «замри» из другого потока читателя
            self._refuse_freeze(self._holder.get(), request, responder)
            return
        spawn_thread(holder.run, sanity=self._kernel.is_alive, name='world_lock.holder')

    def _refuse_freeze(self, holder, request, responder):
        if holder is not None and holder.token != request.payload[KEY_TOKEN]:
            holder.post(COMMAND_NOTE, (SEVERITY_WARNING, 'world_lock.double_freeze',
                                       'второе «замри» с другим токеном, пока мир стоит: лок эксклюзивен по '
                                       'построению — запрос отвергнут (рассинхрон миров)'))
        responder.reply(error=error_text(WorldLockError('мир уже стоит под другим «замри»')))

    def holder_finished(self, holder):
        self._holder.compare_exchange(holder, None)

    def _to_holder(self, command, request, responder):
        """«Делай X» / «отомри»: переслать дальше (запрос дереву), отдать держателю с этим токеном или честно отказать —
        незамерший этим токеном мир не молчит (ТЗ 1.15е §2.7), иначе перепись инициатора ждала бы его до дедлайна."""
        forwarded = responder.relay(self._kernel.channels.world_channels(), request=self._for_children(command, request))
        holder = self._holder.get()
        if holder is not None and not holder.finished and holder.token == request.payload[KEY_TOKEN]:
            holder.post(command, (request, responder, forwarded))
            return
        responder.reply(error=error_text(NotFrozenError('мир не замер этим токеном: «делай X» и «отомри» не к нему')),
                        forwarded=forwarded)

    def _for_children(self, command, request):
        """Запрос «делай X» для пересылки вниз: аргументы — через `children` операции, если она её дала; иначе как
        пришёл. Номер запроса тот же — ответы внуков идут инициатору как прежде."""
        if command != COMMAND_DO or not isinstance(request.payload, dict):
            return request
        children = self._children_arguments.get(request.payload.get(KEY_OPERATION))
        if children is None:
            return request
        payload = dict(request.payload)
        payload[KEY_ARGUMENTS] = children(payload.get(KEY_ARGUMENTS))
        return dataclasses.replace(request, payload=payload)

    def _on_do(self, request, source, responder):
        self._to_holder(COMMAND_DO, request, responder)

    def _on_thaw(self, request, source, responder):
        self._to_holder(COMMAND_THAW, request, responder)

    def send_expired(self, token_value, initiator, channel):
        """Из потока-держателя: «отмер» инициатору адресно, без ответа — в канал, откуда пришло «замри» (обратный
        путь по построению; транзит дальше ведёт по идентичности инициатора)."""
        # Кольцо настоящее (CH-09): виды каналов импортируют настройки снимков, снимки — мировой лок.
        from kernel.channels.kinds import REQUEST_ID_BYTES, WorldRequest
        channels = self._kernel.channels
        request = WorldRequest(process_random_bytes(REQUEST_ID_BYTES), channels.world_identity, SCOPE_WORLD, initiator,
                               KIND_EXPIRED, {KEY_TOKEN: token_value, KEY_WORLD: channels.world_identity_value()},
                               0.0, False)
        try:
            if channel is not None and not channel.is_closed:
                channels.send_object_to(request, (channel,))
            else:
                channels.request_from_thread(KIND_EXPIRED, request.payload, scope=SCOPE_WORLD, target=initiator,
                                             reply=False)
        except ChannelError as error:                       # инициатору не доложить (канал умер): громко, не молча (WL-09)
            self.note(SEVERITY_WARNING, 'world_lock.expired_undelivered',
                      f'«отмер» инициатору не доставлен (токен {token_value.hex()}): {type(error).__name__}: {error}')

    def _on_expired(self, request, source, responder):
        """Поточный обработчик (поток читателя: луп инициатора стоит под фазой): мир отпустил замок сам. Фаза этим
        токеном идёт — ответ-ошибка за этот мир в ящик текущего такта (WL-04, вердикт 2.5: инициатор не ждёт дедлайн);
        иначе — INFO задачей цикла (оповещение берёт `KernelLock`, поток читателя его не берёт)."""
        payload = request.payload
        world = _payload_world(payload)
        box = self._tact_box
        if (self._initiating is not None and self._initiating == payload[KEY_TOKEN] and box is not None
                and world is not None):
            box.offer_failure(world, source, error_text(NotFrozenError(
                f'мир отпустил замок сам (самоотпуск держателя) во время фазы: ответа на такт не будет')))
            return
        self._later(self._note_expired_async, world, payload[KEY_TOKEN], reason='«отмер» мира')

    async def _note_expired_async(self, world, token_value):
        self.note(SEVERITY_INFO, 'world_lock.child_expired',
                  f'мир {world} отпустил замок сам (токен {token_value.hex()})')

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        arbiter = self._arbiter.debug_snapshot() if self._arbiter is not None else {'holder': None, 'queue': 0}
        snapshot.update(arbiter)
        snapshot.update(is_arbiter=self._arbiter is not None, grant=self._grant.value if self._grant else None,
                        frozen=self._holder.get() is not None and not self._holder.get().finished,
                        initiating=self._initiating is not None, waiting=self._waiting.size())
        return snapshot
