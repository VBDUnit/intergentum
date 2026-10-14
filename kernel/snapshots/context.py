# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контекст захвата и кадр (ТЗ 1.15 §1 п.5–7; записка §5.3).

`CaptureContext` — исполнитель с закрытым контрактом: владелец, настройки, курсор журнала, база, память опроса
состояний, знаки уже отданных тел. Атомарную фазу снятия исполняет менеджер (`_capture_p_atomic` /
`_capture_i_long_atomic` — операции под `KernelLock`), контекст превращает её итог в байты вне замка: дочитывает
отложенные на потом тела (асинхронно), сериализует записи, рождает `Frame`, эмитит «кадр отдан».

Состояние контекста меняется только при успехе и с версией (ТЗ 1.15ж, пакет 1.7): исключение любой фазы под замком
(«снимки собраны», «кадр снят») — база погибла, следующий кадр честный I; отданным считается тело, уцелевшее в кадре
после подмены «кадр снят», а не уложенное; множество отданных тел — объект-поколение: I заводит новое, укладка P
дописывает только то поколение, при котором начиналась (P, обогнанный I под замером, в чужое поколение не пишет).

`Frame` держит скоупы отложенных тел (файл не исчезнет, пока владелец читает тело через чанк); закрывает их
`release()`; забытый кадр закрывает их финализатор с WARNING `snapshots.frame_leaked`.
"""
import collections
import weakref

from kernel import system_acts
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization import kernel_serialize_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.snapshots import records as fr
from kernel.snapshots.capture import SnapshotPackContext, StateRecorder, build_planned, build_planned_async, make_policy
from kernel.snapshots.model import FRAME_I, FRAME_P, REQUEST_ANY, REQUEST_FULL, CaptureContextDeadError
from kernel.snapshots.settings import check_mutable

#: Итог атомарной фазы снятия: вид, номер, база, время, заголовок (`None` — план пуст, кадр вырожденный), план
#: укладки (кортеж `Planned`), секунды под замком, поколение отданных тел на момент фазы (множество контекста:
#: укладка дописывает его, только если контекст всё ещё на нём).
Captured = collections.namedtuple('Captured', 'kind number base time header plan lock_seconds known')


class Frame:
    """Кадр, отданный владельцу контекста: байты одного блока 078 (вырожденный P — `EMPTY_MAGIC`), записи до укладки,
    отложенные тела со скоупами, счётчики диагностики."""

    __slots__ = ('kind', 'number', 'base', 'time', 'bytes', 'records', 'bodies', 'lock_seconds', 'pack_seconds',
                 '_holds', '_finalizer', '__weakref__')

    def __init__(self, kind, number, base, time, data, records, bodies, holds, lock_seconds, pack_seconds, leak_sink):
        self.kind = kind
        self.number = number
        self.base = base
        self.time = time
        self.bytes = data
        self.records = records
        self.bodies = bodies
        self.lock_seconds = lock_seconds
        self.pack_seconds = pack_seconds
        self._holds = list(holds)
        self._finalizer = None
        if self._holds:
            # Обратный вызов сборщика — один `deque.append` (ТЗ 1.15ж, пакет 3.4: snap-11): он зовётся в произвольный
            # момент произвольного потока, в том числе под самым внутренним замком, — `KernelLock` здесь брать
            # нельзя; скоупы закрывает и предупреждает менеджер при ближайшей отдаче кадра.
            self._finalizer = weakref.finalize(self, leak_sink, (tuple(self._holds), kind, number))
            self._finalizer.atexit = False

    @property
    def is_degenerate(self):
        return self.bytes == EMPTY_MAGIC

    @property
    def is_released(self):
        return not self._holds

    def release(self):
        """Закрыть скоупы отложенных тел; повторный вызов — тишина."""
        holds, self._holds = self._holds, []
        if self._finalizer is not None:
            self._finalizer.detach()
            self._finalizer = None
        for hold in holds:
            hold.release()

    def __repr__(self):
        return f'Frame({self.kind}, number={self.number}, base={self.base}, bytes={len(self.bytes)}, bodies={len(self.bodies)})'


def delivered_body_tokens(records):
    """Знаки тел, уехавших байтами в записях кадра, как они отданы владельцу (после подмены «кадр снят»)."""
    return {record.fields[2] for record in records
            if record.label == fr.LABEL_BODY and record.fields[3] == fr.BODY_PAYLOAD_BYTES}


def release_leaked_frame(entry, notify):
    """Брошенный без `release()` кадр (запись `(скоупы, вид, номер)` из финализатора): закрыть его скоупы тел и
    предупредить — из обычной операции менеджера, не из сборщика."""
    holds, kind, number = entry
    for hold in holds:
        if hold.active:
            hold.release()
    notify(SEVERITY_WARNING, 'snapshots.frame_leaked',
           f'кадр {kind} №{number} с {len(holds)} отложенными телами брошен без release(): скоупы тел закрыты')


class CaptureContext:
    """Контекст захвата: `capture_frame()`, `capture_i_frame()`, `try_capture_p_frame()` и асинхронные двойники."""

    __slots__ = ('_manager', '_id', '_owner', '_settings', '_alive', '_number', '_cursor', '_has_base', '_last_i',
                 '_since_i', '_recorder', '_known', '_facts_time', '_coherence', '_cascade_id', '__weakref__')

    def __init__(self, manager, context_id, owner, settings, cascade_id=None):
        self._manager = manager
        self._id = context_id
        #: Идентификатор каскада (записка §9.2, §9.5): у головного — свой id, у зеркала — id головного контекста,
        #: один на всё дерево: по нему адресуются команды детям, кадры детей и операция лока «сними I».
        self._cascade_id = cascade_id if cascade_id is not None else context_id
        self._owner = owner
        self._settings = settings
        self._alive = True
        self._number = 0
        self._cursor = 0
        self._has_base = False
        self._last_i = None
        self._since_i = 0
        self._recorder = StateRecorder()
        self._known = set()
        self._facts_time = None
        #: Пометка когерентности следующего кадра (`None` — рутина; freeze и «после таймаута» — записка §9.5).
        self._coherence = None

    # --- поверхность ---

    @property
    def id(self):
        return self._id

    @property
    def cascade_id(self):
        return self._cascade_id

    @property
    def owner(self):
        return self._owner

    @property
    def settings(self):
        return self._settings

    @property
    def is_alive(self):
        return self._alive

    @property
    def number(self):
        """Номер последнего выданного кадра (0 — ни одного)."""
        return self._number

    def update_settings(self, **changes):
        """Сменить меняемые настройки (`MUTABLE_SETTINGS`); стартовые — `CaptureSettingsError`."""
        self._check_alive()
        settings = self._settings.with_changes(**changes)         # чужое имя — отказ до проверки значений
        for name, value in changes.items():
            check_mutable(name, value)
        self._settings = settings
        self._manager.settings_changed(self, changes)

    def release(self):
        """Освободить контекст: журнал его больше не держит; повторно — тишина."""
        if self._alive:
            self._manager.kernel_release_capture_context_atomic(self)

    def capture_frame(self):
        """I или P по состоянию: базы нет (первый кадр, потеря) → I; задан интервал и пора → I; иначе P.
        Детям сквозного контекста — тот же запрос, что получил сам: «какой хочешь», а по интервалу головного —
        «полный» (ТЗ 1.15 §1 п.21)."""
        self._check_alive()
        return self._finish(self._capture_any())

    def capture_i_frame(self, grant_token=None):
        """Пара `(хвостовой P | None, I)` в одной атомарной фазе: накопленное — в хвост, затем обход мира. С
        `grant_token` (грант мирового лока, ТЗ 1.15 §1 п.24) — строго одновременный снимок всего дерева: дети
        замирают, их I ложатся в этот кадр, пометка когерентности — в заголовке (записка §9.5); только у сквозного
        контекста; поток вызывающего стоит на всю исполнительную фазу."""
        self._check_alive()
        tail, main = self._capture_full() if grant_token is None else self._capture_frozen(grant_token)
        return (self._finish(tail) if tail is not None else None), self._finish(main)

    def try_capture_p_frame(self):
        """P-кадр или `None`: базы нет (до первого I, после потери) — P дать нельзя."""
        self._check_alive()
        captured = self._capture_p()
        return self._finish(captured) if captured is not None else None

    async def capture_frame_async(self):
        self._check_alive()
        return await self._finish_async(self._capture_any())

    async def capture_i_frame_async(self, grant_token=None):
        self._check_alive()
        tail, main = self._capture_full() if grant_token is None else self._capture_frozen(grant_token)
        tail_frame = await self._finish_async(tail) if tail is not None else None
        return tail_frame, await self._finish_async(main)

    async def try_capture_p_frame_async(self):
        self._check_alive()
        captured = self._capture_p()
        return await self._finish_async(captured) if captured is not None else None

    # --- атомарная фаза и команда детям (одна и та же для синхронной и асинхронной укладки) ---

    def _capture_any(self):
        had_frames = self._number > 0
        decision, by_interval = self._decide()
        captured = self._manager._capture_p_atomic(self) if decision == FRAME_P else None
        took_i = captured is None
        if took_i:                                # базы нет (или потеряна между решением и замком) — I
            captured = self._manager._capture_i_long_atomic(self, False)[1]
        # База потеряна (кадры уже были, а вместо P пришлось снять I) — детям «полный»: их P-линии могли опираться на
        # кадры из отрезанного хвоста (ТЗ 1.15ж, пакет 6.9; вердикт 7.2, snap-10б). Первый кадр — «какой хочешь».
        base_lost = took_i and had_frames and not by_interval
        if base_lost:
            self._manager.notify(SEVERITY_WARNING, 'snapshots.base_lost',
                                 f'контекст {self._id}: база потеряна — снят I, дочерним мирам послан «полный»')
        self._manager.cascade.on_capture(self, REQUEST_FULL if by_interval or base_lost else REQUEST_ANY)
        return captured

    def _capture_full(self):
        tail, main = self._manager._capture_i_long_atomic(self, True)
        self._manager.cascade.on_capture(self, REQUEST_FULL)
        return tail, main

    def _capture_frozen(self, grant_token):
        """Замер под грантом: детям команда «снять» не шлётся — их кадры снимают держатели операцией лока;
        неответившим «полный» с пометкой «после таймаута» шлёт менеджер по итогу фазы."""
        from kernel.world_lock import GrantToken                 # лок импортирует каналы, каналы — настройки снимков
        if not self._settings.through:
            raise ValueError('снимок под мировым локом — только у сквозного контекста (through=True): без детей '
                             'это обычный capture_i_frame()')
        if not isinstance(grant_token, GrantToken):
            raise ValueError(f'grant_token — GrantToken мирового лока, получено {type(grant_token).__name__}')
        return self._manager._capture_i_frozen_non_atomic(self, grant_token)

    def _capture_p(self):
        if not self._has_base:
            return None
        captured = self._manager._capture_p_atomic(self)
        if captured is not None:
            self._manager.cascade.on_capture(self, REQUEST_ANY)
        return captured

    def __repr__(self):
        return f'CaptureContext({self._id}, owner={self._owner!r}, alive={self._alive}, number={self._number})'

    # --- внутреннее (менеджер; под замком) ---

    def _check_alive(self):
        if not self._alive:
            raise CaptureContextDeadError(f'контекст захвата {self._id} (владелец «{self._owner}») освобождён: снимать им нельзя')

    def _decide(self):
        """`(вид кадра, по интервалу ли)`: I без базы — внутреннее дело контекста (детям не транслируется),
        I по интервалу — настройка головного (детям уходит «полный»)."""
        if not self._has_base:
            return FRAME_I, False
        interval = self._settings.i_frame_interval
        if interval is not None and self._since_i + 1 >= interval:
            return FRAME_I, True
        return FRAME_P, False

    def _kill(self):
        self._alive = False

    # --- вне замка: укладка, событие «кадр снят», байты, кадр, «кадр отдан» ---

    def _pack(self, async_mode, known):
        kernel = self._manager.kernel
        head = kernel.settings.block_header_size if self._settings.bodies_head else None
        return SnapshotPackContext(kernel, make_policy(self._settings, known), async_mode, head)

    def _finish(self, captured):
        started = system_acts.monotonic()
        if captured.header is None:
            return self._assemble(captured, (), (), (), started)
        pack = self._pack(False, captured.known)
        try:
            records = [build_planned(planned, pack) for planned in captured.plan]
        except BaseException:
            self._abort(pack)
            raise
        return self._seal(captured, pack, records, started)

    async def _finish_async(self, captured):
        started = system_acts.monotonic()
        if captured.header is None:
            return self._assemble(captured, (), (), (), started)
        pack = self._pack(True, captured.known)
        try:
            records = []
            for planned in captured.plan:
                records.append(await build_planned_async(planned, pack))
        except BaseException:
            self._abort(pack)
            raise
        return self._seal(captured, pack, records, started)

    def _abort(self, pack):
        """Укладка упала: скоупы закрыть, базу потерять — следующий кадр этого контекста честный I."""
        self._has_base = False
        for hold in pack.finish_non_atomic().holds:
            hold.release()

    def _seal(self, captured, pack, records, started):
        manager = self._manager
        records = [record for record in records
                   if record.label not in (fr.LABEL_MODULE_STATE, fr.LABEL_TOOL_STATE) or manager.check_state_value(record)]
        result = pack.finish_non_atomic()
        full = (captured.header,) + result.bodies + tuple(records)
        try:
            full = manager._frame_captured_atomic(self, captured.kind, captured.number, full)
        except BaseException:
            self._has_base = False               # кадр не отдан — на него опираться нельзя
            for hold in result.holds:
                hold.release()
            raise
        if self._known is captured.known:        # отданы тела, уцелевшие после подмены «кадр снят», в своём поколении
            captured.known.update(delivered_body_tokens(full))
        return self._assemble(captured, full, pack.deferred, result.holds, started)

    def _assemble(self, captured, records, deferred, holds, started):
        data = kernel_serialize_non_atomic(records) if records else EMPTY_MAGIC
        frame = Frame(captured.kind, captured.number, captured.base, captured.time, data, records, deferred, holds,
                      captured.lock_seconds, system_acts.monotonic() - started, self._manager.leaked_frames.append)
        self._manager.frame_released(self, frame)
        return frame


__all__ = ['CaptureContext', 'Frame', 'Captured']
