# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ступени лестницы нечёткого попадания правки по тексту (арх §7), которых нет в движке `patchlib`, — поверх его
разобранной правки (`Patch`: файлы → ханки с `ops`).

Движок проходит ступени 1–4 сам (дословно; переводы строк и BOM; пробелы и отступы; типографика). Здесь:
- **ступень 0** — подписи номеров строк из вывода чтения (`   12→`) у КАЖДОЙ строки старого текста снимаются молча
  (у нового — тоже, если стоят у каждой строки: агент скопировал оба куска из чтения);
- **ступень 5** — лишнее экранирование (`\\n`, `\\t`, `\\"`, `\\\\` буквально в тексте агента, когда в файле таких
  последовательностей нет) снимается;
- **ступень 6** — нечётко по Левенштейну (`fuzzy`): окно строк файла той же длины, что старый текст, и на строку
  короче и длиннее (у ханков с контекстом — только той же длины: строки контекста сопоставляются по местам); лучший
  кандидат не ниже порога и с запасом над вторым, при подсказке строки равные решает близость. Старая сторона
  ханка заменяется строками файла — движок затем кладёт правку дословно.

Чистые функции над строками и объектами `patchlib`; файлов не трогают."""
import collections
import dataclasses
import difflib
import re

from modules.files import fuzzy

#: Подпись номера строки из вывода чтения (`textfile.numbered`): пробелы, номер, стрелка. Шаблон — статичный.
NUMBER_PREFIX = re.compile(r'^ *\d+→')
#: Лишнее экранирование: последовательность → что имел в виду агент.
ESCAPES = (('\\n', '\n'), ('\\t', '\t'), ('\\"', '"'), ("\\'", "'"), ('\\\\', '\\'))
#: Потолок окон, которые ступень 6 просматривает на один ханк, и дорогих сравнений среди них (прошедших дешёвый фильтр
#: по составу знаков): дальше — «не найдено» (бюджет, как у движка). Худший случай — файл из почти одинаковых строк:
#: фильтр пропускает всё, и бюджет держит время в секундах.
MAX_WINDOWS = 200000
MAX_COMPARISONS = 1500
#: Длина q-граммы дешёвой оценки.
GRAM = 3


@dataclasses.dataclass(frozen=True)
class Landing:
    """Как лёг ханк на ступенях модуля: ступень (`numbers` / `unescape` / `levenshtein`), сходство, строки файла."""
    hunk: int
    step: str
    similarity: float = 1.0
    first: int | None = None        # с единицы
    last: int | None = None


def _rebuilt(hunk, ops):
    """Ханк с новыми `ops` (у пары — и с текстами сторон)."""
    changes = {'ops': ops}
    if hunk.kind == 'pair':
        changes['old_text'] = '\n'.join(text for tag, text in ops if tag == '-')
        changes['new_text'] = '\n'.join(text for tag, text in ops if tag == '+')
    return dataclasses.replace(hunk, **changes)


# --- ступень 0 ---

def _numbered(lines):
    return bool(lines) and all(NUMBER_PREFIX.match(line) for line in lines if line != '') and \
        any(NUMBER_PREFIX.match(line) for line in lines)


def strip_numbers(hunk):
    """Подписи номеров у каждой строки старой стороны → ханк без них, либо `None` (снимать нечего)."""
    if hunk.kind not in ('pair', 'block') or not _numbered(hunk.old_lines):
        return None
    strip_new = _numbered(hunk.new_lines)
    ops = [(tag, NUMBER_PREFIX.sub('', text, count=1) if tag == '-' or strip_new else text)
           for tag, text in hunk.ops]
    return _rebuilt(hunk, ops)


# --- ступень 5 ---

def _unescape(text):
    out = []
    index = 0
    while index < len(text):
        for escaped, meant in ESCAPES:
            if text.startswith(escaped, index):
                out.append(meant)
                index += len(escaped)
                break
        else:
            out.append(text[index])
            index += 1
    return ''.join(out)


def unescape(hunk, file_text):
    """Лишнее экранирование старой стороны (в файле таких последовательностей нет) → ханк без него либо `None`."""
    old = '\n'.join(hunk.old_lines)
    if not any(escaped in old and escaped not in file_text for escaped, _meant in ESCAPES):
        return None
    ops = []
    for tag, text in hunk.ops:
        ops.extend((tag, piece) for piece in _unescape(text).split('\n'))
    return _rebuilt(hunk, ops)


# --- ступень 6 ---

def _windows(total, size, hint):
    """Начала окон, ближние к подсказке строки — раньше (при равном сходстве побеждает ближний)."""
    starts = range(0, max(0, total - size) + 1)
    if hint is None:
        return list(starts)
    return sorted(starts, key=lambda start: abs(start - (hint - 1)))


def _grams(text):
    return collections.Counter(text[index:index + GRAM] for index in range(max(0, len(text) - GRAM + 1)))


def _bound(wanted_grams, wanted_length, window, part):
    """Верхняя оценка сходства (линейно) по лемме о q-граммах: одна правка меняет не больше `GRAM` триграмм, значит
    расстояние не меньше (триграмм куска, которых нет в окне) / `GRAM`, а у сравнения целиком — и не меньше разницы
    длин. `part` — сравнивается подотрезок окна (общих триграмм у подотрезка не больше, чем у окна; делитель — длина
    куска). Отсекает почти все окна до квадратичного расстояния."""
    if wanted_length < GRAM:
        return 1.0
    missing = sum(wanted_grams.values()) - sum((wanted_grams & _grams(window)).values())
    lower = missing / GRAM
    if part:
        return max(0.0, 1.0 - lower / wanted_length)
    lower = max(lower, abs(wanted_length - len(window)))
    return max(0.0, 1.0 - lower / max(wanted_length, len(window)))


def _word(char):
    return char.isalnum() or char == '_'


def _aligned(wanted, window):
    """Подотрезок окна, который соответствует куску агента (кусок бывает частью строки — у пары и блока движок ищет
    и внутри строки): по совпавшим участкам выравнивания, края — с поправкой на несовпавшие хвосты куска и
    расширением до границы слова (слово пополам не режется). Иначе правка заменила бы строку целиком и съела бы то,
    чего в куске не было."""
    blocks = [block for block in difflib.SequenceMatcher(None, wanted, window, autojunk=False).get_matching_blocks()
              if block.size]
    if not blocks:
        return window
    first, last = blocks[0], blocks[-1]
    start = max(0, first.b - first.a)
    end = min(len(window), last.b + last.size + (len(wanted) - (last.a + last.size)))
    if start >= end:
        return window
    while start > 0 and _word(window[start - 1]) and _word(window[start]):
        start -= 1
    while end < len(window) and _word(window[end - 1]) and _word(window[end]):
        end += 1
    return window[start:end]


def _scan(wanted, wanted_bag, file_lines, size, part, hint, floor, order):
    """Окна одного размера → оценки (сходство, порядок, начало, размер) не ниже предварительного порога либо
    `None` — бюджет исчерпан. `floor` — порог минус запас: ниже не бывает ни лучшего, ни соперника, который
    сделал бы лучшего двусмысленным."""
    scored = []
    compared = 0
    for index, start in enumerate(_windows(len(file_lines), size, hint)):
        if index > MAX_WINDOWS:
            return None
        window = '\n'.join(file_lines[start:start + size])
        if _bound(wanted_bag, len(wanted), window, part) < floor:
            continue
        compared += 1
        if compared > MAX_COMPARISONS:
            return None
        score = fuzzy.similarity(wanted, _aligned(wanted, window) if part else window, floor)
        if score >= floor:
            scored.append((score, order + index, start, size))
    return scored


def _verdict(scored, threshold, margin):
    """Лучшая оценка с запасом над лучшей непересекающейся соперницей → она, `'ambiguous'` или `'none'`."""
    if not scored:
        return 'none'
    scored = sorted(scored, key=lambda item: (-item[0], item[1]))
    best = scored[0]
    if best[0] < threshold:
        return 'none'
    rivals = [item for item in scored[1:] if not (item[2] < best[2] + best[3] and best[2] < item[2] + item[3])]
    if rivals and best[0] - rivals[0][0] < margin:
        return 'ambiguous'
    return best


def levenshtein(hunk, file_lines, threshold, margin):
    """Лучшее окно строк файла для старой стороны → (ханк со строками файла, `Landing`) либо (`None`, причина):
    `none` — ниже порога, `ambiguous` — нет запаса, `budget` — сравнений слишком много.

    Два прохода: сначала окна ровно по числу строк куска, целиком (оценка по составу знаков точная, почти все окна
    отсекаются дёшево); не легло — у пары и блока кусок мог быть частью строки и на строку короче или длиннее:
    окна трёх размеров с выравниванием подотрезка."""
    old = hunk.old_lines
    if not old or not any(line.strip() for line in old):
        return None, 'none'
    wanted = '\n'.join(old)
    wanted_bag = _grams(wanted)
    passes = [((len(old),), False)]
    if hunk.kind != 'hunk':
        passes.append((tuple(size for size in (len(old), len(old) - 1, len(old) + 1) if size >= 1), True))
    scored = []
    verdict = 'none'
    for sizes, part in passes:
        for size in sizes:
            found = _scan(wanted, wanted_bag, file_lines, size, part, hunk.hint_line, threshold - margin,
                          len(scored))
            if found is None:
                return None, 'budget'
            scored.extend((score, order, start, size_, part) for score, order, start, size_ in found)
        verdict = _verdict([item[:4] for item in scored], threshold, margin)
        if not isinstance(verdict, str):
            break
    if isinstance(verdict, str):
        return None, verdict
    best, _order, start, size = verdict
    part = next(item[4] for item in scored if item[:4] == verdict)
    taken = file_lines[start:start + size]
    if hunk.kind == 'hunk':
        lines = iter(taken)
        ops = [(tag, next(lines) if tag != '+' else text) for tag, text in hunk.ops]
    else:
        window = '\n'.join(taken)
        piece = _aligned(wanted, window) if part else window
        ops = [('-', line) for line in piece.split('\n')] + [('+', text) for text in hunk.new_lines]
    return _rebuilt(hunk, ops), Landing(hunk.index, 'levenshtein', best, start + 1, start + size)


def replace_hunk(patch, file_index, hunk_index, new_hunk):
    """Правка с заменённым ханком (объекты `patchlib` не правятся на месте: правка агента остаётся как была)."""
    files = list(patch.files)
    op = files[file_index]
    hunks = [new_hunk if position == hunk_index else hunk for position, hunk in enumerate(op.hunks)]
    files[file_index] = dataclasses.replace(op, hunks=hunks)
    return dataclasses.replace(patch, files=files)


