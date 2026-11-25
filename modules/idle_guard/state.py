# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мост из обработчиков в сканер. Реестрами расследований владеет задача сканера."""
from sync import Atomic, ConcurrentDict, ConcurrentQueue

EXPECTED = 'idle_guard.inactivity_expected'
POLICY = 'idle_guard.policy'
DISABLE = 'inference.disable'
PHASE = 'inference.phase'
STREAM = 'inference.token_receiving'
INTERRUPTED = 'inference.interrupted'
PROTOCOL = 'idle_guard.protocol'


def reset():
    global CTX, SETTINGS, BANKS, POLICIES, EVENTS, EPOCH, WRITES, SUBSCRIPTIONS, EMPTY_SUBSCRIPTION, TASK
    CTX = SETTINGS = BANKS = POLICIES = TASK = EMPTY_SUBSCRIPTION = None
    EVENTS = ConcurrentQueue(name='idle_guard.events')
    EPOCH = Atomic(0)
    WRITES = ConcurrentDict(name='idle_guard.writes')
    SUBSCRIPTIONS = ()


reset()
