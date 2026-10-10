# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечисления ядра объявлены константами у файла-владельца (второе ревью, S-08, S-09, S-11, S-12): уровни
оповещений, виды кадров контекста, виды гейтов замка, префикс ядра, коды языков; «ядро как владелец» — одно имя.
Литералы этих перечислений вне владельца ловит правило линтера `enumeration_literal_outside_owner`."""
from kernel import action_context, atomic, language, notifications
from kernel.entities import meta
from kernel import events
from kernel.globals import values as globals_values
from kernel.lib import names
from kernel.tools import gates as tools_gates
from tests.base import FmaosTestCase


class EnumerationConstantsTest(FmaosTestCase):
    def test_severities(self):
        expected = (notifications.SEVERITY_TRACE, notifications.SEVERITY_DEBUG, notifications.SEVERITY_INFO,
                    notifications.SEVERITY_WARNING, notifications.SEVERITY_ERROR, notifications.SEVERITY_CRITICAL)
        self.assertEqual(expected, ('TRACE', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'))
        self.assertEqual(notifications.SEVERITIES, expected)
        self.assertEqual(notifications.STDERR_FROM, notifications.SEVERITY_ERROR)

    def test_frame_kinds(self):
        constants = (action_context.FRAME_MODULE_FUNCTION, action_context.FRAME_TOOL_BODY, action_context.FRAME_HANDLER,
                     action_context.FRAME_ACT, action_context.FRAME_PUBLIC_FUNCTION, action_context.FRAME_EFFECTOR,
                     action_context.FRAME_ATOMIC_OPERATION, action_context.FRAME_TASK,
                     action_context.FRAME_SNAPSHOT_LOAD)
        self.assertEqual(constants, ('module_function', 'tool_body', 'handler', 'act', 'public_function', 'effector',
                                     'atomic_operation', 'task', 'snapshot_load'))
        self.assertEqual(action_context.FRAME_KINDS, frozenset(constants))

    def test_gate_kinds(self):
        constants = (atomic.GATE_ACT, atomic.GATE_ATOMIC_ACT, atomic.GATE_WAIT, atomic.GATE_RENDER,
                     atomic.GATE_ITERATIVE_SEARCH, atomic.GATE_LONG_ATOMIC, atomic.GATE_ASYNC, atomic.GATE_TASK_WAIT)
        self.assertEqual(constants, ('act', 'atomic_act', 'wait', 'render', 'iterative_search', 'long_atomic', 'async',
                                     'task_wait'))
        self.assertEqual(atomic.GATED_KINDS, frozenset(constants))

    def test_kernel_prefix_has_one_owner(self):
        self.assertEqual(names.KERNEL_PREFIX, 'kernel_')
        # Гейт тулов с захода 1.13 не сравнивает префикс сам — зовёт общий гейт «не ядро» из либы имён.
        self.assertIs(tools_gates.check_not_kernel_name, names.check_not_kernel_name)
        self.assertIs(globals_values.KERNEL_PREFIX, names.KERNEL_PREFIX)

    def test_kernel_identity_has_one_name(self):
        self.assertEqual(action_context.KERNEL_IDENTITY, 'kernel')
        for module in (events, events.manager, meta):
            self.assertFalse(hasattr(module, 'KERNEL_OWNER'), f'{module.__name__}: алиас идентичности ядра')

    def test_language_codes(self):
        self.assertEqual((language.RUSSIAN, language.ENGLISH), ('ru', 'en'))
        self.assertEqual(language.SUPPORTED_LANGUAGES, (language.RUSSIAN, language.ENGLISH))
        self.assertEqual(language.DEFAULT_LANGUAGE, language.ENGLISH)
