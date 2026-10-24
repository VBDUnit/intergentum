# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля (арх §8): список защищённых ключей монтажа и смысл тула для связей (конвенция 060)."""
from modules.basic_tools import state

LINK_MESSAGE = 'message'
LINK_WAIT = 'wait'
TARGET_ARGUMENT = 'target_activity_id'
#: Смысл тулов для связей (арх §8 + В16: `cancel_wait` — это сообщение ожидающему).
SEMANTICS = {
    'send_message': {'kind': LINK_MESSAGE, 'target_argument': TARGET_ARGUMENT},
    'send_message_interroom': {'kind': LINK_MESSAGE, 'target_argument': TARGET_ARGUMENT},
    'send_to_descendant': {'kind': LINK_MESSAGE, 'target_argument': TARGET_ARGUMENT},
    'cancel_wait': {'kind': LINK_MESSAGE, 'target_argument': TARGET_ARGUMENT},
    'wait_activity': {'kind': LINK_WAIT, 'target_argument': TARGET_ARGUMENT},
    'wait_agent': {'kind': LINK_WAIT, 'target_argument': TARGET_ARGUMENT},
    'wait_tool': {'kind': LINK_WAIT, 'target_argument': TARGET_ARGUMENT},
    'send_to_parent': {'kind': LINK_MESSAGE, 'target_argument': None},
    'send_to_parent_agent': {'kind': LINK_MESSAGE, 'target_argument': None},
    'send_to_parent_tool': {'kind': LINK_MESSAGE, 'target_argument': None},
    'send_to_parent_interroom': {'kind': LINK_MESSAGE, 'target_argument': None},
}


def basic_tools_protected_meta_keys():
    """Кортеж пар `(ключ меты, only_if_empty)` из `[protected].meta_keys`."""
    return tuple(state.PROTECTED)


def get_tool_link_semantics(tool_name):
    """Смысл тула для связей: словарь `{kind, target_argument}` либо `None` (рассылки и прочие тулы — не связь)."""
    semantics = SEMANTICS.get(str(tool_name).casefold()) if isinstance(tool_name, str) else None
    return dict(semantics) if semantics is not None else None
