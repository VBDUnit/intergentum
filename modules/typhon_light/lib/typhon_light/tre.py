# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Хост-поверхность `tre` — защищённый регекс через песочницу (по умолчанию в отдельном процессе).

Снаружи (в обычном Python) `re` — штатный движок, `tre` — наш: каждый вызов гоняет регекс в песочнице
Typhon под серотонином, по умолчанию в отдельном процессе-исполнителе (рубеж изоляции). Имена повторяют
питоновский `re`, чтобы код визуально совпадал.

СХЕМА ИМЁН (на примере search; так для каждой функции):
  • tre.search                 — синхронно, ВОЗВРАЩАЕТ САМО ЗНАЧЕНИЕ; при ошибке/выгорании/крахе бросает
                                 TyphonError.
  • tre.search_extended        — синхронно, возвращает RunResult (ok / value / error / остаток серотонина),
                                 ничего не бросает.
  • tre.search_async           — то же, что search, но асинхронно (await).
  • tre.search_extended_async  ┐ оба асинхронные, оба возвращают RunResult. Два порядка слов — синонимы,
  • tre.search_async_extended  ┘ пишите как удобно.
То есть: привычное имя — привычный результат; `_extended` — RunResult с допинфой; `_async` — асинхронно.

Функции: search, match, fullmatch, findall, finditer, finditer_spans, sub, subn, split, escape.
`finditer_spans` — только позиции: список пар `(начало, конец)` группы 0, как `m.span()` у каждого
совпадения `finditer`. Для поиска по большому тексту, когда нужны лишь места совпадений.

ОСОБЕННОСТИ:
  • finditer материализуется в СПИСОК снимков совпадений: ленивый поток через границу процесса не живёт.
    Материализация идёт внутри песочницы штатным движком, поэтому серотонин за построение списка и обход
    тратится сам собой.
  • compile наружу НЕ выносится: через границу процесса переиспользование скомпилированного шаблона даёт
    чистый минус (перевозка программы дороже перекомпиляции маленькой строки-шаблона). Внутри языка
    `tre.compile` есть и полезен.

Аргументы (позиционно, как в re): search/match/fullmatch/findall/finditer(pattern, text, flags=0);
sub/subn(pattern, repl, text, count=0, flags=0); split(pattern, text, maxsplit=0, flags=0); escape(text).
Необязательные хвостовые (flags/count/maxsplit) можно опускать. Дополнительно у синхронных вариантов:
serotonin (запас, по умолчанию DEFAULT_SEROTONIN), DANGER_run_in_current_process (гнать без изоляции в
текущем процессе). У асинхронных — serotonin (DANGER-флаг неприменим: асинхронный путь всегда через пул).
"""

from .api import run, run_async
from .config import DEFAULT_SEROTONIN

_REQUIRED = object()   # метка обязательного аргумента (нет значения по умолчанию)

# имя -> (исходник на языке Typhon, [(имя_аргумента, значение_по_умолчанию|_REQUIRED), ...])
_SPEC = {
    "search":    ("tre.search(pattern, text, flags)",
                  [("pattern", _REQUIRED), ("text", _REQUIRED), ("flags", 0)]),
    "match":     ("tre.match(pattern, text, flags)",
                  [("pattern", _REQUIRED), ("text", _REQUIRED), ("flags", 0)]),
    "fullmatch": ("tre.fullmatch(pattern, text, flags)",
                  [("pattern", _REQUIRED), ("text", _REQUIRED), ("flags", 0)]),
    "findall":   ("tre.findall(pattern, text, flags)",
                  [("pattern", _REQUIRED), ("text", _REQUIRED), ("flags", 0)]),
    # ленивый поток наружу не проходит — материализуем в список снимков (серотонин тратится внутри)
    "finditer":  ("list(tre.finditer(pattern, text, flags))",
                  [("pattern", _REQUIRED), ("text", _REQUIRED), ("flags", 0)]),
    # только позиции группы 0: без текстов совпадений и без строки-источника в ответе
    "finditer_spans": ("[m.span() for m in tre.finditer(pattern, text, flags)]",
                       [("pattern", _REQUIRED), ("text", _REQUIRED), ("flags", 0)]),
    "sub":       ("tre.sub(pattern, repl, text, count, flags)",
                  [("pattern", _REQUIRED), ("repl", _REQUIRED), ("text", _REQUIRED),
                   ("count", 0), ("flags", 0)]),
    "subn":      ("tre.subn(pattern, repl, text, count, flags)",
                  [("pattern", _REQUIRED), ("repl", _REQUIRED), ("text", _REQUIRED),
                   ("count", 0), ("flags", 0)]),
    "split":     ("tre.split(pattern, text, maxsplit, flags)",
                  [("pattern", _REQUIRED), ("text", _REQUIRED), ("maxsplit", 0), ("flags", 0)]),
    "escape":    ("tre.escape(text)",
                  [("text", _REQUIRED)]),
}


def _bind_inputs(fname, params, args):
    """Сопоставить позиционные аргументы именам параметров, подставить умолчания, проверить обязательные."""
    if len(args) > len(params):
        raise TypeError("%s() takes at most %d arguments (%d given)"
                        % (fname, len(params), len(args)))
    inputs = {}
    for i, (name, default) in enumerate(params):
        if i < len(args):
            inputs[name] = args[i]
        elif default is _REQUIRED:
            raise TypeError("%s() missing required argument %r" % (fname, name))
        else:
            inputs[name] = default
    return inputs


def _make(fname, src, params):
    """Создать пять функций (base / _extended / _async / _extended_async / _async_extended) для fname."""

    def extended(*args, serotonin=DEFAULT_SEROTONIN, DANGER_run_in_current_process=False):
        inputs = _bind_inputs(fname, params, args)
        return run(src, serotonin, inputs, DANGER_run_in_current_process=DANGER_run_in_current_process)

    def base(*args, serotonin=DEFAULT_SEROTONIN, DANGER_run_in_current_process=False):
        r = extended(*args, serotonin=serotonin,
                     DANGER_run_in_current_process=DANGER_run_in_current_process)
        if not r.ok:
            raise r.error
        return r.value

    async def extended_async(*args, serotonin=DEFAULT_SEROTONIN):
        inputs = _bind_inputs(fname, params, args)
        return await run_async(src, serotonin, inputs)

    async def base_async(*args, serotonin=DEFAULT_SEROTONIN):
        r = await extended_async(*args, serotonin=serotonin)
        if not r.ok:
            raise r.error
        return r.value

    sig = ", ".join(n if d is _REQUIRED else "%s=%r" % (n, d) for n, d in params)
    base.__name__ = fname
    base.__doc__ = "tre.%s(%s) — значение; бросает TyphonError при ошибке/выгорании/крахе." % (fname, sig)
    extended.__name__ = fname + "_extended"
    extended.__doc__ = "tre.%s(%s) — RunResult (не бросает)." % (fname, sig)
    base_async.__name__ = fname + "_async"
    base_async.__doc__ = base.__doc__ + " Асинхронно."
    extended_async.__name__ = fname + "_extended_async"
    extended_async.__doc__ = extended.__doc__ + " Асинхронно."
    return base, extended, base_async, extended_async


__all__ = []
for _fname, (_src, _params) in _SPEC.items():
    _base, _ext, _base_a, _ext_a = _make(_fname, _src, _params)
    globals()[_fname] = _base
    globals()[_fname + "_extended"] = _ext
    globals()[_fname + "_async"] = _base_a
    globals()[_fname + "_extended_async"] = _ext_a
    globals()[_fname + "_async_extended"] = _ext_a            # синоним: порядок слов не важен
    __all__ += [_fname, _fname + "_extended", _fname + "_async",
                _fname + "_extended_async", _fname + "_async_extended"]

del _fname, _src, _params, _base, _ext, _base_a, _ext_a
