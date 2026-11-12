# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D6 — межсообщенческий (П1 канона): кольцо отпечатков сообщений ленты агента — свои и чужие по порядку.

- Монолог: одно и то же своё сообщение `monologue` раз подряд без чужих между (критерий владельца: без вставок).
  Одинаковые «ок» в ответ на разные реплики — не петля: чужие реплики между ними разные, повтора нет.
- Пинг-понг: пара «своё — чужое» (или длиннее) `ping_pong` раз подряд одинаково.
Прицел сверлу — свои сообщения-копии без первого вхождения."""
from modules.loop_guard.detectors.base import FeedDetector, FeedTarget, only, positive
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import fingerprint

KEYS = ('monologue', 'ping_pong')


class MessagesDetector(FeedDetector):
    name = 'messages'

    def check(self, params):
        only(params, KEYS)
        checked = {'monologue': positive(params, 'monologue', 3), 'ping_pong': positive(params, 'ping_pong', 6)}
        if checked['monologue'] < 2 or checked['ping_pong'] < 2:
            raise ValueError('повтор — от двух раз')
        return checked

    def message(self, ctx, memory, params):
        entries = tuple(memory.feed)
        repetition = ctx.kernel_find_repetition_atomic(tuple((own, mark) for own, mark, _id in entries), 1, 2)
        if repetition is None or not any(own for own, _mark in repetition.pattern):
            return None
        needed = params['monologue'] if repetition.period == 1 else params['ping_pong']
        if repetition.repeats >= needed:
            level = guardkit.CONFIRMED
        elif repetition.repeats >= max(2, needed - 1):
            level = guardkit.SUSPECT
        else:
            return None
        covered = entries[len(entries) - repetition.length:]
        copies = tuple(message_id for own, _mark, message_id in covered[repetition.period:] if own)
        mine = tuple(message_id for own, _mark, message_id in covered if own)
        key = fingerprint('|'.join(mark for _own, mark in repetition.pattern))
        return guardkit.Verdict(self.name, level, self.scope, key=key, period=repetition.period,
                                repeats=repetition.repeats, target=FeedTarget(copies, mine), source=self.name)
