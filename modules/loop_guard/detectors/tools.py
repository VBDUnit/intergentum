# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D7 — вызов тула по кругу (П1 канона, критичный): кольцо отпечатков троек «тул, аргументы, результат». Тот же вызов с
тем же результатом подряд — петля (цикл A→B→A→B — блок длины 2). Меняется результат — прогресс (опрос статуса), тройки
разные, повтора нет. Сверло ответы тулов не трогает (слоты — механика ядра): прицела нет, лечат пломба и сэмплинг."""
from modules.loop_guard.detectors.base import RING_TOOLS, FeedDetector, only, positive
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import fingerprint

KEYS = ('suspect', 'confirm')


class ToolsDetector(FeedDetector):
    name = 'tools'
    ring = RING_TOOLS

    def check(self, params):
        only(params, KEYS)
        checked = {'suspect': positive(params, 'suspect', 2), 'confirm': positive(params, 'confirm', 3)}
        if not 2 <= checked['suspect'] <= checked['confirm']:
            raise ValueError('нужно 2 ≤ suspect ≤ confirm')
        return checked

    def message(self, ctx, memory, params):
        repetition = ctx.kernel_find_repetition_atomic(tuple(mark for mark, _id in memory.tools), 1, 2)
        if repetition is None or repetition.repeats < params['suspect']:
            return None
        level = guardkit.CONFIRMED if repetition.repeats >= params['confirm'] else guardkit.SUSPECT
        return guardkit.Verdict(self.name, level, self.scope, key=fingerprint('|'.join(repetition.pattern)),
                                period=repetition.period, repeats=repetition.repeats, source=self.name)
