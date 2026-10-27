# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лимиты обратной связи сервера (концепт «Техническая сторона»; арх §13 `[limits]`): защита системы от сервера,
который засыпает её уведомлениями и запросами к модели.

Учёт — на соединение (одна жизнь сервера). Три вида: `notification` (уведомления в ленты), `llm` (запросы к модели),
`request` (любые запросы сервера). У каждого — потолок за жизнь соединения и в минуту, у уведомления и запроса к модели
— ещё и потолок длины. Минута меряется рабочими часами ядра (`kernel_get_coarse_time_atomic().work`): пауза мира её
не двигает, а сервер на паузе всё равно не обслуживается.

Превышение — отказ этому уведомлению или запросу, WARNING `mcp_tools.limits_exceeded` (не чаще раза в минуту на вид)
и счёт превышений. Что делать на N-м превышении — `[limits].overflow`: `ignore_after` — после стольких превышений
вид у сервера больше не принимается вовсе; `kill_after` — сервер останавливается (у stdio — процесс деревом). 0 —
никогда. Пороги вместо деревьев движка правил — решение архитектора по вопросу В3; до отказа сервера обычно
доводит не лимит, а пауза ингибитора (`feedback.inhibitor`).
"""
import collections

from kernel.notifications import SEVERITY_WARNING

NOTIFICATION = 'notification'
LLM = 'llm'
REQUEST = 'request'
KINDS = (NOTIFICATION, LLM, REQUEST)
#: Окно «в минуту», секунды рабочих часов.
WINDOW = 60.0


class Refused(Exception):
    """Лимит не пустил: `reason` — словами (уходит серверу ответом-ошибкой и оператору оповещением)."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class Limiter:
    def __init__(self, ctx, server_name, settings, on_kill):
        self.ctx = ctx
        self.server_name = server_name
        self.settings = settings
        self._on_kill = on_kill
        self._totals = dict.fromkeys(KINDS, 0)
        self._recent = {kind: collections.deque() for kind in KINDS}
        self._overflows = dict.fromkeys(KINDS, 0)
        self._last_notice = {}
        self.killed = False

    def _now(self):
        return self.ctx.kernel_get_coarse_time_atomic().work

    def _caps(self, kind):
        limits = self.settings.limits
        return {NOTIFICATION: (limits.max_notifications, limits.max_notifications_per_min),
                LLM: (limits.max_llm_requests, limits.max_llm_requests_per_min),
                REQUEST: (limits.max_requests, limits.max_requests_per_min)}[kind]

    def check(self, kind, length=None, max_length=None):
        """Пустить ли ещё одно; нет — `Refused`. Принятое учитывается сразу."""
        overflow = self.settings.limits.overflow
        if overflow.ignore_after and self._overflows[kind] >= overflow.ignore_after:
            raise Refused(f'{kind}: сервер игнорируется после {self._overflows[kind]} превышений лимитов')
        total_cap, minute_cap = self._caps(kind)
        now = self._now()
        recent = self._recent[kind]
        while recent and now - recent[0] >= WINDOW:
            recent.popleft()
        reason = None
        if max_length and length is not None and length > max_length:
            reason = f'{kind}: длина {length} больше {max_length}'
        elif total_cap and self._totals[kind] >= total_cap:
            reason = f'{kind}: исчерпан потолок {total_cap} за жизнь соединения'
        elif minute_cap and len(recent) >= minute_cap:
            reason = f'{kind}: больше {minute_cap} в минуту'
        if reason is not None:
            self._overflow(kind, reason, now)
            raise Refused(reason)
        self._totals[kind] += 1
        recent.append(now)

    def _overflow(self, kind, reason, now):
        self._overflows[kind] += 1
        last = self._last_notice.get(kind)
        if last is None or now - last >= WINDOW:
            self._last_notice[kind] = now
            self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.limits_exceeded',
                                          f'сервер MCP {self.server_name!r}: {reason} (превышений: '
                                          f'{self._overflows[kind]})')
        kill_after = self.settings.limits.overflow.kill_after
        if kill_after and self._overflows[kind] >= kill_after and not self.killed:
            self.killed = True
            self._on_kill(f'остановлен за превышения лимитов обратной связи ({reason})')
