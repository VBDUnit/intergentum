# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда транспорта: эхо-дети на настоящих процессах (`echo_native_child.py`, `echo_text_child.py`),
окружение с корнем системы в `PYTHONPATH`, закрытие от имени владельца талонов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import sys

from tests._support.frames import as_module
from tests._support.waiting import CHILD_DEADLINE, within
from tests.base import ROOT

__all__ = ('HERE', 'ROOT', 'NATIVE_CHILD', 'TEXT_CHILD', 'CHILD_DEADLINE', 'within', 'env', 'close_as_owner')

HERE = os.path.dirname(os.path.abspath(__file__))
NATIVE_CHILD = [sys.executable, os.path.join(HERE, 'echo_native_child.py')]
TEXT_CHILD = [sys.executable, os.path.join(HERE, 'echo_text_child.py')]


def env():
    """Окружение ребёнка: корень системы первым в `PYTHONPATH`."""
    env = dict(os.environ)
    env['PYTHONPATH'] = ROOT + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    return env


async def close_as_owner(child, link):
    """Талоны выданы владельцу — закрывать ими тоже владельцу (идентичность вызывающего, арх 041 §5)."""
    with as_module('owner'):
        await link.close_async()
        await child.close_async()
