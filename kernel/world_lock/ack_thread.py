# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поточная тропа мирового лока (арх 040 §5б «поточная тропа подтверждений»; навык `kernel-lock` §9; записка §1.5–1.6).

Два участника, оба живут мимо цикла событий — цикл в это время стоит, и это смысл операции:

- **`FreezeHolder`** — поток-держатель замка мира на время «замри»: первым действием берёт `KernelLock`, пересылает
  «замри» дальше по дереву (ровно тому перечню каналов, который доложит в «залочился» — перечень снимается уже под
  замком, поэтому доложенное число не расходится с разосланным), исполняет «делай X» своим потоком (замок у него,
  вход операций ядра реентерабельный), по «отомри» отпускает, без «отомри» — отпускает сам по длительности.
  Команды ему кладёт обработчик волн из потока читателя канала; ждёт он на поточном событии с дедлайном.
- **`AckCollector`** — почтовый ящик инициатора: потоки читателей кладут в него ответы миров («залочился»,
  «сделано», «разлочился», «отмер»), инициатор, держащий свой замок в потоке цикла, блокирующе ждёт на поточном
  событии с дедлайном и сам разбирает ящик. Состояние счёта меняет только инициатор — гонок по построению нет.

Исключение линтера на этот файл (`WORLD_LOCK_ACK_THREAD`) не используется: всё здесь — примитивы слоя `sync`.
"""
from kernel import system_acts
from kernel.notifications import SEVERITY_WARNING
from kernel.world_lock.model import (FREEZE_OPERATION, KEY_CHILDREN, KEY_ERROR, KEY_OPERATION, KEY_RESULT,
                                     KEY_ARGUMENTS, KEY_TOKEN, KEY_WORLD, WAVE_DONE, WAVE_EXPIRED, WAVE_FROZEN,
                                     WAVE_THAWED)
from sync.collections_concurrent import ConcurrentQueue
from sync.signals import ManualResetEvent

COMMAND_DO = 'do'
COMMAND_THAW = 'thaw'
COMMAND_NOTE = 'note'
#: Шаг ожидания держателя и инициатора между проверками: ответ будит раньше, шаг — только страховка часов.
WAIT_STEP = 0.05


class FreezeHolder:
    """Держатель замка мира на одну волну «замри» (§1.5 записки)."""

    __slots__ = ('_manager', '_wave', '_token', '_self_release', '_source', '_commands', '_signal', '_finished')

    def __init__(self, manager, wave, source):
        self._manager = manager
        self._wave = wave
        self._token = wave.payload[KEY_TOKEN]
        self._self_release = float(wave.payload['self_release'])
        self._source = source
        self._commands = ConcurrentQueue('world_lock.holder.commands')
        self._signal = ManualResetEvent('world_lock.holder.signal', quantum=WAIT_STEP)
        self._finished = False

    @property
    def token(self):
        return self._token

    @property
    def finished(self):
        return self._finished

    def post(self, command, payload=None):
        """Команда держателю из потока читателя канала: «делай X», «отомри», заметка для оповещения."""
        self._commands.enqueue((command, payload))
        self._signal.set()

    def run(self):
        """Тело потока-держателя: замок → пересылка «замри» и доклад → цикл команд → отпуск → доклад."""
        manager = self._manager
        kernel = manager.kernel
        lock = kernel.lock
        outcome = WAVE_THAWED
        try:
            with lock.held(FREEZE_OPERATION, lock.default_sanity, None):
                targets = manager.channels.world_channels(except_channel=self._source)
                manager.channels.relay_wave_to(self._wave, targets)
                manager.send_wave(WAVE_FROZEN, {KEY_TOKEN: self._token, KEY_WORLD: manager.world_identity_value(),
                                                KEY_CHILDREN: len(targets)})
                deadline = system_acts.monotonic() + self._self_release
                while True:
                    self._signal.clear()
                    command = self._commands.drain()
                    thaw = False
                    for kind, payload in command:
                        if kind == COMMAND_DO:
                            self._do(payload)
                        elif kind == COMMAND_NOTE:
                            severity, code, text = payload
                            manager.note(severity, code, text)
                        elif kind == COMMAND_THAW:
                            thaw = True
                    if thaw:
                        break
                    remaining = deadline - system_acts.monotonic()
                    if remaining <= 0:
                        outcome = WAVE_EXPIRED
                        manager.note(SEVERITY_WARNING, 'world_lock.self_released',
                                     f'мир отпустил замок сам: «отомри» не пришло за {self._self_release} с '
                                     f'(самоотпуск по длительности, арх 040 §5б)')
                        break
                    self._signal.try_wait_for(min(remaining, WAIT_STEP))
        except Exception as error:                          # держатель упал не в операции: громко, замок отпущен выше
            outcome = WAVE_EXPIRED
            manager.note(SEVERITY_WARNING, 'world_lock.holder_failed',
                         f'поток-держатель мирового лока упал: {type(error).__name__}: {error}; замок отпущен, '
                         f'инициатору доложено как самоотпуск')
        finally:
            self._finished = True
            manager.holder_finished(self)
        manager.send_wave(outcome, {KEY_TOKEN: self._token, KEY_WORLD: manager.world_identity_value()})

    def _do(self, payload):
        """«Делай X» под замком, который держит этот поток; ответ — «сделано» с результатом или текстом ошибки."""
        manager = self._manager
        answer = {KEY_TOKEN: self._token, KEY_WORLD: manager.world_identity_value()}
        try:
            answer[KEY_RESULT] = manager.execute_operation(payload[KEY_OPERATION], payload.get(KEY_ARGUMENTS),
                                                           token=self._token)
        except Exception as error:                          # ответ инициатору: ошибка мира — данные, не падение потока
            answer[KEY_ERROR] = f'{type(error).__name__}: {error}'
        manager.send_wave(WAVE_DONE, answer)


class AckCollector:
    """Ящик ответов миров для инициатора (§1.6 записки): кладут потоки читателей, разбирает инициатор."""

    __slots__ = ('token', 'pending', 'frozen', 'done', 'thawed', 'expired', 'per_channel', 'sources', 'notes',
                 '_inbox', '_signal')

    def __init__(self, token, targets):
        self.token = token
        self.pending = len(targets)                     # сколько «залочился» ещё ждём (растёт с докладами о детях)
        self.frozen = []                                # идентичности замерших миров по порядку докладов
        self.done = {}                                  # идентичность → результат | ошибка
        self.thawed = 0
        self.expired = []
        #: Доклады по каналам — по источнику канала (id комнаты у тела процессной комнаты): так же их называет
        #: перечень неответивших и пометка когерентности снимка.
        self.per_channel = {channel.source: 0 for channel in targets}
        self.sources = {}                               # идентичность замершего мира → источник канала, откуда доклад
        self.notes = []
        self._inbox = ConcurrentQueue('world_lock.collector.inbox')
        self._signal = ManualResetEvent('world_lock.collector.signal', quantum=WAIT_STEP)

    def offer(self, kind, payload, source):
        """Из потока читателя: ответ мира с подходящим токеном."""
        self._inbox.enqueue((kind, payload, source))
        self._signal.set()

    def _absorb(self):
        for kind, payload, source in self._inbox.drain():
            world = tuple(payload.get(KEY_WORLD) or ())
            if kind == WAVE_FROZEN:
                self.pending += int(payload.get(KEY_CHILDREN, 0)) - 1
                self.frozen.append(world)
                self.sources.setdefault(world, source)
                if source in self.per_channel:
                    self.per_channel[source] += 1
            elif kind == WAVE_DONE:
                self.done[world] = (payload.get(KEY_RESULT), payload.get(KEY_ERROR))
            elif kind == WAVE_THAWED:
                self.thawed += 1
            elif kind == WAVE_EXPIRED:
                self.expired.append(world)

    def wait_for(self, predicate, seconds):
        """Блокирующее ожидание инициатора: пока `predicate(self)` ложен и время не вышло. `True` — дождались."""
        deadline = system_acts.monotonic() + max(0.0, float(seconds))
        while True:
            self._signal.clear()
            self._absorb()
            if predicate(self):
                return True
            remaining = deadline - system_acts.monotonic()
            if remaining <= 0:
                return False
            self._signal.try_wait_for(min(remaining, WAIT_STEP))

    def silent_channels(self):
        """Источники каналов, с которых не пришло ни одного «залочился», — для перечня неответивших."""
        return tuple(source for source, count in self.per_channel.items() if count == 0)

    def missing_worlds(self):
        """Миры без «сделано» к дедлайну (ТЗ 1.15 §1 п.37): молчавшие каналы — источником, замершие, но не
        ответившие — текстом идентичности мира; без повторов, по порядку."""
        out = list(self.silent_channels())
        for world in self.frozen:
            if world not in self.done:
                text = '/'.join(str(part) for part in world)
                if text not in out:
                    out.append(text)
        return tuple(out)
