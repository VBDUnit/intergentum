# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Размышления тегами в тексте ответа (ТЗ 2.2д §4): часть провайдеров шлёт рассуждение не отдельным полем, а в поле
`content` тегами `<think>…</think>`. Разбор — у модуля, не у интерфейса, и один на все семейства: стоит между событиями
акта и писателем ответа (`pipeline/answer.py`), держит состояние на весь ответ.

- Ответ начинается с открывающего тега (перед ним только пробелы) — всё до закрывающего уходит в поле `thinking`,
  остальное — в `content` (пробелы сразу за закрывающим тегом отбрасываются).
- Открывающего нет, а закрывающий пришёл (открывающий стоит в шаблоне запроса — так у qwen): уже отданный текст
  `content` становится размышлением — событие `retag` писателю; в той же порции — сразу `thinking`. Пока закрывающий
  не пришёл, текст идёт обычным ответом: в потоке иначе не узнать.
- Тег может разорваться между порциями: хвост, похожий на начало тега, придерживается до следующей порции; `flush` в
  конце ответа отдаёт придержанное.
- Провайдер прислал размышление полем, пришёл вызов тула или ответ уже разобран — дальше текст идёт как есть.

Имена тегов — `[thinking].tags`; пусто — разбора нет."""

FIELD_CONTENT = 'content'
FIELD_THINKING = 'thinking'
KIND_TEXT = 'text'
RETAG = {'kind': 'retag', 'field': FIELD_THINKING}
_START = 'start'          # начало ответа: ждём, откроется ли тег
_INSIDE = 'inside'        # внутри открытого тега
_WATCH = 'watch'          # обычный текст, но может прийти одинокий закрывающий
_DONE = 'done'            # разбор окончен — всё как есть


class ReasoningTags:
    def __init__(self, names):
        self._opens = tuple(f'<{name}>' for name in names)
        self._closes = tuple(f'</{name}>' for name in names)
        self._mode = _START if names else _DONE
        self._held = ''
        self._close = None                    # закрывающий тег открытого
        self._written = False                 # отдан ли текст `content` в режиме ожидания одинокого тега

    def feed(self, events):
        """События порции → события для писателя ответа."""
        out = []
        for event in events:
            if self._mode == _DONE:
                out.append(event)
            elif event.get('kind') == KIND_TEXT and event.get('field') == FIELD_CONTENT:
                out += self._text(self._held + event['text'])
            else:
                out += self._stop() + [event]  # поле рассуждений провайдера, вызов тула — разбор окончен
        return out

    def flush(self):
        """Конец ответа: придержанный хвост — в своё поле."""
        if not self._held:
            return []
        field = FIELD_THINKING if self._mode == _INSIDE else FIELD_CONTENT
        held, self._held = self._held, ''
        return [_event(field, held)]

    def _stop(self):
        out = self.flush()
        self._mode = _DONE
        return out

    def _text(self, text):
        self._held = ''
        if self._mode == _START:
            return self._start(text)
        if self._mode == _INSIDE:
            return self._inside(text)
        return self._watch(text)

    def _start(self, text):
        stripped = text.lstrip()
        for opening, closing in zip(self._opens, self._closes):
            if stripped.startswith(opening):
                self._mode = _INSIDE
                self._close = closing
                return self._inside(stripped[len(opening):])
        if any(opening.startswith(stripped) for opening in self._opens):
            self._held = text                  # пробелы или начало тега: решать рано
            return []
        self._mode = _WATCH
        return self._watch(text)

    def _inside(self, text):
        at = text.find(self._close)
        if at < 0:
            keep = _tail(text, (self._close,))
            self._held = text[len(text) - keep:]
            return [_event(FIELD_THINKING, text[:len(text) - keep])]
        self._mode = _DONE
        return [_event(FIELD_THINKING, text[:at]), _event(FIELD_CONTENT, text[at + len(self._close):].lstrip())]

    def _watch(self, text):
        found = [(text.find(closing), closing) for closing in self._closes if closing in text]
        if not found:
            keep = _tail(text, self._closes)
            self._held = text[len(text) - keep:]
            written = text[:len(text) - keep]
            self._written = self._written or bool(written)
            return [_event(FIELD_CONTENT, written)]
        at, closing = min(found)
        self._mode = _DONE
        head = [RETAG] if self._written else []
        return head + [_event(FIELD_THINKING, text[:at]), _event(FIELD_CONTENT, text[at + len(closing):].lstrip())]


def _event(field, text):
    return {'kind': KIND_TEXT, 'field': field, 'text': text}


def _tail(text, tags):
    """Длина хвоста `text`, который может оказаться началом одного из тегов."""
    best = 0
    for tag in tags:
        for size in range(min(len(tag) - 1, len(text)), best, -1):
            if tag.startswith(text[-size:]):
                best = size
                break
    return best
