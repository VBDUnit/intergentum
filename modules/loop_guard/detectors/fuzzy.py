# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""D8 — нечёткое сходство своих сообщений (П1 канона; спека §D8): сообщения не одинаковые (одинаковые ловит D6), но
почти — меняется номер попытки, одно слово. Мера — Жаккар по шинглам из `shingle` слов подряд: новое своё сообщение
сравнивается с последними своими из кольца памяти агента; пороги спеки — подозрение от 0,7, подтверждение от 0,8.

Неточный детектор: только журнал (решение владельца 12.11 — лечится лишь точный повтор). Сообщения короче `min_words`
слов не сравниваются: короткие ответы («ок», «готово») законно похожи. Длинное сообщение смотрится хвостом в
`[window].stream_chars` символов — цена сравнения ограничена."""
import collections

from modules.loop_guard import state
from modules.loop_guard.detectors.base import RING_OWN, FeedDetector, FeedTarget, only, positive, ratio
from modules.loop_guard.lib import guardkit
from modules.loop_guard.memory import fingerprint

KEYS = ('suspect', 'confirm', 'shingle', 'min_words')


class FuzzyDetector(FeedDetector):
    name = 'fuzzy'
    exact = False
    ring = RING_OWN

    def check(self, params):
        only(params, KEYS)
        checked = {'suspect': ratio(params, 'suspect', 0.7), 'confirm': ratio(params, 'confirm', 0.8),
                   'shingle': positive(params, 'shingle', 3), 'min_words': positive(params, 'min_words', 8)}
        if checked['confirm'] < checked['suspect']:
            raise ValueError('confirm не меньше suspect')
        return checked

    def message(self, ctx, memory, params):
        text = memory.last_own_text
        if text is None:
            return None
        words = text[-state.SETTINGS.window.stream_chars:].casefold().split()
        if len(words) < params['min_words']:
            return None
        size = params['shingle']
        shingles = frozenset(tuple(words[index:index + size]) for index in range(len(words) - size + 1))
        ring = memory.notes.get(self.name)
        if ring is None:
            ring = memory.notes[self.name] = collections.deque(maxlen=memory.feed.maxlen)
        best = max((len(shingles & earlier) / len(shingles | earlier) for earlier in ring), default=0.0)
        ring.append(shingles)
        if best < params['suspect']:
            return None
        level = guardkit.CONFIRMED if best >= params['confirm'] else guardkit.SUSPECT
        return guardkit.Verdict(self.name, level, self.scope, key=fingerprint(f'{self.name}:{sorted(shingles)[:4]}'),
                                target=FeedTarget(), source=self.name, advisory=True, note=f'сходство {best:.2f}')
