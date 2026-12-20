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
    __slots__ = ("events", "warnings", "findings", "error", "mark", "compared_to_previous", "skipped",
                 "new", "remaining", "changed", "cleared", "removed")

    def __init__(self, mark):
        self.mark = mark
        self.compared_to_previous = False
        self.skipped = []
        self.new, self.remaining, self.changed, self.cleared, self.removed = [], [], [], [], []
        self.events = []
        self.warnings = []
        self.findings = []
        self.error = None

    def text(self, converter=None):
        """Текст отчёта конвертером (по умолчанию — `ReportText`)."""
        return (converter or ReportText()).format(self)


    def compared(self, scene, h):
        """Compare successive completed checks, never a partial or disabled check."""
        h.stress()
        settings = scene.check
        previous = scene._last_check
        old_size = previous[-1] if previous is not None else 0
        h.stress_amount((len(self.findings) + len(settings._ignored)) / 16)
        h.charge(4096 + 256 * len(settings._ignored))
        self.skipped = settings.omissions()
        current = {}
        ref = None
        size = 0
        # A long report remains accessible, but is not retained as permanent scene state.
        if settings.enabled and len(self.findings) <= 1024 and len(settings._ignored) <= 512:
            config = settings.as_dict()
            size = 8192 + 512 * len(self.findings) + 256 * len(settings._ignored)
            h.charge(size)
            if previous is not None and previous[0] == self.mark and previous[1] == config:
                ref = previous[2]
            for f in self.findings:
                if f.severity != "warning":
                    continue
                key = (f.code, f.ids)
                other = (f.params.get("other") or {}).get("node")
                current[key] = (f.names, f.value, f.unit, other)
                if ref is not None:
                    if key not in ref:
                        self.new.append(f)
                    elif ref[key] != current[key]:
                        self.changed.append((f, ref[key][1], ref[key][2]))
                    else:
                        self.remaining.append(f)
            if ref is not None:
                self.compared_to_previous = True
                h.charge(96 * scene.node_count)
                alive = {n.id for n in scene.iter_nodes()}
                for (code, ids), data in ref.items():
                    if (code, ids) not in current:
                        target = self.cleared if all(i in alive for i in ids) else self.removed
                        target.append((code, data[0]))
            scene._last_check = (scene._names.mark(), config, current, size)
        else:
            scene._last_check = None
        scene._live_bytes += size - old_size


class ReportText(Wording):
    """Отчёт действия → текст (по-английски, таблица `messages`): дельта (`ChangesText`), предупреждения,
    находки, ошибка. Перекрываемые части: `changes`, `warnings_section`, `findings_section`, `error_section`."""

    def __init__(self, changes_text=None):
        self.changes_text = changes_text or ChangesText()

    def format(self, rep, h=None):
        h = _builder_h(h)
        h.stress()
        h.stress_amount((len(rep.events) + len(rep.warnings) + len(rep.findings)) / 256.0)
        h.charge(256 * (len(rep.events) + len(rep.warnings) + len(rep.findings)))
        parts = (self.error_section(rep), self.warnings_section(rep), self.findings_section(rep),
                 self.changes(rep, h))
        return "\n".join(p for p in parts if p)

    def changes(self, rep, h):
        return self.changes_text.format(rep.events, h)

    #: находка проверки сцены → код события действия, которое уже говорит о той же паре (свёртка, АРХ §6.2)
    # NEAREST need not point at the main component. DEGENERATE and INTERSECTS
    # do not carry the same facts as global open-surface and volume warnings.
    COVERED = {"TOUCHING": ("TOUCHING",)}

    def shown_findings(self, rep):
        said = set()
        for e in rep.events:
            if e.get("kind") == "relation" and e.get("code") == "TOUCHING":
                other = ((e.get("params") or {}).get("other") or {}).get("node")
                said.add(frozenset((e.get("node"), other)))
        return [f for f in rep.findings if f.code != "TOUCHING" or frozenset(f.names) not in said]

    def warnings_section(self, rep):
        texts = {str(f) for f in rep.findings}           # предупреждение находки — уже в находках или в событии
        ws = [w for w in rep.warnings if w["message"] not in texts]
        if not ws:
            return ""
        return "\n".join([self.say("warnings", n=len(ws))] + [
            self.say("warning", category=w["category"], message=w["message"]) for w in ws])

    def compact_findings(self, rep, render):
        """Keep individual findings in the report. Group only their automatic text."""
        lines = []
        if rep.skipped:
            lines.append("Checks skipped: " + ", ".join(rep.skipped))
        if rep.error is not None:
            return "\n".join(lines)

        def group(label, findings):
            groups = {}
            for f in findings:
                groups.setdefault(f.code, []).append(f)
            for code, items in groups.items():
                sample = items[:2]
                if code == "FLOATING" and len(items) > 2:
                    sample = [min(items, key=lambda x: x.value), max(items, key=lambda x: x.value)]
                lines.append("%s %s ×%d: %s" % (label, code, len(items), " | ".join(render(f) for f in sample)))

        if rep.compared_to_previous:
            group("new", rep.new)
            for f, old, unit in rep.changed[:4]:
                change = " (was %s)" % self.length(old, unit) if f.code == "FLOATING" else ""
                lines.append("changed %s: %s%s" % (f.code, render(f), change))
            if len(rep.changed) > 4:
                lines.append("+%d changed" % (len(rep.changed) - 4))
            for label, items in (("cleared", rep.cleared), ("object removed", rep.removed)):
                if items:
                    lines.append("%s ×%d: %s" % (label, len(items), ", ".join(
                        "%s %s" % (code, "/".join(names)) for code, names in items[:3])))
            group("remaining", rep.remaining)
        else:
            group("current", (f for f in self.shown_findings(rep) if f.severity == "warning"))
        return "\n".join(lines)

    def findings_section(self, rep):
        warnings = self.compact_findings(rep, self.finding)
        info = [self.finding(f) for f in self.shown_findings(rep) if f.severity != "warning"]
        return "\n".join(x for x in [warnings] + info if x)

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
                if rep.error is None:
                    try:
                        with scene._diagnostic_pass() as h:
                            rep.events = scene.changes(rep.mark)
                            if check is not None:
                                rep.findings = check(scene)
                                rep.compared(scene, h)
                    except BaseException as error:
                        rep.error = error
                        raise
                caught = [w for w in rec if issubclass(w.category, Micro3DWarning)]
                rep.warnings = [{"category": w.category.__name__, "message": str(w.message)} for w in caught]
    finally:
        for w in caught:                               # снова — хост доводит их до агента
            _warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
