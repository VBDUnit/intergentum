# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Причины провала: стандартные фразы движка, оценка размера, усечение с явной пометкой (концепт 042 «Проброс
причины»; арх 042 §7; записка §4).

Причина — рекурсивная структура (строки, значения, списки списков). Размер оценивается по длине текста листьев
в UTF-8 (плюс пара байт на элемент списка) — без сериализации целиком: оценка нужна, чтобы остановить сборку и
усечь, а не для байт-в-байт. Усечение отрезает хвост и ставит пометку — пропажа части объяснения всегда видна.
"""

_REPR_LIMIT = 160


def short_repr(value, limit=_REPR_LIMIT):
    """Короткое представление аргумента для фраз: длинное — с многоточием и длиной."""
    try:
        text = repr(value)
    except Exception as error:                            # чужой __repr__ сломан — фраза всё равно строится
        text = f'<{type(value).__name__}: repr упал: {type(error).__name__}>'
    if len(text) > limit:
        text = f'{text[:limit]}… ({len(text)} симв.)'
    return text


def true_explanation(level, prose, argument):
    """Вложенное, чья ИСТИНА вызвала провал (концепт 042 «Проброс причины»)."""
    return level.text(
        f'Вложенное утверждение «{prose}» в отношении аргумента {short_repr(argument)} верно, следовательно, '
        f'проверяемое утверждение ложно',
        f'Nested assertion «{prose}» holds for argument {short_repr(argument)}, therefore the checked assertion '
        f'is false')


def unmet(level, argument, prose):
    """Стандартная причина листа встроенного утверждения: аргумент и невыполненная фраза."""
    return level.text(f'{short_repr(argument)}: не выполнено — {prose}',
                      f'{short_repr(argument)}: not satisfied — {prose}')


def omitted_marker(level, count):
    return level.text(f'…ещё {count} причин(ы) опущено: достигнут предел размера объяснения',
                      f'…{count} more reason(s) omitted: explanation size limit reached')


def truncation_marker(level, limit):
    return level.text(f'…[усечено: объяснение длиннее {limit} байт]',
                      f'…[truncated: explanation longer than {limit} bytes]')


def reason_size(reason, cap=None):
    """Оценка размера причины в байтах; `cap` — прекратить счёт, как только превышено (дёшево на огромных)."""
    total = 0
    stack = [reason]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            total += len(item.encode('utf-8', 'surrogatepass'))
        elif isinstance(item, (list, tuple)):
            total += 2 + 2 * len(item)
            stack.extend(item)
        elif isinstance(item, (bool, int, float)) or item is None:
            total += 8
        else:
            total += len(short_repr(item).encode('utf-8', 'surrogatepass'))
        if cap is not None and total > cap:
            return total
    return total


def _cut_text(text, budget):
    encoded = text.encode('utf-8', 'surrogatepass')
    if len(encoded) <= budget:
        return text, len(encoded)
    return encoded[:max(budget, 0)].decode('utf-8', 'ignore'), budget


def _truncate(reason, budget):
    """Вернуть `(усечённая причина, израсходовано, усечено ли)`."""
    if isinstance(reason, str):
        text, used = _cut_text(reason, budget)
        return text, used, len(text) < len(reason)
    if isinstance(reason, (list, tuple)):
        out = []
        used = 2
        for item in reason:
            if used >= budget:
                return out, used, True
            piece, piece_used, cut = _truncate(item, budget - used - 2)
            out.append(piece)
            used += piece_used + 2
            if cut:
                return out, used, True
        return out, used, False
    size = reason_size(reason)
    if size > budget:
        text, used = _cut_text(short_repr(reason), budget)
        return text, used, True
    return reason, size, False


def limit_reason(reason, limit, level):
    """Причина не больше `limit` байт: иначе хвост отрезан и в конце — пометка усечения."""
    if reason is True or reason is False or reason_size(reason, cap=limit) <= limit:
        return reason
    marker = truncation_marker(level, limit)
    truncated, _, _ = _truncate(reason, max(limit - len(marker.encode('utf-8')) - 4, 0))
    if isinstance(truncated, list):
        truncated.append(marker)
        return truncated
    return f'{truncated}{marker}'
