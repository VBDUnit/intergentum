#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
make_short_lines.py — «умный» перенос длинных строк в markdown-файле.

Проблема: агент редактирует файл тулом, который ограничивает длину строки
(например 2000 символов). Длинные строки неудобно/невозможно править.
Скрипт берёт md-файл и разбивает все строки длиннее N (по умолчанию 200)
на несколько коротких, переносы делая в «разумных» местах:

  * по пробелам между словами (между словом и следующим словом — там, где
    стоит пробел; после знаков препинания перенос получается сам собой,
    т.к. за ними обычно идёт пробел);
  * НЕ разбивает содержимое inline-code в обратных кавычках `...` / ``...``
    (если только оно не содержит внутренних пробелов — тогда можно);
  * НЕ трогает вообще fenced-блоки ``` ... ``` и ~~~ ... ~~~ — их строки
    остаются как есть.

Важное свойство: текст НИКОГДА не меняется побайтово, кроме вставленных
переносов строк. Все пробелы (включая двойные после точек, пробелы внутри
кавычек и т.п.) сохраняются ровно как были. Поэтому поиск по дословным
фрагментам («Сейчас: ...») продолжает работать — просто фрагмент может
оказаться разрезан переносом строки.

Использование:
  python make_short_lines.py <input.md> [output.md] [maxlen]

  * input.md   — исходный файл (обязательно).
  * output.md  — выходной файл (опционально; по умолчанию = input, т.е.
                 перезапись на месте — это легитимно и безопасно: весь файл
                 сначала читается в память, потом записывается).
  * maxlen     — максимальная длина строки (опционально, целое, по умолчанию 200).

Если второй аргумент целиком состоит из цифр — он трактуется как maxlen,
а output остаётся равным input.

Скрипт проверяет флаг «только чтение» выходного файла и отказывается его
затирать (чтобы случайно не уничтожить защищённый файл).
"""

import os
import re
import sys


# --------------------------------------------------------------------------- #
# Токенизация строки: выделяем inline-code в обратных кавычках как атомарные  #
# сегменты, которые нельзя разбивать (кроме внутренних пробелов).            #
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Выделение inline-code span'ов `...` / ``...`` как АТОМАРНЫХ единиц.       #
# Каждый полный span (открывающие кавычки + содержимое + закрывающие) —     #
# неделимая единица, которую мы НИКОГДА не разрываем переносом строки.      #
# --------------------------------------------------------------------------- #
def _code_spans(line):
    """Разбить строку на (is_code, text) БЕЗ потерь: "".join(text)==line.

    * Полный span `...` / ``...`` — одна атомарная единица (is_code=True).
      Даже если длиннее лимита — остаётся целиком на своей строке.
    * Обычный текст между span'ами — is_code=False, дальше режем по словам.
    * Нечётное число кавычек (незакрытый span) — хвостовая открывающая
      группа идёт как обычный текст (is_code=False), чтобы не «съесть» её.
    """
    segments = []
    i, n = 0, len(line)
    while i < n:
        if line[i] == "`":
            j = i + 1
            while j < n and line[j] == "`":
                j += 1
            run_len = j - i
            # ищем закрывающую группу той же длины
            k, closed = j, False
            while k < n:
                if line[k] == "`":
                    m = k + 1
                    while m < n and line[m] == "`":
                        m += 1
                    if m - k == run_len:
                        segments.append((True, line[i:m]))
                        i = m
                        closed = True
                        break
                k += 1
            if not closed:
                # незакрытый span — открывающая группа как обычный текст
                segments.append((False, line[i:j]))
                i = j
        else:
            j = i + 1
            while j < n and line[j] != "`":
                j += 1
            segments.append((False, line[i:j]))
            i = j
    return segments


# --------------------------------------------------------------------------- #
# Токен обычного текста = слово + все идущие за ним пробелы, либо            #
# самостоятельный блок пробелов (напр. ведущие). Пробелы ПЕРЕД словом        #
# остаются при предыдущем токене, поэтому перенос происходит только           #
# МЕЖДУ словами (после знака препинания — сам собой: за ним стоит пробел).    #
# "".join(re.findall(...)) == исходный текст побайтово — ничего не теряется.  #
# --------------------------------------------------------------------------- #
_WORD_RE = re.compile(r"\S+\s*|\s+")


def _units(line):
    """Разбить строку на неделимые единицы (все байты сохраняются).

    * inline-code в обратных кавычках `...` / ``...`` — АТОМАРНО целиком
      (не разбиваем вообще, как просил пользователь). Если сам длиннее
      лимита — остаётся на отдельной строке (это допустимо: тул агента
      держит до 2000 символов).
    * обычный текст — по словам: слово + хвостовые пробелы; самостоятельные
      блоки пробелов (напр. ведущие) — отдельным токеном, чтобы не терять.

    "".join(результата) == line побайтово.
    """
    units = []
    for is_code, text in _code_spans(line):
        if not text:
            continue
        if is_code:
            # атомарный inline-code — не трогаем вообще
            units.append(text)
        else:
            # обычный текст: слово + хвостовые пробелы / блок пробелов
            for tok in _WORD_RE.findall(text):
                units.append(tok)
    return units


# Префикс строки, который каждый ряд переноса должен нести: ведущие пробелы
# плюс (для цитат) ОДИН ведущий знак `>` с пробелами — иначе многострочная
# цитата разваливается. Для обычных строк это просто ведущие пробелы.
_QUOTE_PREFIX_RE = re.compile(r"(\s*>\s?)")


def _line_prefix(line):
    m = _QUOTE_PREFIX_RE.match(line)
    if m and len(line) > len(m.group(1)):
        return m.group(1)
    stripped = line.lstrip(" ")
    return line[: len(line) - len(stripped)]


def is_table_row(line):
    """Строка markdown-таблицы (ведущий `|`) — переносом НЕ разбиваем:
    это сломает таблицу. Остаётся как есть."""
    return line.lstrip().startswith("|")


def wrap_line(line, limit):
    """Перенести одну markdown-строку (fenced-блоки и таблицы выше).

    Возвращает список физических строк. Все не-пробельные символы исходной
    строки сохраняются побайтово; переносы добавляются только по пробелам
    между словами и после знаков препинания (там, где за ними стоит пробел).
    Если исходная строка <= limit — возвращаем её без изменений.
    """
    if len(line) <= limit:
        return [line]

    # Префикс (пробелы / `>`) сохраняем на каждом ряду переноса, чтобы
    # продолжение выравнивалось под контент и цитата не разваливалась.
    lead_ws = _line_prefix(line)
    eff_limit = limit - len(lead_ws)  # эффективный лимит на «тело» ряда

    # Токенизируем ТОЛЬКО тело (без префикса), чтобы не дублировать его.
    body = line[len(lead_ws):] if lead_ws else line
    units = _units(body)
    out_lines = []
    cur = ""

    for tok in units:
        if not cur:
            cur = tok
        elif len(cur) + len(tok) <= eff_limit:
            cur += tok
        else:
            # фиксируем текущий ряд; токены добавляем как есть (без strip —
            # это сохранило бы inline-code и все не-пробельные символы)
            out_lines.append(lead_ws + cur)
            if len(tok) > eff_limit:
                # неделимая единица длиннее лимита (напр. inline-code без
                # пробелов) — кладём на отдельную строку целиком
                out_lines.append(lead_ws + tok)
                cur = ""
            else:
                cur = tok

    if cur:
        out_lines.append(lead_ws + cur)

    return out_lines


# --------------------------------------------------------------------------- #
# Обработка всего файла с учётом fenced-блоков ``` ... ``` / ~~~ ... ~~~.     #
# --------------------------------------------------------------------------- #
def is_fence(line):
    s = line.lstrip()
    return (len(s) >= 3 and s[:3] == "```") or (len(s) >= 3 and s[:3] == "~~~")


def process_content(content, limit):
    """Перенести содержимое файла. Возвращает новое содержимое."""
    eol = "\r\n" if "\r\n" in content else "\n"
    ends_with_nl = content.endswith(eol) or content.endswith("\n")

    lines = content.splitlines()  # без окончаний строк

    out = []
    in_fence = False
    for line in lines:
        if is_fence(line):
            # Граница fenced-блока — не трогаем, переключаем состояние.
            out.append(line)
            in_fence = not in_fence
            continue
        if in_fence:
            # Внутри кодового блока — не трогаем вообще.
            out.append(line)
            continue
        if is_table_row(line):
            # Строка таблицы — не разбиваем (сломает таблицу).
            out.append(line)
            continue
        out.extend(wrap_line(line, limit))

    result = eol.join(out)
    if ends_with_nl and result:
        result += eol
    return result


# --------------------------------------------------------------------------- #
# Проверка флага «только чтение».                                             #
# --------------------------------------------------------------------------- #
def is_read_only(path):
    """True, если файл существует и не записываем (read-only)."""
    if not os.path.exists(path):
        return False
    try:
        if not os.access(path, os.W_OK):
            return True
    except Exception:
        pass
    # Дополнительная проверка через stat.
    try:
        import stat as _stat
        mode = os.stat(path).st_mode
        if not (mode & (_stat.S_IWUSR | _stat.S_IWGRP | _stat.S_IWOTH)):
            return True
    except Exception:
        pass
    # Финальная проверка: пробуем открыть на дозапись.
    try:
        with open(path, "a"):
            pass
        return False
    except (PermissionError, OSError):
        return True


# --------------------------------------------------------------------------- #
# Разбор аргументов командной строки.                                         #
# --------------------------------------------------------------------------- #
def parse_args(argv):
    if len(argv) < 1:
        print(
            "Использование:\n"
            "  python make_short_lines.py <input.md> [output.md] [maxlen]\n"
            "  maxlen — максимальная длина строки (по умолчанию 200).\n"
            "  output.md по умолчанию = input.md (перезапись на месте)."
        )
        sys.exit(1)

    inp = argv[0]
    outp = None
    limit = 200

    rest = argv[1:]
    if len(rest) >= 2:
        # input, output, maxlen
        outp = rest[0]
        try:
            limit = int(rest[1])
        except ValueError:
            print("Ошибка: maxlen должен быть целым числом (получено: %r)" % rest[1])
            sys.exit(2)
    elif len(rest) == 1:
        arg = rest[0]
        if arg.strip().lstrip("-").isdigit():
            # это maxlen, output остаётся = input
            try:
                limit = int(arg)
            except ValueError:
                pass
        else:
            outp = arg

    if limit <= 0:
        print("Ошибка: maxlen должен быть положительным (получено: %d)" % limit)
        sys.exit(2)

    return inp, outp or inp, limit


def main(argv):
    inp, outp, limit = parse_args(argv)

    if not os.path.exists(inp):
        print("Ошибка: входной файл не найден: %s" % inp)
        sys.exit(3)

    # Выходной файл с флагом «только чтение» — не трогаем.
    if is_read_only(outp):
        print(
            "Ошибка: выходной файл имеет флаг «только чтение», отказываюсь его затирать:\n"
            "  %s\n"
            "Снимите атрибут read-only и повторите." % outp
        )
        sys.exit(4)

    # Читаем весь файл в память (безопасно даже для перезаписи на месте).
    with open(inp, "r", encoding="utf-8") as f:
        content = f.read()

    new_content = process_content(content, limit)

    if new_content == content:
        print("Строк длиннее %d не найдено — файл не изменён." % limit)
        return 0

    # Записываем результат.
    with open(outp, "w", encoding="utf-8", newline="") as f:
        f.write(new_content)

    # Статистика для отчёта.
    before = [l for l in content.splitlines() if len(l) > limit]
    after_lines = new_content.splitlines()
    still_long = [l for l in after_lines if len(l) > limit]
    print(
        "Готово: %s -> %s (maxlen=%d)\n"
        "  строк длиннее %d до:   %d\n"
        "  строк всего после:     %d\n"
        "  всё ещё длиннее %d:    %d (неделимые, напр. inline-code без пробелов)"
        % (inp, outp, limit, limit, len(before), len(after_lines), limit, len(still_long))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
