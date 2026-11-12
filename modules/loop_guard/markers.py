# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маркеры размышлений (`banks/markers.toml`): переключения мысли и финализации — для детектора кружения (D5) и для
закрытия размышления (`force_close_think`: обрезка до последней финализации). Загружаются в `init` синхронным актом;
все языки сразу (модель думает на своём языке), в нижнем регистре.

Поиск — целыми словами: перед маркером и после него не буква и не цифра («wait» не находится в «awaited»).
Пересекающиеся находки — одна (раньше начавшаяся; при равном начале — длинная): «but wait» — одно переключение."""
import dataclasses
import os
import tomllib

from kernel.acts import names as act_names

FILE = os.path.join('banks', 'markers.toml')
SWITCH = 'switch'
FINALIZE = 'finalize'


@dataclasses.dataclass(frozen=True, slots=True)
class Markers:
    switch: tuple = ()
    finalize: tuple = ()

    @property
    def longest(self):
        return max((len(marker) for marker in self.switch + self.finalize), default=0)

    def events(self, text, start=0, stop=None):
        """Находки маркеров, начинающихся в `text[start:stop]` (позиции — в `text`) → `[(начало, конец, вид)]` по
        порядку; маркер может кончаться и за `stop`. Граница слова проверяется по всему `text`."""
        stop = len(text) if stop is None else stop
        lowered = text.lower()
        if len(lowered) != len(text):
            lowered = ''.join(char.lower() if len(char.lower()) == 1 else char for char in text)
        found = []
        for kind, markers in ((SWITCH, self.switch), (FINALIZE, self.finalize)):
            for marker in markers:
                at = lowered.find(marker, start)
                while 0 <= at < stop:
                    end = at + len(marker)
                    if _edge(lowered, at - 1) and _edge(lowered, end):
                        found.append((at, end, kind))
                    at = lowered.find(marker, at + 1)
        found.sort(key=lambda item: (item[0], -item[1]))
        out = []
        for item in found:
            if out and item[0] < out[-1][1]:
                continue
            out.append(item)
        return out


def _edge(text, index):
    return index < 0 or index >= len(text) or not text[index].isalnum()


def load(ctx, folder):
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(os.path.join(folder, FILE)).value
    data = tomllib.loads(raw.decode('utf-8'))
    return Markers(_union(data.get(SWITCH, {})), _union(data.get(FINALIZE, {})))


def _union(languages):
    seen = []
    for words in languages.values():
        for word in words:
            word = word.lower()
            if word and word not in seen:
                seen.append(word)
    return tuple(seen)
