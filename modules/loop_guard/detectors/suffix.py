# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D2 — подстрочный, основной (П1 канона); D3 — его же дешёвый триггер на коротком окне.

Поиск — `repeats.find`: детектор повторений ядра находит в конце текста блок, повторённый подряд целиком, без вставок
между повторами — ровно критерий петли владельца (12.11); короткие блоки — символами по хвосту, длинные (абзац) — по
строкам и предложениям всего поля. Блок короче `min_block` считается группами: для
«abc» × 100 группа — 7 блоков (21 символ), значит 14 «повторов». Так короткая фраза по кругу ловится, а «ха-ха» — нет.
Уровень: `suspect` повторов — подозрение (журнал), `confirm` — петля (внутри блока кода — `code_confirm`), `severe` —
тяжёлый. Блок-оформление (линейки) — не петля (D9)."""
from modules.loop_guard import repeats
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
        found = _groups(repeats.by_chars(ctx, text, params['trigger_chars']), params)
        return found is not None and found[1] >= params['suspect']

    def portion(self, ctx, text, start, params, message_id, field, window, notes):
        found = _groups(repeats.find(ctx, text, window, cache=notes.setdefault('units', {})), params)
        if found is None:
            return None
        loop, groups = found
        if groups < params['suspect']:
            return None
        confirm = params['code_confirm'] if in_code(text, loop.start) else params['confirm']
        if groups >= max(params['severe'], confirm):
            level = guardkit.SEVERE
        elif groups >= confirm:
            level = guardkit.CONFIRMED
        else:
            level = guardkit.SUSPECT
        return guardkit.Verdict(self.name, level, self.scope, key=fingerprint(normalized(loop.pattern)),
                                period=loop.period, repeats=groups,
                                target=StreamTarget(message_id, field, loop.period), source=self.name,
                                branch=branch_of(field))


def _groups(loop, params):
    """Повтор и число групп по `min_block` символов → `(Loop, группы)` или `None`: блок короче `min_block` считается
    группами (для «abc» × 100 группа — 7 блоков); блок-оформление (линейки) — не петля (D9)."""
    if loop is None or not loop.pattern.strip() or is_filler(loop.pattern):
        return None
    group = -(-params['min_block'] // loop.period)
    return loop, loop.repeats // group
