# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проза декларации — пара «генератор ↔ парсер» в одном файле (арх, формат декларации; решение владельца 02.11 —
английская). Проза статична и детерминирована: истина для машины и справка для агента; рандомизация — только у
самих напоминаний.

    I will remind {you | you and your subagents | everyone inside, including nested rooms}
    every N {messages | minutes | thousand tokens}[, N times]: «{text}».

Парсер — статичный шаблон из кода (регекс от агента здесь не исполняется): маркеры — фиксированные слова и ёлочки;
текст — от первой « после двоеточия до ПОСЛЕДНЕЙ » перед финальной точкой (жадно), поэтому ёлочки, скобки и черты
внутри текста экранировать не нужно. «messages» — ответы самого агента (решение владельца 02.11)."""
import dataclasses
import re

SCOPE_ME = 'me'
SCOPE_SUBAGENTS = 'me_and_subagents'
SCOPE_INSIDE = 'everything_inside'
SCOPES = (SCOPE_ME, SCOPE_SUBAGENTS, SCOPE_INSIDE)
EVERY_MESSAGES = 'messages'
EVERY_MINUTES = 'minutes'
EVERY_KTOKENS = 'ktokens'
EVERY_KINDS = (EVERY_MESSAGES, EVERY_MINUTES, EVERY_KTOKENS)

_SCOPE_WORDS = {SCOPE_ME: 'you', SCOPE_SUBAGENTS: 'you and your subagents',
                SCOPE_INSIDE: 'everyone inside, including nested rooms'}
_EVERY_WORDS = {EVERY_MESSAGES: 'messages', EVERY_MINUTES: 'minutes', EVERY_KTOKENS: 'thousand tokens'}
_SCOPE_BY_WORDS = {words: scope for scope, words in _SCOPE_WORDS.items()}
_EVERY_BY_WORDS = {words: kind for kind, words in _EVERY_WORDS.items()}
_PATTERN = re.compile(r'I will remind (you and your subagents|everyone inside, including nested rooms|you) '
                      r'every (\d+) (messages|minutes|thousand tokens)(?:, (\d+) times)?: «(.*)»\.', re.DOTALL)


@dataclasses.dataclass(frozen=True)
class Declaration:
    scope: str
    every_kind: str
    every: int
    times: int | None
    text: str


def render(declaration):
    """Структура → проза."""
    times = f', {declaration.times} times' if declaration.times else ''
    return (f'I will remind {_SCOPE_WORDS[declaration.scope]} every {declaration.every} '
            f'{_EVERY_WORDS[declaration.every_kind]}{times}: «{declaration.text}».')


def parse(prose):
    """Проза → структура; не разобралась (маркеры повреждены ручной правкой) — `None`."""
    found = _PATTERN.fullmatch(prose.strip()) if isinstance(prose, str) else None
    if found is None:
        return None
    every = int(found.group(2))
    times = int(found.group(4)) if found.group(4) else None
    if every < 1 or (times is not None and times < 1):
        return None
    return Declaration(_SCOPE_BY_WORDS[found.group(1)], _EVERY_BY_WORDS[found.group(3)], every, times,
                       found.group(5))


def parse_every(value):
    """Текст «N messages | N minutes | N ktokens» → `(вид, N)` либо `None`."""
    parts = value.split() if isinstance(value, str) else ()
    if len(parts) != 2 or not parts[0].isascii() or not parts[0].isdigit():
        return None
    kind = parts[1].casefold()
    aliases = {'message': EVERY_MESSAGES, 'messages': EVERY_MESSAGES, 'answers': EVERY_MESSAGES,
               'answer': EVERY_MESSAGES, 'minute': EVERY_MINUTES, 'minutes': EVERY_MINUTES, 'min': EVERY_MINUTES,
               'ktoken': EVERY_KTOKENS, 'ktokens': EVERY_KTOKENS}
    if kind not in aliases or int(parts[0]) < 1:
        return None
    return aliases[kind], int(parts[0])
