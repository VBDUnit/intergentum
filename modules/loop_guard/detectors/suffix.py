# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D2 — подстрочный, основной (П1 канона); D3 — его же дешёвый триггер на коротком окне.

Детектор повторений ядра (`kernel_find_repetition_atomic`) находит в конце хвоста блок, повторённый подряд целиком,
без вставок между повторами — ровно критерий петли владельца (12.11). Блок короче `min_block` считается группами: для
«abc» × 100 группа — 7 блоков (21 символ), значит 14 «повторов». Так короткая фраза по кругу ловится, а «ха-ха» — нет.
Уровень: `suspect` повторов — подозрение (журнал), `confirm` — петля (внутри блока кода — `code_confirm`), `severe` —
тяжёлый. Блок-оформление (линейки) — не петля (D9)."""
from modules.loop_guard.detectors.base import StreamDetector, StreamTarget, branch_of, only, positive
from modules.loop_guard.detectors.legit import in_code, is_filler
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import fingerprint, normalized

KEYS = ('min_block', 'suspect', 'confirm', 'severe', 'code_confirm', 'trigger_chars')


class SuffixDetector(StreamDetector):
    name = 'suffix'
    expensive = True

    def check(self, params):
        only(params, KEYS)
        checked = {'min_block': positive(params, 'min_block', 20), 'suspect': positive(params, 'suspect', 3),
                   'confirm': positive(params, 'confirm', 5), 'severe': positive(params, 'severe', 10),
                   'code_confirm': positive(params, 'code_confirm', 8),
                   'trigger_chars': positive(params, 'trigger_chars', 512)}
        if not 2 <= checked['suspect'] <= checked['confirm'] <= checked['severe']:
            raise ValueError('нужно 2 ≤ suspect ≤ confirm ≤ severe')
        return checked

    def trigger(self, ctx, text, params):
        found = self._find(ctx, text[-params['trigger_chars']:], params)
        return found is not None and found[1] >= params['suspect']

    def portion(self, ctx, text, start, params, message_id, field, window, notes):
        found = self._find(ctx, text[-window:], params)
        if found is None:
            return None
        repetition, groups = found
        if groups < params['suspect']:
            return None
        confirm = params['code_confirm'] if in_code(text, len(text) - repetition.length) else params['confirm']
        if groups >= max(params['severe'], confirm):
            level = guardkit.SEVERE
        elif groups >= confirm:
            level = guardkit.CONFIRMED
        else:
            level = guardkit.SUSPECT
        block = ''.join(repetition.pattern)
        return guardkit.Verdict(self.name, level, self.scope, key=fingerprint(normalized(block)),
                                period=repetition.period, repeats=groups,
                                target=StreamTarget(message_id, field, repetition.period), source=self.name,
                                branch=branch_of(field))

    @staticmethod
    def _find(ctx, tail, params):
        """Повтор в конце `tail` и число групп по `min_block` символов → `(Repetition, группы)` или `None`."""
        repetition = ctx.kernel_find_repetition_atomic(tail, 1, 2)
        if repetition is None:
            return None
        block = ''.join(repetition.pattern)
        if not block.strip() or is_filler(block):
            return None
        group = -(-params['min_block'] // repetition.period)          # блоков в группе: до min_block символов
        return repetition, repetition.repeats // group
