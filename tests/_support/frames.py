# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кадры контекста действия для тестов: идентичность модуля и тела тула без `ModuleContext`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.action_context import ActionFrame, frame_scope

__all__ = ('as_module', 'as_activity')


def as_module(name):
    """Кадр «функция модуля»: идентичность регистратора и вызывающего берётся из контекста, как её подставил бы
    `ModuleContext` модуля `name`."""
    return frame_scope(ActionFrame(kind='module_function', module=name))


def as_activity(module, activity_id, room_id=None):
    """Кадр тела тула: активность и комната в контексте (автор сообщения по умолчанию — отсюда)."""
    return frame_scope(ActionFrame(kind='tool_body', module=module, activity=activity_id, room=room_id))
