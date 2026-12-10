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
    from . import builtins     # относительно: пакет может лежать под другим именем
    names = set(builtins._REGISTRY.keys())
    names |= {"tre", "math", "probe"}      # модули-пространства (probe и так выключен, но исключаем)
    # ⚠ 0.9.0: `os` и `open` — имена ЯЗЫКА при файлах скрипта (`script_files`). Анализ про
    # флаг прогона не знает, но входом они не бывают ни при каком флаге: без него прогон
    # откажет на самом имени, с ним — имя есть. Предложить хосту дать вход `os` — ложь.
    from .exception_catalog import PARENTS
    names |= set(PARENTS)
    names |= {"os", "open"}
    return names


class _NameWalker:
    """Обходит дерево, обобщённо по полю _fields каждого узла. Особо обрабатывает позиции записи
    (цели присваивания) и вызовы eval/exec."""

    def __init__(self, serotonin):
        self.serotonin = serotonin
        self.reads = set()
        self.assigns = set()
        self.uses_dynamic = False
        # Обращения к объектам: имя (псевдоним фасада или переменная) → множество членов,
        # которые у него трогают. Это ДЕКЛАРАЦИЯ ДО ЗАПУСКА: политика хоста сверяет её со
        # своим списком разрешённого и решает, пускать ли скрипт вообще.
        #
        # Собираются ВСЕ обращения через точку, а не только к известным псевдонимам:
        # анализатор про псевдонимы этого прогона не знает — их назовут при `run`. Отбор по
        # именам делает тот, кто их назначил, то есть хост.
        self.member_calls = {}
        # Привязку самой встройки проверяем после обхода области. Объявление или
        # присваивание может находиться ниже вызова и попадать в его область видимости.
        self._getattr_calls = set()
        # Обращение, у которого имя члена собрано на лету, — непрозрачно так же, как
        # eval/exec: список методов заведомо неполон, и молчать об этом нельзя.
        self.dynamic_members = False
        # Подпрограммы: имя → число параметров. Скрипт объявляет их сам, хост их не даёт.
        self.functions = {}
        # Имена, локальные для функций: параметры и присваиваемые в теле без `global`.
        # Внутренняя кухня скрипта — хост их давать не должен.
        self.locals = set()
        # Имена из `global` в обходимом теле. Собираются тем же обходом, который за узлы
        # уже платит, — отдельный неоплаченный проход по телу был бы лишней работой.
        self.globals = set()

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

        if t == "FuncDef":                  # def имя(параметры): тело
            self._function(node, deeper)
            return

        if t == "Global":                   # global a, b
            # Сам по себе ничего не читает и не пишет: меняет смысл присваиваний в теле
            # функции. Учитывается в `_function`.
            self.globals.update(node.names)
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

        if t == "Delete":                   # del x, a[i], o.attr (0.10.0)
            # `del x` требует, чтобы x был, — чтение; и делает x локальной в функции — запись.
            # Как у `x += ...`. Цели-индексы и атрибуты — как цели присваивания.
            цели = list(node.targets)
            while цели:
                tgt = цели.pop()
                if isinstance(tgt, ast.Name):
                    self.reads.add(tgt.id)
                    self.assigns.add(tgt.id)
                elif isinstance(tgt, (ast.Tuple, ast.List)):
                    цели.extend(tgt.elts)
                else:
                    self.walk(tgt, True, deeper)
            return

        if t == "For":                      # for target in iter: ...
            self.walk(node.iter, False, deeper)
            self.walk(node.target, True, deeper)
            self.walk(node.body, False, deeper)
            if node.orelse:
                self.walk(node.orelse, False, deeper)
            return

        if t == "ExceptHandler":
            self.walk(node.type, False, deeper)
            self.walk(node.target, True, deeper)
            self.walk(node.body, False, deeper)
            return

        if t == "WithItem":                 # with expr as target: цель — запись
            self.walk(node.expr, False, deeper)
            self.walk(node.target, True, deeper)
            return

        if t == "Import":                   # import a.b as c — связывается прозвище или голова
            for полное, прозвище in node.names:
                имя = прозвище if прозвище is not None else полное.split(".", 1)[0]
                if прозвище is not None or имя not in ("math", "tre", "os"):
                    self.assigns.add(имя)
            return

        if t == "ImportFrom":               # from m import a as b — связывается b (или a)
            # Модуль-источник — не имя скрипта, а имя модуля прогона: в чтения не идёт.
            # Есть ли он у прогона, анализ не знает (фасады прогона назовут при `run`) —
            # проверка остаётся исполнению.
            for имя, прозвище in node.names:
                if имя != "*":
                    self.assigns.add(прозвище if прозвище is not None else имя)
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
            self._note_member_call(node)
            for f in node._fields:
                self.walk(getattr(node, f), False, deeper)
            return

        if t == "Attribute":
            # Чтение свойства: `img.width`. Для Typhon++ свойство — тот же член, что и
            # метод, поэтому попадает в тот же набор: политике хоста безразлично, читают
            # свойство или зовут метод, ей важно, ЧТО трогают.
            self._note_member(node)
            for f in node._fields:
                self.walk(getattr(node, f), False, deeper)
            return

        # обычный узел: все дочерние поля — чтения
        for f in node._fields:
            self.walk(getattr(node, f), False, deeper)

    def _function(self, node, level):
        """Объявление подпрограммы: имя, параметры, тело.

        Было: узел обходился как обычный, и для `def g(a): return a + k` во `free` попадали
        `g` и `a` — хосту предлагалось дать имя функции и её параметр. Стало, как у
        TyphonLight: имя функции живёт в `functions`, параметры и присваиваемые в теле без
        `global` — в `locals`, а наружу (в `reads`) идёт только то, что тело берёт извне.

        Семантика та же, что у исполнения (`evaluator._вызвать_функцию`): кадр функции —
        параметры плюс то, что тело присваивает; `global` уводит присваивание наружу; всё
        прочее читается из модуля.
        """
        self.serotonin.stress(len(node.name))
        self.functions[node.name] = len(node.params)
        self.walk(node.defaults, False, level)
        вложенный = _NameWalker(self.serotonin)
        вложенный.walk(node.body, False, level)
        глобальные = вложенный.globals
        self.serotonin.stress(len(node.params))
        for name in node.params:
            self.serotonin.stress(len(name))
        self.serotonin.stress(len(вложенный.assigns))
        локальные = set(node.params) | (вложенный.assigns - глобальные)
        for collector in (node.vararg, node.kwarg):
            if collector is not None:
                self.serotonin.stress(len(collector))
                локальные.add(collector)
        self.serotonin.stress(len(локальные))
        self.locals |= локальные
        self.serotonin.stress(len(вложенный.locals))
        self.locals |= (вложенный.locals - глобальные)
        self.serotonin.stress(len(вложенный.functions))
        self.functions.update(вложенный.functions)
        self.serotonin.stress(len(вложенный.reads))
        self.reads |= (вложенный.reads - локальные)
        self.serotonin.stress(len(вложенный.assigns))
        self.assigns |= (вложенный.assigns & глобальные)
        self.uses_dynamic = self.uses_dynamic or вложенный.uses_dynamic
        self.dynamic_members = self.dynamic_members or вложенный.dynamic_members
        if вложенный._getattr_calls:
            self.serotonin.stress(len(вложенный._getattr_calls))
            if "getattr" in локальные:
                self.dynamic_members = True
            else:
                self._getattr_calls.update(вложенный._getattr_calls)
        for имя, члены in вложенный.member_calls.items():
            self.serotonin.stress(len(члены))
            self.member_calls.setdefault(имя, set()).update(члены)

    def _note_member_call(self, call):
        """`x.метод(...)` — запомнить обращение. Платит вызывающий обход (walk уже списал)."""
        if isinstance(call.func, ast.Attribute):
            self._note_member(call.func)

    def _note_member(self, attr_node):
        """Запомнить `имя.член`, если слева стоит простое имя.

        Слева может стоять что угодно — `f().член`, `x[0].член`. Такие цепочки в набор не
        попадают: назвать объект по имени невозможно, а выдумывать ему обозначение значило
        бы отдать хосту сведения, которых у нас нет. Вместо этого поднимается флаг
        непрозрачности — пусть политика знает, что список неполон.
        """
        основа = attr_node.value
        имя_члена = attr_node.attr
        if not isinstance(имя_члена, str) or not имя_члена:
            return
        if isinstance(основа, ast.Name):
            self.member_calls.setdefault(основа.id, set()).add(имя_члена)
        else:
            self.dynamic_members = True

    def _maybe_dynamic(self, call, level=0):
        """Учесть косвенное чтение членов и вложенные исходники."""
        func = call.func
        if not isinstance(func, ast.Name):
            return
        if func.id == "getattr":
            if (len(call.args) in (2, 3) and not call.keywords
                    and isinstance(call.args[0], ast.Name)
                    and isinstance(call.args[1], ast.Str)):
                имя, член = call.args[0].id, call.args[1].value
                self.serotonin.stress(len(имя))
                self.serotonin.stress(len(член))
                self._getattr_calls.add((имя, член))
            else:
                self.dynamic_members = True
        elif func.id in ("dir", "hasattr"):
            if (func.id == "hasattr" and len(call.args) == 2
                    and isinstance(call.args[0], ast.Name)
                    and isinstance(call.args[1], ast.Str)):
                self.member_calls.setdefault(call.args[0].id, set()).add(call.args[1].value)
            else:
                self.dynamic_members = True
        elif func.id in ("eval", "exec") and (call.args or call.keywords):
            self.serotonin.stress(len(call.args))
            self.serotonin.stress(len(call.keywords))
            if (any(isinstance(arg, ast.Starred) for arg in call.args)
                    or any(isinstance(kw, ast.MappingUnpack) for kw in call.keywords)):
                self.uses_dynamic = True
                return
            arg = call.args[0] if call.args else None
            if isinstance(arg, ast.Str):
                try:
                    sub = parse(self.serotonin, tokenize(self.serotonin, arg.value),
                                allow_del=True)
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
    """Пройти дерево и вернуть
    (reads, assigns, free, uses_dynamic, member_calls, dyn_members, functions, locals).

    Из `free` исключаются, помимо встроенных, имена функций скрипта и их локальные: их
    скрипт объявляет сам.

    `member_calls` — словарь «имя → отсортированный список членов, к которым обращаются».
    Регистрация типов даёт полный список возможностей ДО запуска, поэтому хост может
    сверить одно с другим и не пустить скрипт, который хочет лишнего.

    ⚠ **Анализ ничего не создаёт и не вызывает.** Он читает дерево разбора; ни один
    конструктор фасада, ни один метод не исполняется. Иначе «проверка до запуска» стала бы
    частичным запуском — то есть ровно тем, от чего защищает.
    """
    w = _NameWalker(serotonin)
    w.walk(module, False)
    if w._getattr_calls:
        if "getattr" in w.functions or "getattr" in w.assigns or w.uses_dynamic:
            w.dynamic_members = True
        else:
            for имя, член in w._getattr_calls:
                serotonin.stress(1)
                w.member_calls.setdefault(имя, set()).add(член)
    free = w.reads - w.assigns - _external_names() - set(w.functions) - w.locals
    члены = {имя: sorted(набор) for имя, набор in w.member_calls.items()}
    return (w.reads, w.assigns, free, w.uses_dynamic, члены, w.dynamic_members,
            w.functions, w.locals)


class AnalyzeResult:
    """Итог статического анализа.

      ok            — удалось ли (False при ошибке разбора/выгорании);
      reads         — frozenset имён, читаемых в коде;
      assigns       — frozenset имён, которым присваивают;
      free          — frozenset внешних имён, которые должен дать хост (reads - assigns - встроенные);
      uses_dynamic  — есть ли eval/exec, в который не удалось заглянуть (тогда free НЕПОЛОН);
      member_calls  — словарь «имя → список членов, к которым обращаются»: что скрипт
                      собирается трогать у объектов. Регистрация типов даёт полный список
                      возможностей ДО запуска, поэтому политика хоста может сверить одно с
                      другим и не пустить скрипт, который хочет лишнего;
      dynamic_members — обращение с неназванным объектом, вычисляемым именем члена
                      или неоднозначной привязкой getattr. Тогда member_calls НЕПОЛОН;
      functions     — словарь {имя подпрограммы: число параметров}. Скрипт объявляет их
                      сам, поэтому в `free` они не входят;
      locals        — frozenset имён, локальных для функций (параметры и присваиваемые в
                      теле без `global`). В `free` тоже не входят;
      error         — None при успехе, иначе TyphonError;
      serotonin_remaining — остаток серотонина после анализа."""
    __slots__ = ("ok", "reads", "assigns", "free", "uses_dynamic", "error",
                 "serotonin_remaining", "member_calls", "dynamic_members",
                 "functions", "locals")

    def __init__(self, ok, reads, assigns, free, uses_dynamic, error, serotonin_remaining,
                 member_calls=None, dynamic_members=False, functions=None, locals=None):
        self.ok = ok
        self.reads = frozenset(reads)
        self.assigns = frozenset(assigns)
        self.free = frozenset(free)
        self.uses_dynamic = uses_dynamic
        self.error = error
        self.serotonin_remaining = serotonin_remaining
        self.member_calls = {имя: tuple(члены)
                             for имя, члены in (member_calls or {}).items()}
        self.dynamic_members = dynamic_members
        self.functions = dict(functions) if functions else {}
        self.locals = frozenset(locals or ())

    def __repr__(self):
        if self.ok:
            return ("AnalyzeResult(ok=True, free=%r, reads=%r, assigns=%r, uses_dynamic=%r, "
                    "member_calls=%r, dynamic_members=%r)"
                    % (sorted(self.free), sorted(self.reads), sorted(self.assigns),
                       self.uses_dynamic, {и: list(ч) for и, ч in sorted(self.member_calls.items())},
                       self.dynamic_members))
        return "AnalyzeResult(ok=False, error=%r)" % (self.error,)


# ───────── связь с границей процесса ─────────
# Стату везём как ОБЫЧНОЕ значение-результат (словарь списков + флаг) в существующем конверте результата,
# чтобы не плодить новый формат. Воркер зовёт _analyze_to_runresult, хост разворачивает _runresult_to_analyze.

_STATS_KEYS = ("reads", "assigns", "free", "uses_dynamic", "member_calls", "dynamic_members",
               "functions", "locals")


def _analyze_to_runresult(source, serotonin_amount):
    """Разобрать и проанализировать; вернуть RunResult, где value — словарь со статой (для перевозки)."""
    from .evaluator import RunResult
    serotonin = Serotonin(serotonin_amount)
    try:
        # ⚠ Анализ разбирает с `del` (0.10.0): он не знает параметров запуска, а с флагом по
        # умолчанию включённым скрипт с `del` законен. Выключенный флаг отвергнет его `run`.
        module = parse(serotonin, tokenize(serotonin, source), allow_del=True)
        (reads, assigns, free, dyn, члены, дин_члены,
         функции, локальные) = analyze_names(serotonin, module)
        value = {"reads": sorted(reads), "assigns": sorted(assigns),
                 "free": sorted(free), "uses_dynamic": dyn,
                 # Обращения едут словарём «имя → список членов»: сериализатор такое уже
                 # умеет, нового формата кадра не нужно.
                 "member_calls": {имя: список for имя, список in члены.items()},
                 "dynamic_members": дин_члены,
                 "functions": dict(функции), "locals": sorted(локальные)}
        return RunResult(True, value, serotonin.remaining, None)
    except TyphonError as e:
        return RunResult(False, None, serotonin.remaining, e)
    except Exception:
        clean = TyphonError(ErrorKind.INTERNAL, "internal error", None,
                            debug="внутренняя ошибка анализатора")
        return RunResult(False, None, serotonin.remaining, clean)


def _runresult_to_analyze(rr):
    """Развернуть RunResult (от воркера или из текущего процесса) в AnalyzeResult."""
    if not rr.ok:
        return AnalyzeResult(False, (), (), (), False, rr.error, rr.serotonin_remaining)
    v = rr.value
    # данные недоверенные (пришли через границу): проверяем форму целиком, до последнего
    # элемента вложенного словаря — «почти правильная» форма хуже явно кривой
    if not (isinstance(v, dict) and all(k in v for k in _STATS_KEYS)
            and all(isinstance(v[k], list) for k in ("reads", "assigns", "free", "locals"))
            and isinstance(v["functions"], dict)
            and all(isinstance(к, str) and isinstance(ч, int) and not isinstance(ч, bool)
                    for к, ч in v["functions"].items())
            and isinstance(v["uses_dynamic"], bool)
            and isinstance(v["dynamic_members"], bool)
            and isinstance(v["member_calls"], dict)
            and all(isinstance(к, str) and isinstance(з, list)
                    and all(isinstance(э, str) for э in з)
                    for к, з in v["member_calls"].items())):
        err = TyphonError(ErrorKind.PROTOCOL_VIOLATION, "the analysis result is malformed", None,
                          debug="стата анализа имеет неверную форму")
        return AnalyzeResult(False, (), (), (), False, err, rr.serotonin_remaining)
    return AnalyzeResult(True, v["reads"], v["assigns"], v["free"], v["uses_dynamic"],
                         None, rr.serotonin_remaining,
                         v["member_calls"], v["dynamic_members"],
                         v["functions"], v["locals"])


def _analyze_internal(source, serotonin_amount):
    """Анализ в ТЕКУЩЕМ процессе (без рубежа изоляции). Возвращает AnalyzeResult."""
    return _runresult_to_analyze(_analyze_to_runresult(source, serotonin_amount))
