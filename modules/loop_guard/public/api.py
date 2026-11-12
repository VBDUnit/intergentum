# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции (арх §8). «Стук» (v26.40, вердикт архитектора): другой модуль прямо сообщает «этот агент
зациклился» — доверенный сигнал (публичные функции зовёт доверенный код), воспринимается как срабатывание детектора
указанного уровня: инцидент открывается или эскалируется сразу, минуя пороги, лечение — по лестнице политики."""
from kernel.entities.activity import AgentActivity
from modules.loop_guard import pipeline, policy, state
from modules.loop_guard.detectors.base import FEED
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import fingerprint, normalized

REPORT = 'report'


async def loop_guard_report_loop(activity_id, pattern=None, source='', severity='confirmed'):
    """→ `True` — инцидент открыт или эскалирован; `False` — этот паттерн уже лечится (идемпотентность). Не агент —
    `ValueError`; уровень — `suspect` / `confirmed` / `severe`."""
    ctx = state.CTX
    activity = ctx.kernel_find_activity_atomic(activity_id)
    if not isinstance(activity, AgentActivity):
        raise ValueError(f'{activity_id!r}: не агент — зацикливаться нечему')
    level = guardkit.level_of(severity)
    key = fingerprint(normalized(pattern)) if isinstance(pattern, str) and pattern else fingerprint(f'{REPORT}:{source}')
    found, incident = state.INCIDENTS.try_get(activity_id)
    if found and incident.key == key and incident.curing:
        return False
    verdict = guardkit.Verdict(REPORT, level, FEED, key=key, source=str(source) or REPORT)
    chosen, observe = policy.of(activity)
    decision = pipeline.judge(ctx, activity_id, verdict, chosen, observe)
    return decision.action in (guardkit.OPEN, guardkit.ESCALATE)


#: (имя, делегат, описание) — регистрирует `main.py` классом «асинхронная».
FUNCTIONS = (
    ('loop_guard_report_loop', loop_guard_report_loop,
     'сообщить, что агент зациклился (стук): инцидент открывается или эскалируется сразу, минуя пороги детекции, '
     'лечение — по лестнице политики агента; true — открыт или эскалирован, false — этот паттерн уже лечится'),
)
