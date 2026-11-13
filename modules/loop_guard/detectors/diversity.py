# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D4 — вырождение словаря (П1 канона; спека §D4 [замер LoopGuard]): модель ещё не повторяет текст буквально, но
словарь хвоста беднеет — семантический повтор идёт раньше текстового [замер Circular Reasoning].

Две метрики хвоста поля (последние `[window].stream_chars` символов):
- TTR — доля разных слов среди последних `words` слов;
- CR — сжимаемость хвоста (`zlib`, длина сжатого к исходной): однообразный текст сжимается сильнее.

Канон: одна метрика низкая — подозрение, обе — подтверждение. Пороги — гипотезы под калибровку журналом: в связной
прозе TTR окна в 256 слов около 0,5–0,7, а CR около 0,4–0,5; петля опускает обе. Считается раз в `every` символов
поля (сжатие хвоста — десятки микросекунд, на каждую порцию незачем).

Неточный детектор: только журнал (решение владельца 12.11 — лечится лишь точный повтор), и после порога анализа.
Вердикт — только когда уровень поднялся. Подозрение учащает поиск точного повтора (П1)."""
import zlib

from modules.loop_guard.detectors.base import StreamDetector, StreamTarget, branch_of, only, positive, ratio
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import fingerprint

KEYS = ('words', 'ttr', 'cr', 'every')


class DiversityDetector(StreamDetector):
    name = 'diversity'
    exact = False

    def check(self, params):
        only(params, KEYS)
        return {'words': positive(params, 'words', 256), 'ttr': ratio(params, 'ttr', 0.3),
                'cr': ratio(params, 'cr', 0.25), 'every': positive(params, 'every', 1024)}

    def portion(self, ctx, text, start, params, message_id, field, window, notes):
        if len(text) - notes.get('at', 0) < params['every']:
            return None
        notes['at'] = len(text)
        tail = text[-window:]
        words = tail.lower().split()[-params['words']:]
        if len(words) < params['words']:
            return None                                  # хвост короче окна слов — мерить рано
        ttr = len(set(words)) / len(words)
        raw = tail.encode('utf-8')
        cr = len(zlib.compress(raw)) / len(raw)
        low = (ttr <= params['ttr']) + (cr <= params['cr'])
        level = (guardkit.NONE, guardkit.SUSPECT, guardkit.CONFIRMED)[low]
        if level <= notes.get('level', guardkit.NONE):
            return None
        notes['level'] = level
        return guardkit.Verdict(self.name, level, self.scope, key=fingerprint(f'{self.name}:{message_id}:{field}'),
                                target=StreamTarget(message_id, field, 0), source=self.name, advisory=True,
                                branch=branch_of(field), note=f'TTR {ttr:.2f}, CR {cr:.2f}')
