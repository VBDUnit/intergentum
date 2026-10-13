# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поточная тропа мирового лока: поток-держатель (арх 040 §5б «поточная тропа подтверждений»; навык `kernel-lock` §9;
записка §1.5, §10).

Держатель живёт мимо цикла событий — цикл в это время стоит, и это смысл операции. **`FreezeHolder`** — поток-держатель
замка мира на время «замри»: первым действием берёт `KernelLock`, пересылает «замри» дальше по дереву через ответчик
запроса (ровно тому перечню каналов, который и доложит в `forwarded` «залочился» — перечень снимается уже под замком,
поэтому доложенное число не расходится с разосланным), исполняет «делай X» своим потоком (замок у него, вход операций
ядра реентерабельный) и отвечает «сделано» через ответчик того запроса, по «отомри» отпускает и отвечает «разлочился»
уже без замка, без «отомри» — отпускает сам по длительности и шлёт инициатору «отмер». Команды ему кладёт обработчик
запросов из потока читателя канала в почтовый ящик (`Mailbox` слоя `sync/`), ждёт он на нём с дедлайном.

Ящик ответов инициатора (`AckCollector` 1.15а) с 1.15е — ящик запросов менеджера каналов: инициатор ждёт поточной тропой
`request_from_thread`, перепись — по `forwarded`.

Захват замка — по актуальности (ТЗ 1.15ж, пакет 1.15: WL-02): ждать его осмысленно, пока ядро живо, «отомри» ещё не
пришло и от приёма «замри» прошло меньше длительности самоотпуска; длительность считается от приёма, не от захвата.
Замок не взят (чужой поток держит его дольше, чем ждёт инициатор) — детям «замри» не пересылается, инициатору — отказ
ответом на «замри», «отомри» и «делай X» в ящике — `NotFrozenError`; так мир, в который «отомри» пришло раньше
захвата, не замирает задним числом, когда инициатор уже всё отменил.
"""
from kernel import system_acts
from kernel.channels.errors import error_text
from kernel.notifications import SEVERITY_WARNING
from kernel.world_lock.model import (FREEZE_OPERATION, KEY_ARGUMENTS, KEY_OPERATION, KEY_SELF_RELEASE, KEY_TOKEN,
                                     NotFrozenError, WorldLockError)
from sync.atomic import Atomic
from sync.errors import WaitExhaustedError
from sync.mailbox import Mailbox

COMMAND_DO = 'do'
COMMAND_THAW = 'thaw'
COMMAND_NOTE = 'note'
#: Исход держателя: «разлочился» по «отомри», «отмер» сам, либо замок так и не взят (отказ на «замри»).
OUTCOME_THAWED = 'thawed'
OUTCOME_EXPIRED = 'expired'
OUTCOME_REFUSED = 'refused'
#: Шаг ожидания держателя между проверками: команда будит раньше, шаг — только страховка часов.
WAIT_STEP = 0.05


class FreezeHolder:
    """Держатель замка мира на один запрос «замри» (§1.5 записки)."""

    __slots__ = ('_manager', '_request', '_channel', '_responder', '_token', '_self_release', '_commands', '_finished',
                 '_received', '_thaw_posted')

    def __init__(self, manager, request, channel, responder):
        self._manager = manager
        self._request = request
        self._channel = channel
        self._responder = responder
        self._token = request.payload[KEY_TOKEN]
        self._self_release = float(request.payload[KEY_SELF_RELEASE])
        self._commands = Mailbox('world_lock.holder.commands', quantum=WAIT_STEP)
        self._finished = False
        self._received = system_acts.monotonic()           # длительность — от приёма «замри», не от захвата
        self._thaw_posted = Atomic(0)                       # «отомри» уже в ящике: ждать замка больше незачем

    @property
    def token(self):
        return self._token

    @property
    def finished(self):
        return self._finished

    def post(self, command, payload=None):
        """Команда держателю из потока читателя канала: «делай X», «отомри» (с ответчиком и числом пересылок),
        заметка для оповещения."""
        if command == COMMAND_THAW:
            self._thaw_posted.set(1)
        self._commands.post((command, payload))

    def _acquire_sanity(self):
        """Ждать замок осмысленно, пока ядро живо, «отомри» не пришло и длительность от приёма не вышла."""
        return (self._manager.kernel.is_alive() and self._thaw_posted.get() == 0
                and system_acts.monotonic() < self._received + self._self_release)

    def run(self):
        """Тело потока-держателя: замок → пересылка «замри» и «залочился» → цикл команд → отпуск → «разлочился» |
        «отмер»; замок не взят — отказ на «замри», детям ничего."""
        manager = self._manager
        kernel = manager.kernel
        lock = kernel.lock
        outcome = OUTCOME_THAWED
        thaw = None
        acquired = False
        try:
            with lock.held(FREEZE_OPERATION, self._acquire_sanity, None):
                acquired = True
                early = self._commands.drain()
                thaw = next((payload for kind, payload in early if kind == COMMAND_THAW), None)
                if thaw is not None:                          # «отомри» успело раньше захвата: замирать уже незачем
                    outcome = OUTCOME_REFUSED
                    self._refuse('«отомри» пришло раньше, чем мир взял замок: «замри» детям не переслано')
                else:
                    for item in early:                        # «делай X» до захвата — в порядке прихода
                        self._commands.post(item)
                    forwarded = self._responder.relay(manager.channels.world_channels())
                    self._responder.reply(result=True, forwarded=forwarded)
                    deadline = self._received + self._self_release
                    while thaw is None:
                        remaining = deadline - system_acts.monotonic()
                        if remaining <= 0 or not self._commands.wait(lambda box: box.size() > 0, kernel.is_alive,
                                                                     remaining):
                            outcome = OUTCOME_EXPIRED
                            manager.note(SEVERITY_WARNING, 'world_lock.self_released',
                                         f'мир отпустил замок сам: «отомри» не пришло за {self._self_release} с '
                                         f'(самоотпуск по длительности, арх 040 §5б)')
                            break
                        for kind, payload in self._commands.drain():
                            if kind == COMMAND_DO:
                                self._do(payload)
                            elif kind == COMMAND_NOTE:
                                severity, code, text = payload
                                manager.note(severity, code, text)
                            elif kind == COMMAND_THAW:
                                thaw = payload
        except WaitExhaustedError as error:
            if acquired:                                     # ожидание команды при мёртвом ядре: как падение держателя
                outcome = OUTCOME_EXPIRED
                self._failed(error)
            else:                                            # замок не взят: ядро умерло, «отомри» раньше или длительность вышла
                outcome = OUTCOME_REFUSED
                self._refuse(f'замок не взят: {error}')      # ответ — сразу; оповещение ниже ждёт замка (оно под ним)
                if self._thaw_posted.get() == 0 and kernel.is_alive():
                    manager.note(SEVERITY_WARNING, 'world_lock.freeze_refused',
                                 f'мир не замер: замок занят дольше {self._self_release} с от приёма «замри» — '
                                 f'инициатору отказано, детям «замри» не переслано')
        except Exception as error:                          # держатель упал не в операции: громко, замок отпущен выше
            outcome = OUTCOME_EXPIRED
            self._failed(error)
        finally:
            self._finished = True
            manager.holder_finished(self)
        if thaw is not None:                                # «разлочился» — уже без замка, как и было
            _request, responder, forwarded = thaw
            if outcome == OUTCOME_REFUSED:
                responder.reply(error=error_text(NotFrozenError('мир не замер этим «замри»: замок взят не был')),
                                forwarded=forwarded)
            else:
                responder.reply(result=True, forwarded=forwarded)
        self._answer_leftovers()
        if outcome == OUTCOME_EXPIRED:
            manager.send_expired(self._token, self._request.initiator, self._channel)

    def _refuse(self, text):
        self._responder.reply(error=error_text(WorldLockError(text)), forwarded=0)

    def _failed(self, error):
        self._manager.note(SEVERITY_WARNING, 'world_lock.holder_failed',
                           f'поток-держатель мирового лока упал: {type(error).__name__}: {error}; замок отпущен, '
                           f'инициатору доложено как самоотпуск')

    def _answer_leftovers(self):
        """Команды, положенные до пометки «кончил»: мир уже не стоит — честный отказ каждой, не молчание до дедлайна
        инициатора."""
        for kind, payload in self._commands.drain():
            if kind in (COMMAND_DO, COMMAND_THAW):
                _request, responder, forwarded = payload
                responder.reply(error=error_text(NotFrozenError('мир уже не стоит: держатель кончил')),
                                forwarded=forwarded)

    def _do(self, payload):
        """«Делай X» под замком, который держит этот поток; ответ — «сделано» с результатом или текстом ошибки."""
        request, responder, forwarded = payload
        manager = self._manager
        try:
            result = manager.execute_operation(request.payload[KEY_OPERATION], request.payload.get(KEY_ARGUMENTS),
                                               token=self._token)
        except Exception as error:                          # ответ инициатору: ошибка мира — данные, не падение потока
            responder.reply(error=error_text(error), forwarded=forwarded)
            return
        responder.reply(result=result, forwarded=forwarded)
