# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Glob-матчер для слоя правил - КОПИЯ из TyphonHeavy.

⚠ ЭТО КОПИЯ, И МЕНЯТЬ ЕЁ НЕЛЬЗЯ.

Источник: дистрибутив TyphonHeavy 0.6.0, файл `facades/milieu_fs.py`, функции
`_wildcard_match`, `_class_end`, `_class_match` - взяты ровно как есть.

Зачем копия, а не свой матчер. В слое правил (`fs_rules.py`) прямо записано:
запасной матчер уже был и оказался ловушкой - правило с `log[0-9]` работало
по-разному в зависимости от окружения, и расхождение было тихим. Правило
просто не совпадало, доступ просто не давался, и причину искали в правилах.

У нас в `find` стоит свой матчер (`fnmatch`) - ровно та ситуация, от которой
они предостерегают. Поэтому для правил - только их.

⚠ `milieu_fs.py` целиком НЕ берём: это их файловый интерфейс, у оболочки свой
путь к файлам. Из него - только эти три функции. Проверку шаблона
`_check_pattern` не берём: её зовёт только их `glob()`, а не матчер.

Правки - в фасаде TyphonHeavy, не здесь.
"""


def _wildcard_match(name, pat, fold):
    if fold:
        name = name.lower()
        pat = pat.lower()
    n, p = 0, 0
    star_p, star_n = -1, -1
    ln, lp = len(name), len(pat)

    while n < ln:
        if p < lp and pat[p] == "[":
            end = _class_end(pat, p)
            if end != -1:
                if _class_match(pat, p, end, name[n]):
                    n += 1
                    p = end + 1
                    continue
                if star_p >= 0:
                    star_n += 1
                    n = star_n
                    p = star_p + 1
                    continue
                return False
        if p < lp and (pat[p] == name[n] or pat[p] == "?"):
            n += 1
            p += 1
        elif p < lp and pat[p] == "*":
            star_p = p
            star_n = n
            p += 1
        elif star_p >= 0:
            star_n += 1
            n = star_n
            p = star_p + 1
        else:
            return False

    while p < lp and pat[p] == "*":
        p += 1
    return p == lp


def _class_end(pat, i):
    j = i + 1
    if j < len(pat) and pat[j] == "!":
        j += 1
    if j < len(pat) and pat[j] == "]":
        j += 1
    while j < len(pat) and pat[j] != "]":
        j += 1
    return j if j < len(pat) else -1


def _class_match(pat, start, end, ch):
    i = start + 1
    neg = False
    if i < end and pat[i] == "!":
        neg = True
        i += 1
    hit = False
    while i < end:
        if i + 2 < end and pat[i + 1] == "-":
            if pat[i] <= ch <= pat[i + 2]:
                hit = True
            i += 3
        else:
            if pat[i] == ch:
                hit = True
            i += 1
    return hit != neg
