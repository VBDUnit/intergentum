# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов снятия снимков (ТЗ 1.15 §2.3–§2.4, §3 «1.15б»; записка `design_snapshots_and_world_lock.md`
§5–§7).

Ядро «в одиночестве» со всеми подсистемами; контексты захвата создаются от имени модуля-кадра `tester` (как сделает
`ModuleContext`); модули-фикстуры со состоянием — наборы `tests/_dummies/snapshots/<набор>/`. Кадр разбирается
двумя дорогами: по `frame.records` (записи до укладки в байты — то, что видело событие) и по байтам стороной без ядра
(`DetachedUnpackContext`), чтобы постулат «кадр — снимки, не ссылки» проверялся на том, что реально уехало.
"""
import os
import sys

from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization.structural import LABEL_BODY, DetachedUnpackContext
from kernel.snapshots import CaptureSettings, FRAME_I, FRAME_P, records as frame_records
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import (ToolsAsyncContractCase, ToolsContractCase, as_activity,
                                                          as_module)
from tests.contract.sync._support import DEADLINE

__all__ = ('SnapshotsContractCase', 'SnapshotsAsyncContractCase', 'as_module', 'as_activity', 'DEADLINE', 'set_dir',
           'module_state', 'FRAME_I', 'FRAME_P', 'CaptureSettings', 'frame_records', 'Record', 'SETS_DIR',
           'WARNING_THRESHOLD')

SETS_DIR = os.path.join(ROOT, 'tests', '_dummies', 'snapshots')
#: Порог замера функций состояния в тестах: медленная фикстура держит 30 мс, обычная — микросекунды.
WARNING_THRESHOLD = 0.02


def set_dir(name):
    path = os.path.join(SETS_DIR, name)
    if not os.path.isdir(path):
        raise FileNotFoundError(f'набора фикстур {name} нет: {path}')
    return path


def module_state(name):
    """Модуль `state` фикстуры (`modules.<имя>.state`), уже импортированный её `init`."""
    return sys.modules[f'modules.{name}.state']


class _SnapshotsMixin:
    def make_snapshot_kernel(self, **overrides):
        overrides.setdefault('snapshot_module_state_warning', WARNING_THRESHOLD)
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
