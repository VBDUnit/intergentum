# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.track — отчёт действия агента (АРХ_ДИАГНОСТИКА §11.1, ТЗ_MVP М1).

    with sc.track() as rep:
        ...любые действия со сценой...
    print(rep.text())

`ActionReport` — ДАННЫЕ: `events` (дельта имён, как `Scene.changes`), `warnings` (категория и текст
каждого предупреждения либы за блок), `findings` (находки механической проверки, М2), `error`
(исключение блока или None — блок его всё равно пробрасывает). Предупреждения после выхода
выпускаются СНОВА: правило «хост доводит предупреждения до агента» (АРХ_СЦЕНА_API §4) не ломается
отчётом. Текст — класс-конвертер `ReportText` (дельту печатает `ChangesText`); наследник меняет вид.
"""
import contextlib as _contextlib
import warnings as _warnings

from ..core.errors import Micro3DWarning
from ..core.limits import _builder_h
from .changes_text import ChangesText
from .messages import Wording


class ActionReport:
    """Что сделал блок действий: события, предупреждения, находки, ошибка."""
    __slots__ = ("events", "warnings", "findings", "error", "mark")

    def __init__(self, mark):
        self.mark = mark
        self.events = []
        self.warnings = []
        self.findings = []
        self.error = None

    def text(self, converter=None):
        """Текст отчёта конвертером (по умолчанию — `ReportText`)."""
        return (converter or ReportText()).format(self)


class ReportText(Wording):
    """Отчёт действия → текст (по-английски, таблица `messages`): дельта (`ChangesText`), предупреждения,
    находки, ошибка. Перекрываемые части: `changes`, `warnings_section`, `findings_section`, `error_section`."""

    def __init__(self, changes_text=None):
        self.changes_text = changes_text or ChangesText()

    def format(self, rep, h=None):
        h = _builder_h(h)
        h.stress()
        h.stress_amount((len(rep.events) + len(rep.warnings) + len(rep.findings)) / 256.0)
        parts = [self.changes(rep, h)]
        for sec in (self.warnings_section(rep), self.findings_section(rep), self.error_section(rep)):
            if sec:
                parts.append(sec)
        return "\n".join(parts)

    def changes(self, rep, h):
        return self.changes_text.format(rep.events, h)

    #: находка проверки сцены → код события действия, которое уже говорит о той же паре (свёртка, АРХ §6.2)
    COVERED = {"INTERPENETRATION": ("INTERSECTS", "INSIDE_ANOTHER"), "FLOATING": ("NEAREST",),
               "TOUCHING": ("TOUCHING",), "INSIDE_OUT": ("DEGENERATE",), "OPEN": ("DEGENERATE",)}

    def shown_findings(self, rep):
        """Находки проверки без тех, о которых уже сказало событие действия (та же пара тел)."""
        said = {}
        for e in rep.events:
            if e.get("kind") in ("relation", "finding"):
                other = ((e.get("params") or {}).get("other") or {}).get("node")
                said.setdefault(e.get("code"), set()).add(frozenset(x for x in (e.get("node"), other) if x))
        out = []
        for f in rep.findings:
            names = frozenset(f.names)
            covered = any(names == pair or (len(names) == 1 and names <= pair)
                          for code in self.COVERED.get(f.code, ()) for pair in said.get(code, ()))
            if not covered:
                out.append(f)
        return out

    def warnings_section(self, rep):
        texts = {str(f) for f in rep.findings}           # предупреждение находки — уже в находках или в событии
        ws = [w for w in rep.warnings if w["message"] not in texts]
        if not ws:
            return ""
        return "\n".join([self.say("warnings", n=len(ws))] + [
            self.say("warning", category=w["category"], message=w["message"]) for w in ws])

    def findings_section(self, rep):
        fs = self.shown_findings(rep)
        if not fs:
            return ""
        return "\n".join([self.say("findings", n=len(fs))] + [
            self.say("finding_item", text=self.finding(f)) for f in fs])

    def error_section(self, rep):
        if rep.error is None:
            return ""
        return self.say("error", type=type(rep.error).__name__, message=rep.error)


@_contextlib.contextmanager
def track(scene, check=None):
    """Отчёт блока действий над сценой. `check(scene)` → находки (механическая проверка, М2) —
    зовётся на выходе, если задан; ошибка блока пробрасывается после записи в отчёт."""
    rep = ActionReport(scene.mark())
    caught = []
    try:
        with _warnings.catch_warnings(record=True) as rec:
            _warnings.simplefilter("always", Micro3DWarning)
            try:
                yield rep
            except BaseException as e:
                rep.error = e
                raise
            finally:
                rep.events = scene.changes(rep.mark)
                if check is not None and rep.error is None:
                    rep.findings = list(check(scene))       # её предупреждения — тоже в отчёт
                caught = [w for w in rec if issubclass(w.category, Micro3DWarning)]
                rep.warnings = [{"category": w.category.__name__, "message": str(w.message)} for w in caught]
    finally:
        for w in caught:                               # снова — хост доводит их до агента
            _warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
