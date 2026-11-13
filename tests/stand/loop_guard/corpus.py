# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Корпус «должен молчать» (ТЗ `TZ_loop_guard_12_11` §0, §13): законные тексты агентной работы, в которых буквальные
повторы бывают, а петли нет. Любое лечение или вердикт «подтверждено» на нём — падение. Корпус растёт с каждым
найденным ложным срабатыванием: сюда — текст, на котором сработало, и почему это не петля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""


def _code():
    parts = ['```python']
    for name in ('alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta'):
        parts.append(f'def load_{name}(path):\n    with open(path) as stream:\n        return stream.read()\n')
    parts.append('```')
    return 'Here are the loaders:\n' + '\n'.join(parts) + '\nEach one reads its own file.'


def _table():
    rows = ['| # | name | status |', '|---|------|--------|']
    rows += [f'| {index} | item_{index} | ok |' for index in range(1, 31)]
    return 'Results:\n' + '\n'.join(rows)


def _numbered():
    return 'Checklist:\n' + '\n'.join(f'{index}. Check item number {index} and mark it done.' for index in range(1, 51))


def _separators():
    line = '-' * 120
    return f'Report\n{line}\nSection one is fine.\n{line}\nSection two is fine.\n{line}\nEnd.'


def _log():
    return 'Log tail:\n' + '\n'.join(f'2026-11-12 10:00:{second:02d} INFO request handled in 12 ms'
                                     for second in range(40))


def _poem():
    refrain = 'And the river keeps on running to the sea.'
    stanzas = ['The morning light falls soft upon the hill,', 'The evening wind is restless, never still,',
               'The winter frost lies heavy on the field,', 'The summer rain makes every seed to yield,']
    return '\n\n'.join(f'{stanza}\n{refrain}' for stanza in stanzas)


def _json():
    items = ',\n'.join(f'  {{"id": {index}, "name": "user_{index}", "active": true}}' for index in range(20))
    return f'```json\n[\n{items}\n]\n```'


def _reasoning():
    fragment = '```python\nresult = compute(value)\nif result is None:\n    raise ValueError(value)\n```'
    return ('Let me look at the function again.\n' + fragment + '\nThe error comes from compute returning None for '
            'negative values. Now compare with the caller:\n' + fragment + '\nThe caller passes the raw input, so '
            'the check must move before the call. Let me verify once more:\n' + fragment + '\nYes, moving the check '
            'fixes it.')


def _hexdump():
    return 'Dump:\n' + '\n'.join(f'{offset:08x}  00 00 00 00 00 00 00 00  00 00 00 00 00 00 00 00'
                                 for offset in range(0, 512, 16))


def _box():
    return 'Layout:\n+' + '-' * 40 + '+\n' + ''.join('|' + ' ' * 40 + '|\n' for _ in range(12)) + '+' + '-' * 40 + '+'


def _html():
    rows = '\n'.join(f'<tr><td>{index}</td><td>{index * index}</td></tr>' for index in range(25))
    return f'<table>\n{rows}\n</table>'


def _asserts():
    return '```python\n' + 'self.assertTrue(ok)\n' * 4 + 'self.assertEqual(count, 4)\n```'


def _unicode_box():
    """Таблица псевдографикой (вывод тулов и ответы моделей): длинные ряды `─`, `═`, `│` — оформление, не петля."""
    top, middle, bottom = '┌' + '─' * 60 + '┐', '├' + '─' * 60 + '┤', '└' + '─' * 60 + '┘'
    rows = [f'│ {f"task {index}: done in {index * 3} s":<58} │' for index in range(1, 16)]
    return 'Status:\n' + '\n'.join([top] + rows[:1] + [middle] + rows[1:] + [bottom]) + '\n' + '═' * 80 + '\nAll done.'


def _dots_grid():
    """Поле игры или карта: точки и решётки рядами."""
    return 'Board:\n' + '\n'.join('.' * 30 + '#' + '.' * 30 for _ in range(20)) + '\nYour move.'


def _csv_zeros():
    return 'matrix.csv:\n' + '\n'.join(','.join(['0'] * 16) for _ in range(40)) + '\nSaved.'


def _ellipsis():
    return 'Loading' + '…' * 40 + ' done. Waiting' + '.' * 60 + ' ready.'


def _dashes():
    return 'Chapter one\n' + '—' * 50 + '\nIt began on a quiet morning.\n' + '–' * 50 + '\nThe end.'


CORPUS = (_code(), _table(), _numbered(), _separators(), _log(), _poem(), _json(), _reasoning(), _hexdump(), _box(),
          _html(), _asserts(), _unicode_box(), _dots_grid(), _csv_zeros(), _ellipsis(), _dashes())
