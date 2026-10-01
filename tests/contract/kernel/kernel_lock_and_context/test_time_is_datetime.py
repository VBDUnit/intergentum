# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Время сущностей — всегда `datetime` с поясом из одного источника (вердикт архитектора по F-17 ревизии 1.1–1.10):
создание активности, старт исполнения тула, время события, запись скоупа меты, оповещение. Текст `ЧЧ:ММ:СС.ммм` —
только строки boot-лога."""
import datetime

from kernel import system_acts
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.meta import AREA_GLOBAL, Meta
from kernel.events import FORM_SYNC
from kernel.tools import ToolArgument
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase, UnitsContractCase, as_module
from tests.contract.sync._support import DEADLINE

EVENT = 'time_probe_seen_non_atomic'


def _aware(value):
    return isinstance(value, datetime.datetime) and value.tzinfo is not None


class TimeIsDatetimeTest(UnitsContractCase):
    def test_one_source_and_entities_carry_it(self):
        kernel = self.make_units_kernel()
        now = system_acts.local_datetime()
        self.assertTrue(_aware(now))
        room_id, root = self.room(kernel)
        info = kernel.activities.kernel_get_activity_info_atomic(root)
        self.assertTrue(_aware(info.created), info.created)
        self.assertTrue(_aware(kernel.activities.kernel_get_activity_atomic(room_id).created))
        kernel.events.kernel_register_event_kind_atomic(EVENT, 'тестовый тип', 'outside_lock')
        seen = []
        with as_module('a'):
            kernel.events.kernel_subscribe_atomic(EVENT, lambda payload: seen.append(payload) and None, FORM_SYNC)
            from kernel.events import EventPayload
            kernel.events.kernel_emit_non_atomic(EVENT, EventPayload())
        self.assertTrue(_aware(seen[0].time), seen[0].time)
        meta = Meta()
        with as_module('a'):
            with meta.scope(AREA_GLOBAL, 'busy'):
                record = meta.get(AREA_GLOBAL, 'busy')[0]
        self.assertTrue(_aware(record['entered']), record)
        entry = kernel.notifications.kernel_notify_atomic('INFO', 'test.time', 'x')
        self.assertTrue(_aware(entry.time), entry.time)
        self.assertNotIn('wall_clock_text', open('kernel/entities/meta.py', encoding='utf-8').read())


class ExecutionStartIsDatetimeTest(UnitsAsyncContractCase):
    async def test_running_tool_started_is_datetime(self):
        kernel = self.make_units_kernel(kernel_language='en')
        import asyncio

        async def slow(**kwargs):
            await asyncio.sleep(0.2)

        with as_module('tester'):
            kernel.tools.kernel_register_tool_atomic('slow', slow, {'ru': 'тул', 'en': 'tool'},
                                                     (ToolArgument('x', 'text', {'ru': 'х', 'en': 'x'}, optional=True),),
                                                     default_timeout=0)
        room_id, root = self.room(kernel)
        with as_module('tester'):
            kernel.activities.kernel_create_tool_activity_atomic(root, ToolLaunchParams('slow', ()))
        running = [item for item in kernel.tools.kernel_get_running_tools_atomic() if item.tool_name == 'slow']
        self.assertEqual(len(running), 1)
        self.assertTrue(_aware(running[0].started), running[0].started)
