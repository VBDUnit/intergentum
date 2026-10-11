# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelWorldLockManager` — мировой лок (арх 040 §5б; навык `kernel-lock` §7–§9; ТЗ 1.15 §2.2; записка
`design_snapshots_and_world_lock.md` §1–§2).

Обобщение процессных `KernelLock` над деревом миров: подготовительная фаза — асинхронная (грант у арбитра корня,
ожидание живым), исполнительная — синхронная под своим замком в четыре такта: «замри» → все «залочились» → «делай X»
→ все «сделали» → «отомри» → все «разлочились». Служебные сообщения — волны рассылки `world_lock.*`; грант-волны
(запрос, грант, освобождение) обрабатываются задачами цикла — у арбитра они меняют его состояние под `KernelLock`;
волны исполнительной фазы — в потоке читателя канала, мимо цикла (поточная тропа `ack_thread.py`).
"""
import collections

from kernel import system_acts
from kernel.atomic import atomic_operation, detached_context, long_atomic_operation
from kernel.entities.identifiers import Identifier
from kernel.entities.random import process_random_bytes
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from kernel.tasks import schedule_or_defer_kernel_task, spawn_detached_kernel_task
from kernel.world_lock.ack_thread import COMMAND_DO, COMMAND_NOTE, COMMAND_THAW, AckCollector, FreezeHolder
from kernel.world_lock.arbiter import Arbiter
from kernel.world_lock.model import (KEY_ARGUMENTS, KEY_DEADLINE, KEY_OPERATION, KEY_SELF_RELEASE, KEY_TOKEN,
                                     KEY_WORLD, TOKEN_BYTES, WAVE_DO, WAVE_DONE, WAVE_EXPIRED, WAVE_FREEZE,
                                     WAVE_FROZEN, WAVE_GRANT, WAVE_RELEASE, WAVE_REQUEST, WAVE_THAW, WAVE_THAWED,
                                     WAVE_WITHDRAW, GrantToken, WorldLockAbortedError, WorldLockError,
                                     WorldLockNestedError, WorldLockTimeoutError, WorldLockTokenError)
from sync.async_floor import AsyncManualResetEvent
from sync.base import resolve_quantum
from sync.collections_rw import ReadWriteDict
from sync.tasks import TaskHandle
from sync.threads import spawn_thread
from sync.timers import AsyncPeriodicTimer

#: Потолок декоратора носителей класса `_long_atomic`: собственный дедлайн операции несёт токен и соблюдается
#: ожиданиями фазы; потолок — страховка от бесконечности, как у любого `_long_atomic`.
CARRIER_DEADLINE_CEILING = 3600.0
#: Операция «есть ли активности» по текстам идентификаторов — первый носитель мирового лока (040 §5б).
OPERATION_EXISTS_MANY = 'activities.exists_many'
#: Итог исполнительной фазы: `done` — `{идентичность мира: (результат, ошибка)}` без своего мира, `missing` —
#: перечень миров без «сделано» (источники молчавших каналов и идентичности замерших, но не ответивших),
#: `local_result` — итог локальной части инициатора (`None`, если её не было).
LockedOutcome = collections.namedtuple('LockedOutcome', 'done missing local_result')


def _check_seconds(name, value, what):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        raise ValueError(f'{what} ({name}) — положительные секунды, получено {value!r}')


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
        self._pending = ReadWriteDict('world_lock.pending')  # значение токена → AsyncManualResetEvent просителя
        self._holder = None                                 # FreezeHolder на время «замри»
        self._collector = None                              # AckCollector инициатора на время исполнительной фазы
        #: Закрытый реестр операций «делай X» (записка §1.7): имя → вызываемое над ядром и аргументами.
        self._operations = {OPERATION_EXISTS_MANY: self._exists_many}

    # --- жизнь ---

    def _start(self):
        channels = self._kernel.channels
        channels.register_wave_handler(WAVE_REQUEST, self._on_request)
        channels.register_wave_handler(WAVE_GRANT, self._on_grant)
        channels.register_wave_handler(WAVE_RELEASE, self._on_release)
        channels.register_wave_handler(WAVE_WITHDRAW, self._on_withdraw)
        channels.register_wave_handler(WAVE_FREEZE, self._on_freeze, relay=False)
        channels.register_wave_handler(WAVE_DO, self._on_do)
        channels.register_wave_handler(WAVE_THAW, self._on_thaw)
        for kind in (WAVE_FROZEN, WAVE_DONE, WAVE_THAWED, WAVE_EXPIRED):
            channels.register_wave_handler(kind, self._on_ack)
        if not channels.has_channel_up():
            self._arbiter = Arbiter()
            self._timer = AsyncPeriodicTimer(self._margin / 2, self._expire_tick_async, name='world_lock.expiry',
                                             sanity=self._kernel.is_alive, on_error=self._tick_failed)

    def _on_event_loop_attached(self, loop):
        if self._timer is not None:
            self._timer.start(loop, spawn=spawn_detached_kernel_task)
        return 0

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
        """Идентичность мира: идентичность хранилища глобальных (сегмент, pid корня, жетон старта корня) и свой pid."""
        return tuple(self._kernel.globals.store_identity) + (system_acts.pid(),)

    def world_identity_value(self):
        return list(self.world_identity)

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
        """Грант: своему просителю — побудкой его ожидания; чужому миру — волной."""
        if token_value is None:
            return
        found, event = self._pending.try_get(token_value)
        if found:
            self._wake(event)
        else:
            self.send_wave(WAVE_GRANT, {KEY_TOKEN: token_value})

    def _wake(self, event):
        loop = self._kernel.event_loop
        if loop is not None:
            event.set_from_thread(loop)
        else:
            event.set()

    # --- двери: подготовительная фаза ---

    async def kernel_world_lock_acquire_async(self, queue_timeout, deadline=None):
        """Захват мирового лока (арх 040 §5б): грант у арбитра корня — сразу или по очереди; ожидание — живым.
        `queue_timeout` — сколько секунд ждать гранта в очереди (обязателен, ТЗ §1 п.30: сколько готов стоять
        вызывающий, ядро не знает); не дождался — запрос отозван у арбитра, `WorldLockTimeoutError`.
        `deadline` — длительность операции под локом в секундах (умолчание — настройка `world_lock_grant_deadline`)."""
        _check_seconds('queue_timeout', queue_timeout, 'таймаут ожидания гранта в очереди')
        if deadline is None:
            deadline = self._grant_deadline
        _check_seconds('deadline', deadline, 'дедлайн операции под мировым локом')
        if self._grant is not None:
            raise WorldLockNestedError('вложенный захват мирового лока: этот мир уже держит грант '
                                       '(арх 040 §5б: вложенные захваты запрещены)')
        token = GrantToken(process_random_bytes(TOKEN_BYTES), float(deadline))
        event = AsyncManualResetEvent('world_lock.grant_wait')
        self._pending.set(token.value, event)
        try:
            if self._arbiter is not None:
                granted = self._arbiter_request_atomic(token.value, token.deadline, self.world_identity)
            else:
                self.send_wave(WAVE_REQUEST, {KEY_TOKEN: token.value, KEY_DEADLINE: token.deadline,
                                              KEY_WORLD: self.world_identity_value()})
                granted = False
            if not granted:
                granted = await self._await_grant(event, float(queue_timeout))
        finally:
            self._pending.try_remove(token.value)
        if not granted:
            self._withdraw(token.value)
            raise WorldLockTimeoutError(f'мировой лок: грант не получен за {queue_timeout} с ожидания в очереди '
                                        f'арбитра — запрос отозван (ТЗ 1.15 §1 п.30)')
        self._grant = token
        return token

    async def _await_grant(self, event, seconds):
        """Ждать побудки гранта не дольше `seconds`, квантами с проверкой «ядро живо» (Правило 3): `True` — грант."""
        deadline = system_acts.monotonic() + seconds
        quantum = resolve_quantum(None)
        while True:
            remaining = deadline - system_acts.monotonic()
            if remaining <= 0:
                return event.try_wait()
            if await event.try_wait_for(min(remaining, quantum)):
                return True
            if not self._kernel.is_alive():
                return event.try_wait()

    def _withdraw(self, token_value):
        """Отзыв запроса, не дождавшегося гранта: корень — у своего арбитра (успевший стать держателем токен — отдан
        следующему), ребёнок — волной `withdraw` вверх; грант, долетевший после, игнорируется (запроса в ожидающих нет)."""
        if self._arbiter is not None:
            self._deliver_grant(self._arbiter_withdraw_atomic(token_value))
        else:
            self.send_wave(WAVE_WITHDRAW, {KEY_TOKEN: token_value})

    async def kernel_world_lock_release_async(self, token):
        """Освобождение мирового лока держателем; чужой или уже отданный токен — `WorldLockTokenError`."""
        self._check_own_token(token)
        self._grant = None
        if self._arbiter is not None:
            following = self._arbiter_release_atomic(token.value)
            self._deliver_grant(following)
        else:
            self.send_wave(WAVE_RELEASE, {KEY_TOKEN: token.value})

    def _check_own_token(self, token):
        if not isinstance(token, GrantToken):
            raise WorldLockTokenError(f'грант-токен — GrantToken, получено {type(token).__name__}')
        if self._grant is None or self._grant.value != token.value:
            raise WorldLockTokenError('токен мирового лока не выдан этому миру, протух или уже отдан')
        if self._arbiter is not None and self._arbiter.holder != token.value:
            self._grant = None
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

    def _exists_many(self, texts, token=None):
        return self._kernel.activities.exists_by_text(tuple(texts))

    def register_operation(self, name, operation):
        """Операция «делай X» другой подсистемы ядра (записка §9.5: снимок под freeze) — `operation(arguments, token)`
        исполняется потоком-держателем под его замком; реестр закрыт для модулей, имя занято — ошибка."""
        if not isinstance(name, str) or not name:
            raise ValueError('имя операции мирового лока — непустая строка')
        if not callable(operation):
            raise TypeError(f'операция «{name}» мирового лока — вызываемое (аргументы, токен)')
        if name in self._operations:
            raise ValueError(f'операция «{name}» мирового лока уже зарегистрирована')
        self._operations[name] = operation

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

    def _run_locked(self, token, operation, arguments, *, local=None, abort_on_incomplete=True):
        """Четыре такта по дереву; вернуть `LockedOutcome`: ответы миров без своего, перечень миров без «сделано» и
        итог локальной части. `local(done, missing)` — вызываемое инициатора, исполняется **после** сбора «сделано»
        и **до** «отомри» (снимок: кадры детей уже в журнале, дети ещё стоят). `abort_on_incomplete` — свойство
        операции (ТЗ 1.15 §1 п.37): неполный первый такт отменяет её (`WorldLockAbortedError`, «отомри»
        подтвердившим) либо нет — «делай X» уходит замершим, неответившие — в перечень, «отомри» — всем."""
        self._check_own_token(token)
        if self._collector is not None:
            raise WorldLockError('исполнительная фаза мирового лока уже идёт в этом мире')
        channels = self._kernel.channels
        targets = channels.world_channels()
        if not targets:
            return LockedOutcome({}, (), local({}, ()) if local is not None else None)
        started = system_acts.monotonic()
        collector = AckCollector(token.value, targets)
        self._collector = collector
        try:
            freeze = channels.make_wave(WAVE_FREEZE, {KEY_TOKEN: token.value, KEY_SELF_RELEASE: self._self_release})
            channels.relay_wave_to(freeze, targets)
            if not collector.wait_for(lambda state: state.pending <= 0, self._ack_deadline):
                silent = collector.silent_channels()
                if abort_on_incomplete:
                    self.send_wave(WAVE_THAW, {KEY_TOKEN: token.value})
                    text = (f'мировой лок: за {self._ack_deadline} с не подтвердили «замри» {collector.pending} '
                            f'мир(ов); каналы без доклада: {list(silent)}; операция «{operation}» отменена, '
                            f'подтвердившим послано «отомри»')
                    self.note(SEVERITY_WARNING, 'world_lock.aborted', text)
                    raise WorldLockAbortedError(text, missing=silent)
            expected = len(collector.frozen)
            if expected:
                self.send_wave(WAVE_DO, {KEY_TOKEN: token.value, KEY_OPERATION: operation, KEY_ARGUMENTS: arguments})
                remaining = started + token.deadline - system_acts.monotonic()
                if not collector.wait_for(lambda state: len(state.done) >= expected, remaining):
                    self.note(SEVERITY_WARNING, 'world_lock.results_incomplete',
                              f'мировой лок: к дедлайну операции ответили {len(collector.done)} из {expected} миров')
            missing = collector.missing_worlds()
            local_result = local(dict(collector.done), missing) if local is not None else None
            self.send_wave(WAVE_THAW, {KEY_TOKEN: token.value})
            if expected and not collector.wait_for(lambda state: state.thawed >= expected, self._ack_deadline):
                self.note(SEVERITY_WARNING, 'world_lock.thaw_incomplete',
                          f'мировой лок: «разлочился» прислали {collector.thawed} из {expected} миров '
                          f'(остальные отпустят замок сами по длительности)')
            return LockedOutcome(dict(collector.done), missing, local_result)
        finally:
            self._collector = None

    # --- волны: обработчики ---

    def send_wave(self, kind, payload):
        """Волна лока из любого потока (без локального события: это служебный трафик ядра, не событие модулям)."""
        self._kernel.channels.send_wave_from_any_thread(kind, payload)

    def _later(self, fn, *args, reason):
        handle = TaskHandle(f'world_lock:{fn.__name__}')
        schedule_or_defer_kernel_task(self._kernel, handle, fn, args, context=detached_context(), reason=reason)

    def _on_request(self, wave, source):
        if self._arbiter is None:
            return                                          # транзит вверх сделала рассылка
        self._later(self._handle_request_async, wave.payload, reason='запросе мирового лока')

    async def _handle_request_async(self, payload):
        try:
            granted = self._arbiter_request_atomic(payload[KEY_TOKEN], float(payload[KEY_DEADLINE]),
                                                   tuple(payload.get(KEY_WORLD) or ()))
        except WorldLockNestedError:
            return                                          # повтор того же запроса (эхо) — тишина
        if granted:
            self._deliver_grant(payload[KEY_TOKEN])

    def _on_grant(self, wave, source):
        found, event = self._pending.try_get(wave.payload[KEY_TOKEN])
        if found:
            self._wake(event)

    def _on_release(self, wave, source):
        if self._arbiter is None:
            return
        self._later(self._handle_release_async, wave.payload, reason='освобождении мирового лока')

    async def _handle_release_async(self, payload):
        try:
            following = self._arbiter_release_atomic(payload[KEY_TOKEN])
        except WorldLockTokenError:
            self.note(SEVERITY_WARNING, 'world_lock.stale_release',
                      f'освобождение мирового лока чужим или протухшим токеном {payload[KEY_TOKEN].hex()} — отказано')
            return
        self._deliver_grant(following)

    def _on_withdraw(self, wave, source):
        if self._arbiter is None:
            return
        self._later(self._handle_withdraw_async, wave.payload, reason='отзыве запроса мирового лока')

    async def _handle_withdraw_async(self, payload):
        self._deliver_grant(self._arbiter_withdraw_atomic(payload[KEY_TOKEN]))

    def _on_freeze(self, wave, source):
        holder = self._holder
        if holder is not None and not holder.finished:
            if holder.token != wave.payload[KEY_TOKEN]:
                holder.post(COMMAND_NOTE, (SEVERITY_WARNING, 'world_lock.double_freeze',
                                           'второе «замри» с другим токеном, пока мир стоит: лок эксклюзивен по '
                                           'построению — волна отвергнута (рассинхрон миров)'))
            return
        holder = FreezeHolder(self, wave, source)
        self._holder = holder
        spawn_thread(holder.run, sanity=self._kernel.is_alive, name='world_lock.holder')

    def holder_finished(self, holder):
        if self._holder is holder:
            self._holder = None

    def _on_do(self, wave, source):
        holder = self._holder
        if holder is not None and not holder.finished and holder.token == wave.payload[KEY_TOKEN]:
            holder.post(COMMAND_DO, wave.payload)

    def _on_thaw(self, wave, source):
        holder = self._holder
        if holder is not None and not holder.finished and holder.token == wave.payload[KEY_TOKEN]:
            holder.post(COMMAND_THAW)

    def _on_ack(self, wave, source):
        collector = self._collector
        if collector is not None and collector.token == wave.payload[KEY_TOKEN]:
            collector.offer(wave.kind, wave.payload, source)
        elif wave.kind == WAVE_EXPIRED and self._holder is None and self._collector is None:
            self._later(self._note_async, SEVERITY_INFO, 'world_lock.child_expired',
                        f'мир {wave.payload.get(KEY_WORLD)} отпустил замок сам (токен {wave.payload[KEY_TOKEN].hex()})',
                        reason='докладе о самоотпуске')

    async def _note_async(self, severity, code, text):
        self.note(severity, code, text)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        arbiter = self._arbiter.debug_snapshot() if self._arbiter is not None else {'holder': None, 'queue': 0}
        snapshot.update(arbiter)
        snapshot.update(is_arbiter=self._arbiter is not None, grant=self._grant.value if self._grant else None,
                        frozen=self._holder is not None and not self._holder.finished,
                        initiating=self._collector is not None)
        return snapshot
