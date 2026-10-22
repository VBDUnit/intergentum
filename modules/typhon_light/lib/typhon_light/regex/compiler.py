# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 7 — компилятор: AST регекс-паттерна → линейный байткод (bytecode.Program).

Обход дерева рекурсивным спуском, forward-переходы дозаполняются задним числом (backpatching).
Принципы:
- линейно: стресс `serotonin.stress(1)` за КАЖДУЮ выпущенную инструкцию (сперва стресс — он рвётся при нуле);
- `{n,m}` — СЧЁТЧИКОМ, не разворотом: одна копия тела + регистр-счётчик, поэтому `a{1000000}` даёт
  ~десяток инструкций, а не миллион (защита от взрыва размера байткода);
- притяжательный квантор `x*+` и атомарная группа `(?>x)` — атомарный барьер (без отката внутрь);
  `x*+` компилируется как `(?> x* )`.
- lookaround и атомарные группы — ВЛОЖЕННЫЕ подпрограммы (самодостаточны, у каждой свой набор
  счётчиков; массив захватов — общий с основной программой, поэтому захваты внутри успешного
  lookahead видны снаружи, как в `re`).

Простые кванторы `? * +` компилируются классической схемой SPLIT/JMP (без счётчика); счётчик включается
только для настоящих границ `{n,m}` (где это не сводится к `?`/`*`/`+`).
"""

from ..errors import TyphonError, ErrorKind
from .parser import parse_with_meta
from .ast_nodes import Repeat
from . import bytecode as bc

# Порог гейта по длине скомпилированной подпрограммы регулярки: с запасом над типичной длиной
# (от десятков до тысяч инструкций у сложного шаблона). 18 бит (262144).
_КОД_БИТ = 18



def compile(serotonin, pattern, init_flags=frozenset()):
    """Паттерн → Program (байткод). Сперва парсер (со своим стрессом), затем компиляция.
    Глобальные флаги {i,m,s} из ведущего `(?ims)` И из рантайм-флагов flags= (init_flags, буквы
    {i,m,s,x}) — начальное состояние флагов компилятора; x уже применён парсером как verbose."""
    root, ngroups, names, global_flags = parse_with_meta(serotonin, pattern, init_flags)
    return _Compiler(serotonin, ngroups, names, global_flags).compile_top(root)


class _Compiler:
    def __init__(self, serotonin, ngroups, group_names, flags=frozenset(), shared=None):
        self.serotonin = serotonin
        self.ngroups = ngroups
        self.group_names = group_names
        self.code = []
        self.ncounters = 0
        self.flags = flags                  # активные флаги матчинга {i,m,s,a} в текущей точке обхода
        # ОБЩЕЕ на всю компиляцию состояние для подпрограмм-вызовов (рекурсия). Один объект на главный
        # компилятор и все под-компиляторы (_compile_sub), чтобы вложенные CALL писали в ОДИН реестр.
        self.shared = shared if shared is not None else {
            "registry": {},        # {номер_ссылки → Program} — кладётся в Program.subprograms
            "group_nodes": {},     # {номер группы → её AST-узел} — для постройки подпрограммы (?k)
            "group_flags": {},     # {номер группы → флаги на момент её ОПРЕДЕЛЕНИЯ} — для (?k) извне
            "pending": set(),      # номера ссылок, для которых ещё надо построить подпрограмму
            "root": None,          # корневой узел — для подпрограммы (?R)/(?0)
        }

    # ── низкоуровневое ──

    def _emit(self, *instr):
        self.serotonin.stress(1)                 # сперва стресс (рвётся при нуле), потом выпуск инструкции
        self.code.append(list(instr))
        return len(self.code) - 1           # индекс выпущенной инструкции (для backpatching)

    def _here(self):
        return len(self.code)               # индекс СЛЕДУЮЩЕЙ инструкции

    def _new_register(self):
        r = self.ncounters                  # пул регистров: и счётчики {n,m}, и метки sp для защиты
        self.ncounters += 1
        return r

    def _resolve(self, ref):
        return ref if isinstance(ref, int) else self.group_names[ref]

    # ── вход ──

    def compile_top(self, root):
        self.shared["root"] = root          # для подпрограммы (?R)/(?0)
        self._emit(bc.SAVE, 0)              # начало всего совпадения (группа 0)
        self._compile(root)
        self._emit(bc.SAVE, 1)              # конец
        self._emit(bc.MATCH)
        main = bc.Program(self.code, self.ngroups, self.ncounters, dict(self.group_names),
                          self.shared["registry"])
        self._build_subprograms()           # наполнить реестр для всех вызванных ссылок (транзитивно)
        return main

    def _build_subprograms(self):
        """Построить подпрограммы для каждой вызванной ссылки (?R)/(?k). Транзитивно: подпрограмма может
        звать другие ссылки или себя. Заявка-заглушка (None) до постройки не даёт самоссылке строиться
        повторно — на рантайме CALL берёт уже готовую Program из того же общего реестра.

        ЗАЩИТНЫЙ НАЛОГ: добавление в реестр облагается нарастающе — `1 + длина_новой + вес_всех_прежних`
        (суммарно квадрат по числу подпрограмм). Постройка и так обложена `_emit` поинструкционно; этот
        стресс — ВТОРАЯ независимая линия на случай НАШЕГО бага, при котором наполнение зациклится мимо
        `_emit`. Для легального числа подпрограмм (= число групп) — копейки; для убегающего — взрыв."""
        reg, pending = self.shared["registry"], self.shared["pending"]
        weight = 0
        while pending:
            ref = pending.pop()
            if ref in reg:
                continue
            reg[ref] = None                                  # заявка: самоссылка не построит повторно
            node = self.shared["root"] if ref == 0 else self.shared["group_nodes"].get(ref)
            if node is None:
                raise TyphonError(ErrorKind.SYNTAX, "invalid group reference %d" % ref)
            # флаги: для (?R) — глобальные (весь паттерн), для (?k) — место ОПРЕДЕЛЕНИЯ группы k
            flags = self.flags if ref == 0 else self.shared["group_flags"].get(ref, self.flags)
            sub = self._compile_sub(node, flags)             # может добавить новые ссылки в pending
            # Три слагаемых — три отдельных списания (гейт по величине, потом плата). `weight`
            # копит длину уже скомпилированных подпрограмм: это накрутка за упорство, отдельная
            # от платы за размер текущей подпрограммы.
            self.serotonin.stress(1)                             # пол: плата за сам факт постройки
            self.serotonin.stress_magnitude(len(sub.code), _КОД_БИТ)
            self.serotonin.stress(len(sub.code))                 # величина: длина подпрограммы
            self.serotonin.stress(weight)                        # нарастающий защитный стресс
            weight += len(sub.code)
            reg[ref] = sub

    def _compile_sub(self, node, flags=None):
        """Скомпилировать узел как самодостаточную подпрограмму (свои счётчики, терминатор MATCH).
        Флаги матчинга: переданные (для (?k) — место определения группы) либо текущие. Общее состояние
        (реестр/очередь) делится — вложенные CALL внутри подпрограммы тоже регистрируют свои ссылки."""
        sub = _Compiler(self.serotonin, self.ngroups, self.group_names,
                        self.flags if flags is None else flags, self.shared)
        sub._compile(node)
        sub._emit(bc.MATCH)
        return bc.Program(sub.code, self.ngroups, sub.ncounters, dict(self.group_names),
                          self.shared["registry"])

    def _compile(self, node):
        method = getattr(self, "_c_" + node._tag, None)
        if method is None:                  # защита: неизвестный узел — внутренняя ошибка
            raise TyphonError(ErrorKind.INTERNAL, "internal error", debug="компилятор не знает узел %r" % node._tag)
        method(node)

    # ── атомы ──

    def _c_lit(self, node):
        ci = "i" in self.flags
        asc = "a" in self.flags
        if ci or asc:
            self._emit(bc.CHAR, node.ch, ci, asc)   # ci — регистронезависимость; asc — ASCII-фолд
        else:
            self._emit(bc.CHAR, node.ch)

    def _c_any(self, node):
        if "s" in self.flags:
            self._emit(bc.ANY, True)                # DOTALL: точка ловит и перевод строки
        else:
            self._emit(bc.ANY)

    def _c_class(self, node):
        ci = "i" in self.flags
        asc = "a" in self.flags
        if ci or asc:
            self._emit(bc.CLASS, node.negated, tuple(node.items), ci, asc)
        else:
            self._emit(bc.CLASS, node.negated, tuple(node.items))

    def _c_anchor(self, node):
        ml = "m" in self.flags and node.kind in ("line_start", "line_end")
        asc = "a" in self.flags and node.kind in ("word_boundary", "not_word_boundary",
                                                   "word_start", "word_end")
        if ml or asc:
            self._emit(bc.ASSERT, node.kind, ml, asc)   # ml — для ^/$; asc — для \b/\B/\m/\M
        else:
            self._emit(bc.ASSERT, node.kind)

    def _c_keep(self, node):
        self._emit(bc.SAVE, 0)              # \K — переустановить начало совпадения (группа 0) в текущую sp

    def _c_backref(self, node):
        ci = "i" in self.flags
        asc = "a" in self.flags
        if ci or asc:
            self._emit(bc.BACKREF, self._resolve(node.ref), ci, asc)
        else:
            self._emit(bc.BACKREF, self._resolve(node.ref))

    def _c_scoped(self, node):
        saved = self.flags
        self.flags = (self.flags | node.on) - node.off
        try:
            self._compile(node.node)
        finally:
            self.flags = saved

    def _c_empty(self, node):
        pass                                # пустое совпадение — ноль инструкций

    # ── составные ──

    def _c_concat(self, node):
        for child in node.nodes:
            self.serotonin.stress(1)            # самозаряд per-узел (независимо от _emit)
            self._compile(child)

    def _c_group(self, node):
        if node.capturing:
            self.shared["group_nodes"][node.index] = node   # для подпрограммы (?k), если её позовут
            self.shared["group_flags"][node.index] = self.flags   # флаги места определения (для (?k) извне)
            self._emit(bc.SAVE, 2 * node.index)
            self._compile(node.node)
            self._emit(bc.SAVE, 2 * node.index + 1)
            self._emit(bc.SETLAST, node.index)      # пометить как последнюю закрытую (для m.lastindex)
        else:
            self._compile(node.node)

    def _c_call(self, node):
        # вызов подпрограммы (база рекурсии): резолвим имя в номер, эмитим CALL, ставим в очередь постройки.
        ref = node.ref
        if isinstance(ref, str):                          # (?&имя)/(?P>имя) — имя в номер группы
            if ref not in self.group_names:
                raise TyphonError(ErrorKind.SYNTAX, "unknown group name %s" % ref)
            ref = self.group_names[ref]
        self._emit(bc.CALL, ref)
        self.shared["pending"].add(ref)

    def _c_alt(self, node):
        # b0|b1|...|bk:  split b0,next ; b0 ; jmp END ; next: split b1,next2 ; b1 ; jmp END ; ... ; bk
        branches = node.branches
        ends = []
        last = len(branches) - 1
        for i, b in enumerate(branches):
            self.serotonin.stress(1)            # самозаряд per-ветку (независимо от _emit)
            if i < last:
                sp = self._emit(bc.SPLIT, None, None)
                self.code[sp][1] = self._here()      # эта ветка — сразу за split
                self._compile(b)
                ends.append(self._emit(bc.JMP, None))
                self.code[sp][2] = self._here()      # следующая ветка
            else:
                self._compile(b)                     # последняя ветка — без split
        end = self._here()
        for j in ends:
            self.code[j][1] = end

    def _c_look(self, node):
        sub = self._compile_sub(node.node)
        if node.behind:
            width = _fixed_width(self.serotonin, node.node)   # lookbehind требует фикс. ширины (как re)
            if width is None:
                raise TyphonError(ErrorKind.SYNTAX,
                                  "look-behind requires fixed-width pattern")
            self._emit(bc.LOOK, True, node.negate, sub, width)
        else:
            self._emit(bc.LOOK, False, node.negate, sub)

    def _c_atomic(self, node):
        sub = self._compile_sub(node.node)
        self._emit(bc.ATOMIC, sub)

    def _c_cond(self, node):
        gi = self._resolve(node.ref)
        c = self._emit(bc.COND, gi, None)            # группа gi не участвовала → прыжок на ветку no
        self._compile(node.yes)
        j = self._emit(bc.JMP, None)
        self.code[c][2] = self._here()               # ветка no
        self._compile(node.no)
        self.code[j][1] = self._here()               # конец

    def _c_define(self, node):
        # блок (?(DEFINE)...): объявляет подшаблоны (для вызова (?&имя)/(?N)), но САМ не матчит —
        # zero-width, ноль инструкций в основном потоке. Компилируем тело в ВЫКИДНОЙ буфер: обычные
        # _c_group/_c_scoped записывают группы тела в реестр (group_nodes/group_flags) с верным флаг-
        # контекстом, _c_call ставит их связи в очередь; затем буфер ВЫБРАСЫВАЕМ. Подпрограммы для
        # реально вызванных групп достроит лениво _build_subprograms (транзитивно по pending). Серотонин
        # за обработку тела тратится естественно (за каждую инструкцию черновика — защитно, пропорц.).
        saved_code = self.code
        self.code = []
        try:
            self._compile(node.body)
        finally:
            self.code = saved_code                   # выбросить черновик — на месте блока пусто

    def _c_repeat(self, node):
        if node.mode == "possessive":
            # x{...}+ ≡ (?> жадный x{...} ): атомарный барьер вокруг жадного повтора
            greedy = Repeat(node.node, node.min, node.max, "greedy")
            self._emit(bc.ATOMIC, self._compile_sub(greedy))
            return
        self._compile_repeat(node.node, node.min, node.max, node.mode == "greedy")

    # ── повторы ──

    def _compile_repeat(self, child, mn, mx, greedy):
        # простые случаи — классической схемой
        if mn == 0 and mx == 1:
            self._rep_opt(child, greedy)
        elif mn == 0 and mx is None:
            self._rep_star(child, greedy)
        elif mn == 1 and mx is None:
            self._rep_plus(child, greedy)
        elif mx is None:                         # {n,} (n>=2) = e{n} (обязательно) · e* (с защитой)
            self._rep_exactly(child, mn)
            self._rep_star(child, greedy)
        else:                                    # {n,m} конечный — счётчик ограничивает, цикл конечен
            self._rep_counted(child, mn, mx, greedy)

    def _rep_opt(self, child, greedy):
        # ?:  split A,E (greedy) / split E,A (lazy) ; A: child ; E:   (повтора нет — защита не нужна)
        sp = self._emit(bc.SPLIT, None, None)
        a = self._here()
        self._compile(child)
        e = self._here()
        self._set_split(sp, a, e, greedy)

    def _rep_star(self, child, greedy):
        # *:  L: mark r ; split A,E ; A: child ; progress r,E ; jmp L ; E:
        # mark/progress — защита от бесконечного цикла на теле, матчащем пустоту
        r = self._new_register()
        l = self._here()
        self._emit(bc.MARK, r)
        sp = self._emit(bc.SPLIT, None, None)
        a = self._here()
        self._compile(child)
        pr = self._emit(bc.PROGRESS, r, None)
        self._emit(bc.JMP, l)
        e = self._here()
        self._set_split(sp, a, e, greedy)
        self.code[pr][2] = e

    def _rep_plus(self, child, greedy):
        # +:  L: mark r ; child ; progress r,E ; split L,E (greedy)/split E,L (lazy) ; E:
        r = self._new_register()
        l = self._here()
        self._emit(bc.MARK, r)
        self._compile(child)
        pr = self._emit(bc.PROGRESS, r, None)
        sp = self._emit(bc.SPLIT, None, None)
        e = self._here()
        self._set_split(sp, l, e, greedy)
        self.code[pr][2] = e

    def _rep_exactly(self, child, n):
        # e{n} ровно n раз:  zero r ; C: cmpge r,n,E ; child ; inc r ; jmp C ; E:  (конечно, без защиты)
        r = self._new_register()
        self._emit(bc.ZERO, r)
        c = self._here()
        cm = self._emit(bc.CMPGE, r, n, None)
        self._compile(child)
        self._emit(bc.INC, r)
        self._emit(bc.JMP, c)
        e = self._here()
        self.code[cm][3] = e

    def _rep_counted(self, child, mn, mx, greedy):
        # {n,m} конечный счётчиком (одна копия тела), цикл конечен (r ограничен m):
        #   zero r ; C: cmplt r,n,B ; cmpge r,m,E ; split B,E ; B: child ; inc r ; jmp C ; E:
        r = self._new_register()
        self._emit(bc.ZERO, r)
        c = self._here()
        cmplt = self._emit(bc.CMPLT, r, mn, None)    # r<n → обязательная итерация (B)
        cmpge = self._emit(bc.CMPGE, r, mx, None)    # r>=m → стоп (E)
        sp = self._emit(bc.SPLIT, None, None)
        b = self._here()
        self._compile(child)
        self._emit(bc.INC, r)
        self._emit(bc.JMP, c)
        e = self._here()
        self.code[cmplt][3] = b
        self.code[cmpge][3] = e
        self._set_split(sp, b, e, greedy)

    def _set_split(self, idx, first_choice, exit_choice, greedy):
        # жадный: сперва пробуем продолжать (first_choice), выход — на откат; ленивый — наоборот
        if greedy:
            self.code[idx][1] = first_choice
            self.code[idx][2] = exit_choice
        else:
            self.code[idx][1] = exit_choice
            self.code[idx][2] = first_choice


def _fixed_width(serotonin, node):
    """Фиксированная ширина узла в символах, или None если переменная (проверка lookbehind, как re).
    Стресс за каждый посещённый узел (принцип «сперва серотонин»)."""
    serotonin.stress(1)
    t = node._tag
    if t in ("lit", "any", "class"):
        return 1
    if t in ("anchor", "empty", "look", "define", "keep"):
        return 0                                    # нулевой ширины (define — блок объявлений; keep — \K)
    if t == "backref":
        return None                                 # длина зависит от захвата — переменная
    if t == "concat":
        total = 0
        for c in node.nodes:
            w = _fixed_width(serotonin, c)
            if w is None:
                return None
            total += w
        return total
    if t == "alt":
        ws = [_fixed_width(serotonin, b) for b in node.branches]
        if any(w is None for w in ws):
            return None
        return ws[0] if all(w == ws[0] for w in ws) else None
    if t == "repeat":
        if node.min != node.max:
            return None                             # переменное число повторов
        w = _fixed_width(serotonin, node.node)
        if w is None:
            return None
        # оба множителя заданы шаблоном (`{n}` любой длины) — гейт по величине до умножения
        serotonin.stress_magnitude(node.min, 16)
        serotonin.stress_magnitude(w, 16)
        return node.min * w
    if t in ("group", "atomic"):
        return _fixed_width(serotonin, node.node)
    if t == "cond":
        wy = _fixed_width(serotonin, node.yes)
        wn = _fixed_width(serotonin, node.no)
        if wy is None or wn is None:
            return None
        return wy if wy == wn else None
    return None
