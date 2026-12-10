# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Статический анализ имён ДО запуска: к каким переменным обращается код.

Идея: распарсить исходник и пройтись по дереву, собрав имена в позициях чтения (load) и записи (store).
Из этого:
  reads        — имена, читаемые в коде;
  assigns      — имена, которым присваивают;
  free         — reads - assigns - встроенные/модули = внешние имена, которые обязан дать хост (входы);
  uses_dynamic — есть ли eval/exec, в который мы НЕ смогли заглянуть (строка собирается на лету).

Честный предел: eval/exec исполняют строку. Если строка — литерал, мы её тут же разбираем рекурсивно и
подмешиваем её имена (слепого пятна нет). Если строка вычисляемая (eval(var), eval("a"+b)) — узнать имена
до запуска невозможно, поднимаем uses_dynamic. Когда флаг поднят, free неполон: хост должен дать всё либо
не запускать. Точную правду по факту запуска даёт рантайм-счётчик RunResult.input_reads.

Разбор защищён серотонином (как и везде): гигантский/сверхглубокий исходник выгорает, а не вешает процесс.
"""

from .serotonin import Serotonin
from .errors import TyphonError, ErrorKind
from .lang.lexer import tokenize
from .lang.parser import parse
from .lang import ast_nodes as ast
from .config import depth_cost


def _external_names():
    """Имена, которые НЕ являются входами: встроенные функции и модули-пространства."""
    from . import builtins
    names = set(builtins._REGISTRY.keys())
    names |= {"tre", "math", "probe"}      # модули-пространства (probe и так выключен, но исключаем)
    from .exception_catalog import PARENTS
    names |= set(PARENTS)
    return names


def _собрать_global(serotonin, тело):
    """Имена, объявленные `global` в теле функции — на любой глубине вложенности блоков."""
    serotonin.stress(1)
    найденные = set()

    def обойти(узлы, level=0):
        serotonin.stress(depth_cost(level))
        serotonin.stress(len(узлы))
        for узел in узлы:
            serotonin.stress(1)
            if isinstance(узел, ast.Global):
                serotonin.stress(len(узел.names))
                for name in узел.names:
                    serotonin.stress(len(name))
                    найденные.add(name)
            elif isinstance(узел, ast.If):
                обойти(узел.body, level + 1); обойти(узел.orelse, level + 1)
            elif isinstance(узел, ast.Try):
                обойти(узел.body, level + 1); обойти(узел.orelse, level + 1); обойти(узел.finalbody, level + 1)
                for handler in узел.handlers:
                    обойти(handler.body, level + 1)
            elif isinstance(узел, (ast.While, ast.For)):
                обойти(узел.body, level + 1)
                if узел.orelse:
                    обойти(узел.orelse, level + 1)
    обойти(тело)
    return найденные


class _NameWalker:
    """Обходит дерево, обобщённо по полю _fields каждого узла. Особо обрабатывает позиции записи
    (цели присваивания) и вызовы eval/exec."""

    def __init__(self, serotonin):
        self.serotonin = serotonin
        self.reads = set()
        self.assigns = set()
        self.uses_dynamic = False
        # Подпрограммы: имя → число параметров. Хосту это нужно, чтобы понимать, что скрипт
        # объявляет, а не только что читает.
        self.functions = {}
        # Имена, локальные для функций: параметры и присваиваемые внутри без `global`.
        # Их хост давать НЕ должен — иначе `free` окажется забит внутренней кухней скрипта.
        self.locals = set()

    def walk(self, node, store=False, level=0):
        """Обойти узел. `level` — глубина в дереве, она же цена узла.

        Обход ПЛАТИТ САМ (каждый слой списывает за себя и не полагается на то,
        что за него уже заплатил вызывающий). Дерево к этому моменту действительно оплачено
        разбором, поэтому неограниченной дыры тут нет — но слой, делающий работу, обязан
        быть вооружён независимо. Именно из-за безоплатного обхода проглоченное выгорание
        (задача 1 фазы 1) давало не «окно в одну операцию», а полный успешный анализ на
        нулевом остатке: следующего списания просто не наступало.

        Закон — тот же, что у разбора и у обхода значений, и это осознанно.

        ИСТОРИЯ ЭТОГО МЕСТА, чтобы её не переоткрывали. В фазе 2 здесь стоял более пологий
        закон (`1 + level` плюс экспонента только за порогом 384). Поводом было наблюдение,
        что левоассоциативная цепочка `x0 + x1 + ... + x199` даёт глубину дерева, равную
        числу слагаемых, и получает при экспоненте астрономическую цену. Довод звучал как
        «формула душит честное выражение».

        Аудит защиты этот довод отверг, и правильно. Во-первых, в Typhon честного
        душат открыто и заявленно (`Typhon.md`: «долгие алгоритмы тут не живут») — сама по
        себе гибель тяжёлого выражения основанием ничего менять не является. Во-вторых, и
        это решает: замер показал, что `run` на такой цепочке выгорает ТОЧНО ТАК ЖЕ, потому
        что обход значений платит по той же экспоненте. То есть анализ не «душил честное» —
        он в точности повторял поведение исполнения. Пологий закон это согласие ломал:
        `analyze` начинал принимать код, который `run` отвергает.

        При прочих равных побеждает более пугливый закон. Прочие тут равны —
        экспонента выжигает запас к 70-му уровню при стене стека около 994-го, запас
        четырнадцатикратный, и настоящая опасность этого слоя (переполнение стека Python,
        дававшее `internal` вместо честного выгорания) закрыта с большим зазором.

        Списывается ДО спуска к детям, поэтому глубокое дерево выжигает запас по дороге
        вниз, а не после.

        Список узлов — не уровень вложенности: его элементы остаются детьми того же
        родителя и идут на той же глубине."""
        if node is None:
            return
        if isinstance(node, list):
            # Literal pieces and absent defaults are visited without entering an AST node.
            self.serotonin.stress(len(node))
            for item in node:
                self.walk(item, store, level)
            return
        if not isinstance(node, ast.Node):
            return                          # строки (op/attr/conversion), числа и пр. — не имена

        # Самозаряд слоя, ДО спуска к детям. Закон тот же, что у разбора и у обхода
        # значений: узел на глубине `level` стоит `depth_cost(level)` — не меньше единицы,
        # экспонента 6/5 по глубине.
        self.serotonin.stress(depth_cost(level))
        deeper = level + 1

        t = type(node).__name__

        if t == "Name":
            (self.assigns if store else self.reads).add(node.id)
            return

        if t == "ExceptHandler":
            self.walk(node.type, False, deeper)
            self.walk(node.target, True, deeper)
            self.walk(node.body, False, deeper)
            return
        if t == "Import":
            for name, alias in node.names:
                self.serotonin.stress(1)
                self.serotonin.stress(len(name))
                self.assigns.add(alias if alias is not None else name.split(".", 1)[0])
            return
        if t == "ImportFrom":
            for name, alias in node.names:
                self.serotonin.stress(1)
                self.serotonin.stress(len(name))
                self.assigns.add(alias if alias is not None else name)
            return

        if t == "FunctionDef":              # def имя(параметры): тело
            # Имя функции — НЕ переменная: его нельзя прочитать или присвоить, только
            # вызвать. Поэтому оно не идёт ни в reads, ни в assigns, а живёт отдельно.
            self.serotonin.stress(len(node.name))
            self.functions[node.name] = len(node.params)
            self.walk(node.defaults, False, deeper)
            # Параметры и всё, что присваивается в теле, — локальные. Без этого разделения
            # `free` включал бы `x` из `def f(x)` как «имя, которое должен дать хост», и
            # проверка «скрипт читает только переданное» теряла бы смысл.
            вложенный = _NameWalker(self.serotonin)
            вложенный.walk(node.body, False, deeper)
            глобальные = _собрать_global(self.serotonin, node.body)
            self.serotonin.stress(len(node.params))
            for name in node.params:
                self.serotonin.stress(len(name))
            self.serotonin.stress(len(вложенный.assigns))
            локальные = (set(node.params) | (вложенный.assigns - глобальные))
            for collector in (node.vararg, node.kwarg):
                if collector is not None:
                    self.serotonin.stress(len(collector))
                    локальные.add(collector)
            self.serotonin.stress(len(локальные))
            self.locals |= локальные
            self.serotonin.stress(len(вложенный.functions))
            self.functions.update(вложенный.functions)
            self.uses_dynamic = self.uses_dynamic or вложенный.uses_dynamic
            # Наружу отдаём только то, что тело берёт ИЗВНЕ: чтения минус локальные.
            self.serotonin.stress(len(вложенный.reads))
            self.reads |= (вложенный.reads - локальные)
            # Присваивания через `global` — настоящие внешние записи.
            self.serotonin.stress(len(вложенный.assigns))
            self.assigns |= (вложенный.assigns & глобальные)
            self.serotonin.stress(len(вложенный.locals))
            self.locals |= (вложенный.locals - глобальные)
            return

        if t == "Global":                   # global a, b
            # Сам по себе `global` ничего не читает и не пишет: он лишь меняет смысл
            # присваиваний ниже по телу. Обрабатывается в ветке FunctionDef.
            return

        if t == "Return":
            self.walk(node.value, False, deeper)
            return

        if t == "Assign":                   # targets = value
            self.walk(node.value, False, deeper)
            for tgt in node.targets:
                self.walk(tgt, True, deeper)
            return

        if t == "AugAssign":                # x += value : цель читается И пишется
            self.walk(node.value, False, deeper)
            tgt = node.target
            if isinstance(tgt, ast.Name):
                self.reads.add(tgt.id)
                self.assigns.add(tgt.id)
            else:
                self.walk(tgt, True, deeper)        # a[i] += / a.b += : value/index — чтения (ниже)
            return

        if t == "Delete":                   # del цели: имя читается (должно существовать) и пишется
            for tgt in node.targets:
                self._walk_del_target(tgt, deeper)
            return

        if t == "For":                      # for target in iter: ...
            self.walk(node.iter, False, deeper)
            self.walk(node.target, True, deeper)
            self.walk(node.body, False, deeper)
            if node.orelse:
                self.walk(node.orelse, False, deeper)
            return

        if t == "Comprehension":            # for target in iter [if ...] — переменная-цель локальная
            self.walk(node.iter, False, deeper)
            self.walk(node.target, True, deeper)
            self.walk(node.ifs, False, deeper)
            return

        if t == "NamedExpr":                # морж: target := value
            self.walk(node.value, False, deeper)
            if isinstance(node.target, ast.Name):
                self.assigns.add(node.target.id)
            else:
                self.walk(node.target, True, deeper)
            return

        if store and t == "Subscript":      # a[i] = ... : a и i — ЧТЕНИЯ (только элемент пишется)
            self.walk(node.value, False, deeper)
            self.walk(node.index, False, deeper)
            return

        if store and t == "Attribute":      # x.attr = ... : x — ЧТЕНИЕ
            self.walk(node.value, False, deeper)
            return

        if store and t in ("Tuple", "List", "Starred"):   # распаковка a, b = ... : цели пишутся
            for f in node._fields:
                self.walk(getattr(node, f), True, deeper)
            return

        if t == "Call":
            self._maybe_dynamic(node, deeper)
            for f in node._fields:
                self.walk(getattr(node, f), False, deeper)
            return

        # обычный узел: все дочерние поля — чтения
        for f in node._fields:
            self.walk(getattr(node, f), False, deeper)

    def _walk_del_target(self, tgt, level):
        """Цель `del`: имя — и чтение (удаляют существующее), и запись (внутри функции делает
        его локальным, как присваивание). Элемент и атрибут — как цели записи: контейнер и
        индекс читаются."""
        self.serotonin.stress(depth_cost(level))
        if isinstance(tgt, ast.Name):
            self.reads.add(tgt.id)
            self.assigns.add(tgt.id)
        elif isinstance(tgt, (ast.Tuple, ast.List)):
            for e in tgt.elts:
                self._walk_del_target(e, level + 1)
        else:
            self.walk(tgt, True, level)

    def _maybe_dynamic(self, call, level=0):
        """eval(...)/exec(...): литеральную строку-код разбираем рекурсивно; вычисляемую — слепое пятно."""
        func = call.func
        if (isinstance(func, ast.Name) and func.id in ("eval", "exec")
                and (call.args or call.keywords)):
            self.serotonin.stress(len(call.args))
            self.serotonin.stress(len(call.keywords))
            if (any(isinstance(arg, ast.Starred) for arg in call.args)
                    or any(isinstance(kw, ast.MappingUnpack) for kw in call.keywords)):
                self.uses_dynamic = True
                return
            arg = call.args[0] if call.args else None
            if isinstance(arg, ast.Str):
                try:
                    sub = parse(self.serotonin, tokenize(self.serotonin, arg.value))
                except TyphonError as e:
                    # Ловим ТОЛЬКО то, ради чего блок написан: кривой код внутри строки.
                    # Всё остальное обязано лететь вверх — прежде всего ВЫГОРАНИЕ: оно
                    # «мгновенно и необратимо», и проглотить его здесь значило бы продолжить
                    # обход дерева на исчерпанном серотонине. Список разрешённого, а не
                    # запрещённого, — сознательно: при появлении нового вида ошибки он по
                    # умолчанию полетит наружу, а не будет тихо съеден (INTERNAL — тоже
                    # наружу: неожиданная ошибка библиотеки не есть «непрозрачный код»).
                    if e.kind != ErrorKind.SYNTAX:
                        raise
                    self.uses_dynamic = True      # отказ во вложенном исходнике виден только при запуске
                    return
                self.walk(sub, False, level)      # подмешиваем имена из вложенного кода
            else:
                self.uses_dynamic = True          # строка собирается на лету — не видим


def analyze_names(serotonin, module):
    """Пройти дерево: (reads, assigns, free, uses_dynamic, functions, locals).

    `free` — имена, которые обязан дать хост. С появлением подпрограмм из него исключаются
    ДВА новых класса имён, иначе проверка «скрипт читает только переданное» теряет смысл:

      * имена функций — их скрипт объявляет сам, хост их не даёт;
      * параметры и локальные переменные функций — внутренняя кухня скрипта."""
    w = _NameWalker(serotonin)
    w.walk(module, False)
    free = w.reads - w.assigns - _external_names() - set(w.functions) - w.locals
    return w.reads, w.assigns, free, w.uses_dynamic, w.functions, w.locals


class AnalyzeResult:
    """Итог статического анализа.

      ok            — удалось ли (False при ошибке разбора/выгорании);
      reads         — frozenset имён, читаемых в коде;
      assigns       — frozenset имён, которым присваивают;
      free          — frozenset внешних имён, которые должен дать хост (reads - assigns - встроенные);
      uses_dynamic  — есть ли eval/exec, в который не удалось заглянуть (тогда free НЕПОЛОН);
      error         — None при успехе, иначе TyphonError;
      serotonin_remaining — остаток серотонина после анализа;
      functions     — словарь {имя подпрограммы: число параметров}. Скрипт объявляет их сам,
                      хост их не даёт — поэтому в `free` они не входят;
      locals        — frozenset имён, локальных для функций (параметры и присваиваемые внутри
                      без `global`). Внутренняя кухня скрипта, в `free` тоже не входит."""
    __slots__ = ("ok", "reads", "assigns", "free", "uses_dynamic", "error",
                 "serotonin_remaining", "functions", "locals")

    def __init__(self, ok, reads, assigns, free, uses_dynamic, error, serotonin_remaining,
                 functions=None, locals=None):
        self.ok = ok
        self.reads = frozenset(reads)
        self.assigns = frozenset(assigns)
        self.free = frozenset(free)
        self.uses_dynamic = uses_dynamic
        self.error = error
        self.serotonin_remaining = serotonin_remaining
        self.functions = dict(functions) if functions else {}
        self.locals = frozenset(locals or ())

    def __repr__(self):
        if self.ok:
            return ("AnalyzeResult(ok=True, free=%r, reads=%r, assigns=%r, uses_dynamic=%r)"
                    % (sorted(self.free), sorted(self.reads), sorted(self.assigns), self.uses_dynamic))
        return "AnalyzeResult(ok=False, error=%r)" % (self.error,)


# ───────── связь с границей процесса ─────────
# Стату везём как ОБЫЧНОЕ значение-результат (словарь списков + флаг) в существующем конверте результата,
# чтобы не плодить новый формат. Воркер зовёт _analyze_to_runresult, хост разворачивает _runresult_to_analyze.

_STATS_KEYS = ("reads", "assigns", "free", "uses_dynamic", "functions", "locals")


def _analyze_to_runresult(source, serotonin_amount):
    """Разобрать и проанализировать; вернуть RunResult, где value — словарь со статой (для перевозки)."""
    from .evaluator import RunResult
    serotonin = Serotonin(serotonin_amount)
    try:
        module = parse(serotonin, tokenize(serotonin, source))
        reads, assigns, free, dyn, functions, locals_ = analyze_names(serotonin, module)
        value = {"reads": sorted(reads), "assigns": sorted(assigns),
                 "free": sorted(free), "uses_dynamic": dyn,
                 "functions": dict(functions), "locals": sorted(locals_)}
        return RunResult(True, value, serotonin.remaining, None)
    except TyphonError as e:
        return RunResult(False, None, serotonin.remaining, e)
    except Exception as сбой:
        # Правда — в debug: какой класс и какой текст. Public огрубляет (эталон, п. 6).
        clean = TyphonError(ErrorKind.INTERNAL, "internal error", None,
                            debug="внутренняя ошибка анализатора: %s: %s" % (type(сбой).__name__, сбой))
        return RunResult(False, None, serotonin.remaining, clean)


def _runresult_to_analyze(rr):
    """Развернуть RunResult (от воркера или из текущего процесса) в AnalyzeResult."""
    if not rr.ok:
        return AnalyzeResult(False, (), (), (), False, rr.error, rr.serotonin_remaining)
    v = rr.value
    # данные недоверенные (пришли через границу): проверяем форму
    if not (isinstance(v, dict) and all(k in v for k in _STATS_KEYS)
            and all(isinstance(v[k], list) for k in ("reads", "assigns", "free", "locals"))
            and isinstance(v["uses_dynamic"], bool)
            and isinstance(v["functions"], dict)):
        err = TyphonError(ErrorKind.PROTOCOL_VIOLATION, "internal error", None, debug="стата анализа имеет неверную форму")
        return AnalyzeResult(False, (), (), (), False, err, rr.serotonin_remaining)
    return AnalyzeResult(True, v["reads"], v["assigns"], v["free"], v["uses_dynamic"],
                         None, rr.serotonin_remaining, v["functions"], v["locals"])


def _analyze_internal(source, serotonin_amount):
    """Анализ в ТЕКУЩЕМ процессе (без рубежа изоляции). Возвращает AnalyzeResult."""
    return _runresult_to_analyze(_analyze_to_runresult(source, serotonin_amount))
