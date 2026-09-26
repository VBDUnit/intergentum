# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приёмы для составных утверждений — встроенных и модульных (концепт 042 «Проброс причины»; записка §2.1, §4).

Составное тело — генератор; эти приёмы включаются через `yield from` и дают всем одинаковые причины и
одинаковое обращение с глубиной и бюджетом:

- `quantify(items, inner, mode, n, ctx, what)` — «для каждого / не менее n / не более n / ни одного»: элементы
  одного значения (слова, подстроки, элементы списка, ключи, чанки) или вложенные узлы на одном аргументе
  (`bool.*`). Вычисляет КАЖДЫЙ элемент (результат не зависит от режима объяснений — записка, факт 5); причины
  собирает, пока их просят и пока хватает бюджета размера; остальное — пометкой «ещё N опущено».
- `transform(value, inner, ctx, what)` — «преобразуй и проверь вложенным»: провал — комментарий + причина.
- `fetch(sync_attempt, fetch_async, what)` — данные, которые бывают только асинхронно (тело бинарного чанка):
  синхронный прогон берёт мгновенный ответ или бросает диагностируемую ошибку, асинхронный — ждёт.
"""
from kernel.rules import reasons
from kernel.rules.evaluation import NOT_READY, Fetch
from kernel.rules.model import check_argument_limits

EACH = 'each'
AT_LEAST = 'at_least'
AT_MOST = 'at_most'
NONE = 'none'
MODES = (EACH, AT_LEAST, AT_MOST, NONE)

#: Сколько подписей элементов перечислять в комментарии составного (остальные — числом).
_LABELS_IN_COMMENT = 8

__all__ = ('EACH', 'AT_LEAST', 'AT_MOST', 'NONE', 'NOT_READY', 'quantify', 'transform', 'fetch', 'fail', 'limited')


def fail(ctx, ru, en):
    """Причина провала на языке проверки, если её просят; иначе голое `False`."""
    return ctx.text(ru, en) if ctx.wants_reason else False


def limited(values, where):
    """Производная коллекция (слова, подстроки, числа строки) — под лимитом элементов концепта 042."""
    return check_argument_limits(values, where)


def fetch(sync_attempt, fetch_async, what):
    """Просьба данных для `yield`: `value = yield kit.fetch(...)` (тип регистрируется с `awaits=True`)."""
    return Fetch(sync_attempt, fetch_async, what)


def _plural_ru(count):
    return f'{count} из'


def quantify(items, inner, mode, n, ctx, what):
    """Квантификатор. `items` — итерация `(подпись, ручка, значение)`; `inner` — ручка по умолчанию (проза);
    `what` — `(ru, en)`: что перебираем («элементов списка» / «list elements»)."""
    passed = failed = total = 0
    causes = []                       # причины провалившихся (EACH, AT_LEAST)
    truths = []                       # подписи и значения верных (NONE, AT_MOST)
    failed_labels, true_labels = [], []
    omitted = 0
    budget = ctx.budget
    collect = ctx.wants_reason
    for label, handle, value in items:
        total += 1
        result = yield handle(value)
        if result is True:
            passed += 1
            if collect and mode in (AT_MOST, NONE):
                if len(true_labels) < _LABELS_IN_COMMENT:
                    true_labels.append(label)
                if budget.take(96):
                    truths.append((label, handle, value))
                else:
                    omitted += 1
        else:
            failed += 1
            if collect and mode in (EACH, AT_LEAST):
                if len(failed_labels) < _LABELS_IN_COMMENT:
                    failed_labels.append(label)
                if budget.take(reasons.reason_size(result, cap=budget.limit)):
                    causes.append(result)
                else:
                    omitted += 1
    if mode == EACH:
        ok = failed == 0
    elif mode == AT_LEAST:
        ok = passed >= n
    elif mode == AT_MOST:
        ok = passed <= n
    else:
        ok = passed == 0
    if ok:
        return True
    if not collect:
        return False
    ru_what, en_what = what
    prose_ru = inner.prose('ru') if inner is not None else ''
    prose_en = inner.prose('en') if inner is not None else ''
    about_ru = f' «{prose_ru}»' if prose_ru else ''
    about_en = f' «{prose_en}»' if prose_en else ''
    if mode in (EACH, AT_LEAST):
        labels = ', '.join(str(label) for label in failed_labels) + ('…' if failed > len(failed_labels) else '')
        if mode == EACH:
            comment = ctx.text(f'не для всех {ru_what} верно{about_ru}: провалились {failed} из {total} ({labels})',
                               f'not all {en_what} satisfy{about_en}: {failed} of {total} failed ({labels})')
        else:
            comment = ctx.text(f'верно только для {passed} из {total} {ru_what}{about_ru}, требуется не менее {n}; '
                               f'провалились: {labels}',
                               f'only {passed} of {total} {en_what} satisfy{about_en}, at least {n} required; '
                               f'failed: {labels}')
        out = [comment, *causes]
    else:
        labels = ', '.join(str(label) for label in true_labels) + ('…' if passed > len(true_labels) else '')
        if mode == NONE:
            comment = ctx.text(f'для {passed} из {total} {ru_what} верно{about_ru}, а не должно быть ни для одного '
                               f'({labels})',
                               f'{passed} of {total} {en_what} satisfy{about_en}, none allowed ({labels})')
        else:
            comment = ctx.text(f'верно для {passed} из {total} {ru_what}{about_ru}, допустимо не более {n} ({labels})',
                               f'{passed} of {total} {en_what} satisfy{about_en}, at most {n} allowed ({labels})')
        out = [comment]
        for label, handle, value in truths:
            out.append(reasons.true_explanation(ctx, handle.prose(ctx.language), value))
    if omitted:
        out.append(reasons.omitted_marker(ctx, omitted))
    return out


def over_values(values, inner, label_ru, label_en, ctx):
    """Элементы одного значения для `quantify`: подпись «элемент №k» / «слово 'x'» на языке проверки."""
    english = ctx.language == 'en'
    for index, value in enumerate(values, 1):
        yield (f'{label_en} #{index}' if english else f'{label_ru} №{index}'), inner, value


def over_nodes(inners, argument):
    """Вложенные узлы на одном аргументе (`bool.*`): подпись — номер узла."""
    for index, handle in enumerate(inners, 1):
        yield f'#{index}', handle, argument


def transform(value, inner, ctx, what):
    """Проверить вложенным преобразованное значение; провал — `[комментарий, причина вложенного]`."""
    result = yield inner(value)
    if result is True:
        return True
    if not ctx.wants_reason:
        return False
    ru, en = what
    comment = ctx.text(f'для {ru} ({reasons.short_repr(value, 80)}) неверно «{inner.prose("ru")}»',
                       f'for {en} ({reasons.short_repr(value, 80)}) «{inner.prose("en")}» does not hold')
    return [comment, result]
