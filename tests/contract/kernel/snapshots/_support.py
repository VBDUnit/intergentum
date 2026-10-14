# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов снятия снимков (ТЗ 1.15 §2.3–§2.4, §3 «1.15б»; записка `design_snapshots_and_world_lock.md`
§5–§7).

Ядро «в одиночестве» со всеми подсистемами; контексты захвата создаются от имени модуля-кадра `tester` (как сделает
`ModuleContext`); модули-фикстуры со состоянием — наборы `tests/_dummies/snapshots/<набор>/`. Кадр разбирается
двумя дорогами: по `frame.records` (записи до укладки в байты — то, что видело событие) и по байтам стороной без ядра
(`DetachedUnpackContext`), чтобы постулат «кадр — снимки, не ссылки» проверялся на том, что реально уехало.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import functools
import os

from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization.structural import LABEL_BODY, DetachedUnpackContext
from kernel.snapshots import CaptureSettings, FRAME_I, FRAME_P, LoadParams, MergeRules, records as frame_records
from tests._support import fixtures
from tests._support.fixtures import module_state
from tests._support.waiting import CHILD_DEADLINE, wait_until_async
from tests.contract.kernel.tools_manager._support import (ToolsAsyncContractCase, ToolsContractCase, as_activity,
                                                          as_module)
from tests.contract.sync._support import DEADLINE

__all__ = ('SnapshotsContractCase', 'SnapshotsAsyncContractCase', 'as_module', 'as_activity', 'DEADLINE', 'set_dir',
           'module_state', 'FRAME_I', 'FRAME_P', 'CaptureSettings', 'LoadParams', 'MergeRules', 'frame_records',
           'Record', 'SETS_DIR', 'WARNING_THRESHOLD', 'world_view', 'globals_view', 'states_view', 'body_bytes')

GROUP = 'snapshots'
SETS_DIR = os.path.join(fixtures.DUMMIES_DIR, GROUP)
#: Набор фикстур этого захода по имени.
set_dir = functools.partial(fixtures.set_dir, GROUP)
#: Порог замера функций состояния в тестах: медленная фикстура держит 30 мс, обычная — микросекунды.
WARNING_THRESHOLD = 0.02
#: Порог сторожа честности атомарных актов в тестах снимков: дедлайн теста. Тесты кадров проверяют механику кадров,
#: а INFO сторожа (`acts.world_stalled`) — настоящий факт мира и ложится в разностный кадр: на голодающей машине
#: (параллельные наборы, 4 ядра) атомарный акт стоял 0,36 с при пороге 0,3 с, и «пустой» P переставал быть пустым.
#: Застой дольше дедлайна теста уронит тест и так; сам сторож проверяется в тестах менеджера актов.
WATCHDOG_THRESHOLD = DEADLINE


# --- вид мира по записям кадра: сравнение «до/после» загрузки без ссылок на живые объекты -------------------------

def _chunk_sig(record):
    """Подпись чанка из записи: текстовый — (id, текст, подсказка, расширение, мета); бинарный — (id, размер, …)."""
    label = record.label
    if label == frame_records.LABEL_TEXT_CHUNK:
        payload = ('t', record.fields[4])
    elif label in (frame_records.LABEL_BINARY_CHUNK_BODY_REF, frame_records.LABEL_BINARY_CHUNK_INLINE,
                   frame_records.LABEL_BINARY_CHUNK_FILE):
        payload = ('b', record.fields[4])
    else:
        raise AssertionError(f'чанк в записи сообщения — текстовый или бинарный, получено 0x{label:04X}')
    return (record.fields[1], payload, record.fields[2], record.fields[3],
            tuple(sorted(frame_records.meta_pairs(record.fields[-1]))))


def _message_sig(record):
    _v, identifier, author_kind, author, time, _generation, meta, chunks = record.fields
    return (identifier, author_kind, author, time, tuple(sorted(frame_records.meta_pairs(meta))),
            tuple(_chunk_sig(chunk) for chunk in chunks))


def world_view(frame):
    """Вид мира из записей активностей I-кадра: `{id: (вид, эмиттер, комната, имя тула, владелец, аргументы,
    проверка, время создания, родословная, корневая ли, мета, лента | None, id корневой, изоляция, состояние
    оболочки)}`. Поколения
    (ленты и сообщений) в вид не входят — канон 090 §1.1: счётчики не восстанавливаются."""
    out = {}
    for record in frame.records:
        if record.label != frame_records.LABEL_ACTIVITY:
            continue
        (_v, identifier, kind, emitter, room, tool_name, tool_owner, arguments, launch_checked, created, lineage,
         is_root, meta, feed, root_id, isolation, shell_state) = record.fields
        feed_view = None
        if feed is not None:
            feed_view = tuple(_message_sig(message) for message in frame_records.feed_messages(feed))
        out[identifier] = (kind, emitter, room, tool_name, tool_owner, arguments, launch_checked, created,
                           tuple(card.fields[1:] for card in lineage), is_root,
                           tuple(sorted(frame_records.meta_pairs(meta))), feed_view, root_id, isolation, shell_state)
    return out


def globals_view(frame):
    return {record.fields[1]: record.fields[2] for record in frame.records
            if record.label == frame_records.LABEL_GLOBAL_VAR}


def states_view(frame, label):
    """Состояния модулей или тулов из кадра: `{имя | id: (вид, значение)}`."""
    return {record.fields[1]: (record.fields[2], record.fields[3]) for record in frame.records if record.label == label}


def body_bytes(values):
    """Байты вложенных тел из значений кадра (сторона без ядра), по порядку записей."""
    return tuple(bytes(value.fields[4]) for value in values
                 if isinstance(value, Record) and value.label == LABEL_BODY and value.fields[3] == 'bytes')


class _SnapshotsMixin:
    def make_snapshot_kernel(self, **overrides):
        overrides.setdefault('snapshot_module_state_warning', WARNING_THRESHOLD)
        overrides.setdefault('atomic_act_threshold', WATCHDOG_THRESHOLD)
        return self.make_tools_kernel(**overrides)

    @staticmethod
    def load(kernel, set_name, table=None):
        return kernel.modules.kernel_load_modules_non_atomic(set_dir(set_name), table if table is not None else {})

    @staticmethod
    def context(kernel, module='tester', **settings):
        """Контекст захвата от имени модуля; настройки — поля `CaptureSettings`."""
        with as_module(module):
            return kernel.snapshots.kernel_create_capture_context_atomic(CaptureSettings(**settings))

    @staticmethod
    def release(kernel, context, module='tester'):
        with as_module(module):
            kernel.snapshots.kernel_release_capture_context_atomic(context)

    async def p_frames_until_child_frames(self, context, rooms=(), seconds=CHILD_DEADLINE):
        """P-кадры сквозного контекста, пока в них не приехали вложенные кадры детей: всех миров `rooms` (значения
        идентификаторов комнат) либо, если `rooms` пусто, хотя бы одного. Вложенный кадр ребёнка — признак, что у
        ребёнка завёлся зеркальный контекст и «создать» до него дошло; журнал пополняют и факты процессов, поэтому
        ждать «записей ≥ 1» мало. Первый I контекста вызывающий снимает до этого."""
        frames, seen = [], set()
        wanted = set(rooms)

        def captured():
            frame = context.try_capture_p_frame()
            frames.append(frame)
            seen.update(frame_records.child_frame_room(record) for record in frame.records
                        if record.label == frame_records.LABEL_CHILD_FRAME)
            return wanted <= seen if wanted else bool(seen)
        if not await wait_until_async(captured, seconds):
            self.fail(f'кадры зеркал детей не пришли за {seconds} с: ждали {sorted(wanted) or "любого"}, пришли {sorted(seen)}')
        return frames

    # --- разбор кадра ---

    @staticmethod
    def records(frame, label=None):
        """Записи кадра (до укладки) — все или одной метки."""
        return tuple(record for record in frame.records if label is None or record.label == label)

    @staticmethod
    def header(frame):
        return frame_records.parse_header(frame.records[0])

    @staticmethod
    def unpack(data):
        """Байты кадра → значения верхнего уровня стороной без ядра: записи тел скормлены контексту, сущности
        зарегистрированных видов (сообщения, чанки, мета) восстановлены, записи кадра — данные."""
        values, offset = kernel_deserialize_non_atomic(data)
        assert offset == len(data), 'кадр — ровно один блок'
        context = DetachedUnpackContext()
        out = []
        for value in values:
            if isinstance(value, Record) and value.label == LABEL_BODY:
                context.feed_body_non_atomic(value)
                out.append(value)
            else:
                out.append(context.unpack_value_non_atomic(value))
        return tuple(out)

    def unpacked(self, frame, label):
        """Записи заданной метки из байтов кадра (сторона без ядра)."""
        return tuple(value for value in self.unpack(frame.bytes) if isinstance(value, Record) and value.label == label)

    @staticmethod
    def activity_record(frame, activity_id):
        """Запись активности из I-кадра по идентификатору или `None`."""
        for record in frame.records:
            if record.label == frame_records.LABEL_ACTIVITY and record.fields[1] == activity_id.value:
                return record
        return None

    # --- загрузка (1.15в) ---

    @staticmethod
    async def materialize(kernel, i_frame, p_frames=(), bodies=None, params=None, module='tester'):
        with as_module(module):
            return await kernel.snapshots.kernel_materialize_snapshot_async(i_frame, p_frames, bodies, params)

    @staticmethod
    def set_snapshot(kernel, materialized, params=None, module='tester'):
        with as_module(module):
            return kernel.snapshots.kernel_set_snapshot_long_atomic(materialized, params)

    async def load_world(self, kernel, i_frame, p_frames=(), bodies=None, params=None, module='tester'):
        """Две фазы подряд от имени модуля; возвращает итог вливания."""
        materialized = await self.materialize(kernel, i_frame, p_frames, bodies, params, module)
        return self.set_snapshot(kernel, materialized, params, module)

    def snapshot_i(self, kernel, **settings):
        """Свежий контекст → один I-кадр (контекст тут же освобождён): вид мира для сравнения."""
        context = self.context(kernel, **settings)
        try:
            return context.capture_frame()
        finally:
            self.release(kernel, context)

    @staticmethod
    def feed_texts(activity_record):
        """Тексты сообщений ленты из записи активности (текстовые чанки склеены)."""
        feed = frame_records.activity_feed(activity_record)
        out = []
        for message in frame_records.feed_messages(feed):
            out.append(''.join(chunk.fields[4] for chunk in frame_records.message_chunks(message)
                               if chunk.label == frame_records.LABEL_TEXT_CHUNK))
        return out


class SnapshotsContractCase(_SnapshotsMixin, ToolsContractCase):
    pass


class SnapshotsAsyncContractCase(_SnapshotsMixin, ToolsAsyncContractCase):
    pass
