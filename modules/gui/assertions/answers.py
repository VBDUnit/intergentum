# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Да» или «нет» в ответе человека (утверждение `user_confirmed`; решение владельца 09.11).

Ответ приходит текстом — нажатая кнопка вопроса `ask_user` («Разрешить» / «Запретить») или свои слова в поле ввода.
Текст приводится к словам (без регистра, ё = е, без знаков и эмодзи; `+` и `-` — отдельные слова), слова сверяются с
двумя небольшими наборами. Отрицание перед словом согласия («не разрешаю», «not ok») — слово отказа. Чего больше, то
и ответ; поровну или ни одного знакомого слова — ответ не понят (`None`): вызывающий считает это отказом, а не
согласием.

Без регулярных выражений: тело утверждения и всё, что оно зовёт, проходит гейт ядра на механизмы кода."""

YES = 'yes'
NO = 'no'

YES_WORDS = frozenset((
    'да', 'ага', 'угу', 'ок', 'окей', 'ладно', 'можно', 'разрешаю', 'разрешить', 'разреши', 'разрешено', 'давай',
    'го', 'конечно', 'подтверждаю', 'согласен', 'согласна', 'норм',
    'yes', 'yep', 'yeah', 'yup', 'y', 'ok', 'okay', 'k', 'sure', 'allow', 'allowed', 'approve', 'approved',
    'confirm', 'confirmed', 'go', 'true', '1', '+',
))
NO_WORDS = frozenset((
    'нет', 'неа', 'нельзя', 'запрещаю', 'запретить', 'запрети', 'запрещено', 'отказ', 'отказываю',
    'отклонить', 'отклоняю', 'стоп', 'отмена', 'отменить',
    'no', 'nope', 'nah', 'n', 'deny', 'denied', 'reject', 'rejected', 'decline', 'cancel', 'stop', 'false',
    '0', '-',
))
#: Отрицание: следующее за ним слово согласия считается отказом.
NEGATIONS = frozenset(('не', 'not', 'dont', "don't", 'never', 'ни'))
#: Знаки, что сами по себе слово (остальные знаки — разделители).
SIGN_WORDS = frozenset('+-')


def words(text):
    """Слова ответа: без регистра, ё → е, буквы, цифры и апостроф внутри слова; `+` и `-` — отдельными словами."""
    out, current = [], []

    def flush():
        if current:
            out.append(''.join(current).strip("'"))
            current.clear()

    for char in str(text or '').casefold().replace('ё', 'е'):
        if char.isalnum() or (char == "'" and current):
            current.append(char)
        elif char in SIGN_WORDS:
            flush()
            out.append(char)
        else:
            flush()
    flush()
    return [word for word in out if word]


def classify(text):
    """`YES`, `NO` или `None` (не понят: поровну, пусто, ни одного знакомого слова)."""
    yes = no = 0
    items = words(text)
    skip = False
    for index, word in enumerate(items):
        if skip:
            skip = False
            continue
        following = items[index + 1] if index + 1 < len(items) else None
        if word in NEGATIONS and following in YES_WORDS:
            no += 1
            skip = True
        elif word in YES_WORDS:
            yes += 1
        elif word in NO_WORDS:
            no += 1
    if yes > no:
        return YES
    if no > yes:
        return NO
    return None
