# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D1 — литеральный (П1 канона): один символ подряд в самом конце потока («!!!!!!…», «ааааа…»). Аварийный и самый
дешёвый: считается хвост поля, окна не нужно. Ряд должен упираться в конец текста — модель, сама вышедшая из ряда,
не зациклена (критерий владельца 12.11: петля не кончается). Оформление (разделители, цифры, пробелы) — с порога
`filler`: линейки законны."""
from modules.loop_guard.detectors.base import StreamDetector, StreamTarget, branch_of, only, positive
from modules.loop_guard.detectors.legit import is_filler
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import fingerprint

KEYS = ('confirm', 'severe', 'filler')


class LiteralDetector(StreamDetector):
    name = 'literal'

    def check(self, params):
        only(params, KEYS)
        checked = {'confirm': positive(params, 'confirm', 32), 'severe': positive(params, 'severe', 64),
                   'filler': positive(params, 'filler', 256)}
        if checked['severe'] < checked['confirm']:
            raise ValueError('severe не меньше confirm')
        return checked

    def portion(self, ctx, text, start, params, message_id, field, window, notes):
        if not text:
            return None
        char = text[-1]
        run = 1
        limit = max(params['severe'], params['filler'])
        while run < len(text) and run < limit and text[-1 - run] == char:
            run += 1
        if is_filler(char):
            if run < params['filler']:
                return None
            level = guardkit.CONFIRMED
        elif run >= params['severe']:
            level = guardkit.SEVERE
        elif run >= params['confirm']:
            level = guardkit.CONFIRMED
        else:
            return None
        return guardkit.Verdict(self.name, level, self.scope, key=fingerprint(char), period=1, repeats=run,
                                target=StreamTarget(message_id, field, 1), source=self.name,
                                branch=branch_of(field))
