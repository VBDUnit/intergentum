# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поле известного типа аннотировано этим типом, не `object` (второе ревью, R-06; навык `general-coding` §8):
время — `datetime`, идентификаторы — `Identifier`, запись скоупа — `dict`. Счётчик таймаута тула ведётся в тактах
тикера (арх 044 §7б) и так и назван (R-18); форм времени у двери `system_acts` — одна на сущности (S-17)."""
import datetime
import types

from kernel import system_acts
from kernel.activities import model as activities_model
from kernel.entities import activity, feed, message
from kernel.entities.identifiers import Identifier
from kernel.entities.meta import MetaMutation
from kernel.events.model import EventPayload
from kernel.notifications import Notification
from kernel.tools import model as tools_model
from tests.base import FmaosTestCase

DATETIME_FIELDS = (
    (EventPayload, 'time'), (Notification, 'time'), (activity.ActivityInfo, 'created'),
    (tools_model.RunningTool, 'started'), (message.MessageSnapshot, 'time'),
)
IDENTIFIER_FIELDS = (
    (activities_model.MessagePayload, 'activity_id'), (activities_model.MessagePayload, 'message_id'),
    (activities_model.MessagesPayload, 'activity_id'), (activities_model.MessageChangePayload, 'message_id'),
    (activities_model.ActivityPayload, 'activity_id'), (activities_model.ActivityPayload, 'emitter_id'),
    (activities_model.ActivityPayload, 'room_id'), (activities_model.ActivityPayload, 'root_activity_id'),
    (activities_model.ActivityDeletePayload, 'activity_id'), (activities_model.ActivityDeletePayload, 'room_id'),
    (tools_model.ToolFinishedPayload, 'activity_id'), (tools_model.ToolFinishedPayload, 'room_id'),
    (tools_model.RunningTool, 'activity_id'), (tools_model.RunningTool, 'room_id'),
    (activity.LineageCard, 'activity_id'), (activity.LineageCard, 'room_id'), (activity.ActivityInfo, 'id'),
    (activity.ActivityInfo, 'emitter_id'), (activity.ActivityInfo, 'room_id'), (activity.RoomInfo, 'root_activity_id'),
    (message.ChunkStub, 'id'), (message.MessageSnapshot, 'id'), (message.MessageSnapshot, 'author'),
    (feed.FeedSnapshot, 'activity_id'),
)


def _members(annotation):
    return set(annotation.__args__) if isinstance(annotation, types.UnionType) else {annotation}


def _annotation(cls, field):
    for klass in cls.__mro__:
        if field in getattr(klass, '__annotations__', {}):
            return klass.__annotations__[field]
    raise AssertionError(f'{cls.__name__}: поля {field!r} нет')


class TypeHonestyTest(FmaosTestCase):
    def test_time_fields_are_datetime(self):
        for cls, field in DATETIME_FIELDS:
            with self.subTest(cls=cls.__name__, field=field):
                members = _members(_annotation(cls, field))
                self.assertIn(datetime.datetime, members)
                self.assertNotIn(object, members)

    def test_identifier_fields_are_identifiers(self):
        for cls, field in IDENTIFIER_FIELDS:
            with self.subTest(cls=cls.__name__, field=field):
                members = _members(_annotation(cls, field))
                self.assertIn(Identifier, members)
                self.assertNotIn(object, members)

    def test_scope_record_is_a_value_dict(self):
        self.assertEqual(_members(_annotation(MetaMutation, 'record')), {dict, type(None)})

    def test_tool_timeout_counter_is_named_in_ticks(self):
        fields = {field.name: field.type for field in tools_model.RunningTool.__dataclass_fields__.values()}
        self.assertIn('elapsed_ticks', fields)
        self.assertNotIn('elapsed', fields, 'число без единицы рядом с секундами таймаута — ложь')
        self.assertIs(fields['elapsed_ticks'], int)

    def test_tool_name_of_a_card_may_be_none(self):
        self.assertEqual(_members(_annotation(activity.ToolActivityInfo, 'tool_name')), {str, type(None)})

    def test_one_time_form_for_entities(self):
        for name in ('local_time', 'local_day_time'):
            self.assertFalse(hasattr(system_acts, name), f'{name}: лишняя форма времени у двери')
        for name in ('monotonic', 'monotonic_or_none', 'local_datetime', 'local_datetime_or_none',
                     'wall_clock_text', 'wall_clock_text_or_dash'):
            self.assertTrue(callable(getattr(system_acts, name, None)), name)
