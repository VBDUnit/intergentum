# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Интерпретатор (слой 5): обходит дерево разбора (слой 4) и выполняет программу.

Несущие правила, одинаковые для всех узлов:
  - Значения трогаются ТОЛЬКО через модуль операций (слой 2) — в этом файле нет ни одного
    оператора Python над значениями языка. Это граница безопасности.
  - На каждом узле списывается стресс: линейный (за узел) плюс экспонента по живой глубине
    обхода (`depth_cost`) — та же единственная «крутилка глубины», что у парсера и у
    вложенности значений. Глубина растёт при спуске в подвыражение и падает при возврате,
    поэтому глубокая вложенность исчерпывает серотонин задолго до стены стека Python.
  - Узел, обход которого ещё не реализован, даёт чистую ошибку Typhon, а не сбой Python.

Результат прогона — значение последней инструкции верхнего уровня, если она выражение, иначе
«ничего». Точки входа: `evaluate(serotonin, дерево)` и `run_source(serotonin, исходник)`.
"""

from .lang import ast_nodes as ast
from .values import DANGER_types as types_mod
from .lang.parser import _ЭТО_НЕ_PYTHON
from .lang import tokenize, parse
from .serotonin import Serotonin
from .values import DANGER_ops as ops
from .values.DANGER_argbind import _АРГУМЕНТЫ_БИТ
from .values import DANGER_render as render
from .values import DANGER_convert as convert
from .errors import TyphonError, ErrorKind
from .config import depth_cost
from .values import DANGER_exceptions as exceptions
from . import builtins


# Двуместная операция: строка из дерева → функция модуля операций.
_BINOPS = {
    "+": ops.add, "-": ops.sub, "*": ops.mul,
    "/": ops.truediv, "//": ops.floordiv, "%": ops.mod, "**": ops.power,
    "<<": ops.lshift, ">>": ops.rshift,
    "&": ops.bit_and, "|": ops.bit_or, "^": ops.bit_xor,
}


# Внутренние сигналы управления циклом (НЕ ошибки Typhon): их ловят циклы while/for.
class _Break(Exception):
    pass


class _Continue(Exception):
    pass


# Сигнал завершения программы (exit/quit): циклами НЕ ловится, доходит до run, который отдаёт его
# значение как результат прогона. Это же закрывает идею «return на верхнем уровне».
class _Exit(Exception):
    def __init__(self, value):
        self.value = value


class _Return(Exception):
    """Сигнал `return` из подпрограммы. Ловится ТОЛЬКО вызовом функции.

    Отличается от `_Exit` тем, где перехватывается: `exit()` доходит до `run` и завершает
    весь скрипт даже изнутри функции, а `return` выходит только из текущего вызова. Разницу
    надо проговорить в промпте языка — она неочевидна."""
    def __init__(self, value):
        self.value = value


class _Функция(object):
    """Объявленная подпрограмма. НЕ является значением языка.

    Хранится в отдельной таблице, а не в пространстве имён: имя функции нельзя положить в
    переменную, передать аргументом или вернуть — только вызвать. Держи мы её в `names`,
    `f` без скобок вернуло бы объект, и пришлось бы объяснять, что это за значение."""
    __slots__ = ("имя", "параметры", "тело", "pos", "присваиваемые", "из_вложенного", "default_exprs", "defaults", "node")

    def __init__(self, имя, параметры, тело, pos, из_вложенного=False):
        self.default_exprs = []
        self.defaults = None
        self.node = None
        self.имя = имя
        self.параметры = параметры
        self.тело = тело
        self.pos = pos
        self.присваиваемые = None     # имена, которым тело присваивает; собираются один раз
        # Объявлена кодом из eval/exec: строки её тела считаются от начала вложенного текста,
        # и ошибке в теле строку даёт инструкция скрипта с вызовом.
        self.из_вложенного = из_вложенного


# Имена типов (они и встройки-преобразования, и имена типов для `isinstance`) здесь не
# перечисляются. Единственный источник — `values/DANGER_types.py`, кортеж `ИМЕНА`; на
# исполнении имя разрешается через `types_mod.тип_по_имени(node.id)` в `_name`, поэтому
# список не может разойтись с языком.

# Литералы, написанные по инерции из других языков. В Python пишутся с большой буквы.
# Ключ признака один на все три: для хоста это одно расхождение — «агент пишет литералы
# чужого языка», и дробить его незачем.
_ЛИТЕРАЛ_ЧУЖОГО_ЯЗЫКА = {"null": "None", "true": "True", "false": "False",
                         "nil": "None", "undefined": "None"}

# ⚠ ИМЕНА, КОТОРЫЕ ЕСТЬ В PYTHON, НО НЕТ ЗДЕСЬ: `next`, `vars`, `open`, `ExceptionGroup`.
#
# Берутся ИЗ САМОГО PYTHON (`dir(builtins)`), а не списком руками: список отстал бы от
# версии интерпретатора.
#
# Прежнее решение «не определено, чтобы агент не отличал фильтр от опечатки»
# отменено эталоном, п. 8: каждый питонист знает, что `next` определён. Честный ответ —
# «заблокировано здесь». Настоящая опечатка по-прежнему даёт «not defined».
import builtins as _питон_встройки
_ВСТРОЙКИ_PYTHON = frozenset(dir(_питон_встройки))


# Пол `del` за каждую цель (решение архитектора: у TyphonHeavy 100, у Light 10). Удаление —
# действие, а не чтение: дороже обычного шага, но не настолько, чтобы агент предпочёл `pop`.
_ЦЕНА_DEL = 10

# Длина имени, до которой поиск по таблицам считается частью шага (см. `_плата_за_имя`).
_ИМЯ_ДЁШЕВО = 64


def _имя_не_найдено(имя, позиция):
    """Отказ на имя, которого нет в языке: либо опечатка, либо запрещённая встройка Python.

    Одна точка на оба места (обращение к имени и вызов по имени) — чтобы они не разошлись."""
    if имя in _ВСТРОЙКИ_PYTHON:
        return TyphonError(
            ErrorKind.PYTHON_MISMATCH,
            "`%s` is blocked here. %s" % (имя, _ЭТО_НЕ_PYTHON),
            позиция, mismatch="blocked-builtin")
    return TyphonError(ErrorKind.NAME, "name %r is not defined" % имя, позиция, guest_type="NameError")


# Цена объявления подпрограммы. Лексер и парсер остро реагируют на `def`: это не одна
# инструкция, а целый блок, который надо разобрать и удержать. Порядок ста единиц — по ТЗ.
_ЦЕНА_ОБЪЯВЛЕНИЯ = 100


class Evaluator:
    def __init__(self, serotonin, names=None, input_names=None):
        self.serotonin = serotonin
        self.names = names if names is not None else {}   # пространство имён: имя → значение
                                                          # (входы 5.7 кладутся сюда заранее)
        # Аудит доступа: счётчик чтений ИМЕНИ каждой входной переменной. Все входы заведены на 0,
        # поэтому непрочитанный вход видно в результате как 0. Считаются обращения к имени (см. _name);
        # это не глубина использования данных, а факт обращения. 0 == к данным не прикасались.
        self.input_reads = {n: 0 for n in (input_names or ())}
        self.depth = 0           # живая глубина обхода (для экспоненты стресса)
        # >0, пока исполняется код из eval/exec: его строки считаются от начала вложенной
        # строки, а не скрипта, и номер такой строки автору ничего не скажет — ошибку пометит
        # инструкция скрипта, вызвавшая eval/exec.
        self.вложенный_прогон = 0
        # Таблица подпрограмм. ОДНА на прогон: функции бывают только нулевого уровня, а
        # значит `exec("def f(): ...")` изнутри другой функции кладёт `f` сюда же.
        self.функции = {}
        self._active_exceptions = []
        self._прозвища = {}
        # Пространство имён ГОЛОВНОГО кода. Внутри вызова `self.names` подменяется на
        # локальные кадра, а внешние остаются доступны через это поле — так `_name` может
        # читать наружу без объявлений, как в Python.
        self._внешние = self.names
        # Стек локальных пространств. Пуст — исполняется головной код, и `self.names`
        # работает как раньше. Непуст — вершина это локальные текущего вызова.
        self._кадры = []
        self._id_map = {}        # пер-прогонная карта для id(): тождество объекта → стабильный номер
        self._id_next = 1
        self._handlers = {
            ast.Num: self._num, ast.Str: self._str, ast.Bytes: self._bytes, ast.Const: self._const,
            ast.Name: self._name,
            ast.BinOp: self._binop, ast.UnaryOp: self._unaryop,
            ast.BoolOp: self._boolop, ast.Compare: self._compare,
            ast.IfExp: self._ifexp, ast.NamedExpr: self._namedexpr,
            ast.List: self._list, ast.Tuple: self._tuple, ast.Dict: self._dict,
            ast.Subscript: self._subscript, ast.Attribute: self._attribute,
            ast.Call: self._call,
            ast.ListComp: self._listcomp, ast.DictComp: self._dictcomp,
            ast.Set: self._set, ast.SetComp: self._setcomp,
            ast.FString: self._fstring,
        }
        self._stmt_handlers = {
            ast.ExprStmt: self._exec_expr,
            ast.Assign: self._exec_assign, ast.AugAssign: self._exec_augassign,
            ast.If: self._exec_if, ast.While: self._exec_while, ast.For: self._exec_for,
            ast.Break: self._exec_break, ast.Continue: self._exec_continue, ast.Pass: self._exec_pass,
            ast.Try: self._exec_try, ast.Raise: self._exec_raise, ast.Assert: self._exec_assert,
            ast.Import: self._exec_import, ast.ImportFrom: self._exec_import_from,
            ast.FunctionDef: self._exec_funcdef, ast.Return: self._exec_return,
            ast.Global: self._exec_global, ast.Delete: self._exec_delete,
        }

    # ───────── вход ─────────

    def run(self, module):
        """Выполнить модуль. Результат — значение последней инструкции верхнего уровня, если
        она выражение; иначе «ничего» (None)."""
        result = None
        # Функции собираются ДО исполнения: скрипт «вызов, ниже объявление» обязан работать.
        # Имя разрешается не в момент, когда строка `def` выполнилась, а заранее — это
        # снимает целый класс ошибок «объявил внизу, позвал вверху».
        self._собрать_функции(module.body)
        try:
            for stmt in module.body:
                value = self._exec(stmt)
                result = value if isinstance(stmt, ast.ExprStmt) else None
        except _Exit as e:
            return e.value                       # exit(value) — досрочный результат
        except (_Break, _Continue):
            raise TyphonError(ErrorKind.SYNTAX, "'break' outside loop", None)
        return result

    # ───────── выполнение инструкций ─────────

    def _exec(self, stmt):
        self.serotonin.check_running()
        # стресс и глубина — как у выражений (одна общая «крутилка»). Тело цикла каждый проход
        # выполняется на одной и той же глубине, поэтому цикл линеен, не экспонента.
        self.depth += 1
        try:
            # Два страха — два списания, складывать нельзя.
            # Гейт по величине не нужен: `self.depth` — счётчик рекурсии САМОГО
            # интерпретатора, задан кодом, а не входом; длинным числом стать не может
            # (раньше кончатся и стек, и серотонин).
            self.serotonin.stress(1)                            # пол: плата за сам шаг
            self.serotonin.stress(depth_cost(self.depth))       # экспонента по глубине
            handler = self._stmt_handlers.get(type(stmt))
            if handler is None:
                raise TyphonError(ErrorKind.INTERNAL,
                                  "internal error", stmt.pos, debug="инструкция %s не поддержана" % type(stmt).__name__)
            return handler(stmt)
        except TyphonError as ошибка:
            # Ошибка слоя значений позиции не знает: `len(1, 2)` поднимается глубоко внутри
            # встройки. Позицию даёт самая внутренняя инструкция, через которую ошибка прошла, —
            # дальше наружу она уже с позицией и не перезаписывается. Номер строки встаёт
            # впереди текста, как у ошибок разбора.
            # Выгорание — без строки: место, где кончился запас работы, случайно и уведёт
            # искать не там (общее решение с TyphonHeavy).
            if not self.вложенный_прогон and ошибка.kind != ErrorKind.BURNOUT:
                ошибка.приписать_позицию(stmt.pos)
            raise
        finally:
            self.depth -= 1

    def _собрать_функции(self, тело):
        """Разложить объявления верхнего уровня по таблице до исполнения.

        Только верхний уровень: вложенных функций нет по правилам языка, а `def` внутри `if`
        или цикла исполняется как обычная инструкция — тогда объявление появится в момент,
        когда до него дойдёт исполнение."""
        for stmt in тело:
            if isinstance(stmt, ast.FunctionDef):
                self._объявить(stmt)

    def _объявить(self, stmt):
        self.serotonin.stress(_ЦЕНА_ОБЪЯВЛЕНИЯ)
        self.serotonin.stress(len(stmt.params))
        self.функции[stmt.name] = _Функция(stmt.name, stmt.params, stmt.body, stmt.pos,
                                           из_вложенного=self.вложенный_прогон > 0)
        self.функции[stmt.name].default_exprs = stmt.defaults
        self.функции[stmt.name].node = stmt

    def _exec_funcdef(self, stmt):
        function = self.функции.get(stmt.name)
        if function is None or function.node is not stmt:
            self._объявить(stmt)
            function = self.функции[stmt.name]
        self.serotonin.stress(len(stmt.params))
        values = []
        for expr in stmt.defaults:
            self.serotonin.stress(1)
            values.append(self.eval_node(expr) if expr is not None else None)
        if self.функции.get(stmt.name) is function:
            function.defaults = values
        return None

    def _exec_return(self, stmt):
        if not self._кадры:
            raise TyphonError(ErrorKind.SYNTAX,
                              "'return' outside function. The value of a script is its last expression: write the value on its own line at the end",
                              stmt.pos)
        raise _Return(self.eval_node(stmt.value) if stmt.value is not None else None)

    def _exec_delete(self, stmt):
        """`del цель, …` — слева направо. Каждая цель платит пол `_ЦЕНА_DEL` до работы; сдвиг
        хвоста списка и перестройку словаря оплачивает слой значений."""
        for цель in stmt.targets:
            self._удалить(цель)
        return None

    def _удалить(self, цель):
        self.serotonin.stress(_ЦЕНА_DEL)
        if isinstance(цель, ast.Name):
            self._удалить_имя(цель)
            return
        if isinstance(цель, (ast.Tuple, ast.List)):
            for e in цель.elts:
                self._удалить(e)
            return
        if isinstance(цель, ast.Subscript):
            container = self.eval_node(цель.value)
            index = цель.index
            if isinstance(index, ast.Slice):
                start = self.eval_node(index.lower) if index.lower is not None else None
                stop = self.eval_node(index.upper) if index.upper is not None else None
                step = self.eval_node(index.step) if index.step is not None else None
                ops.del_slice(self.serotonin, container, start, stop, step)
                return
            ops.del_item(self.serotonin, container, self.eval_node(index))
            return
        if isinstance(цель, ast.Attribute):
            from .values.DANGER_member_names import check
            check(цель.attr)
            # Удалять члены значений нельзя ни у одного типа языка — тексты Python.
            obj = self.eval_node(цель.value)
            from .values import DANGER_methods as methods
            есть = (methods.lookup(obj, цель.attr) is not None
                    or methods.member_read_lookup(obj, цель.attr) is not None)
            if есть:
                raise TyphonError(ErrorKind.TYPE, "'%s' object attribute '%s' is read-only"
                                  % (ops.type_name(obj), цель.attr), цель.pos)
            raise TyphonError(ErrorKind.TYPE, "'%s' object has no attribute '%s'"
                              % (ops.type_name(obj), цель.attr), цель.pos)
        raise TyphonError(ErrorKind.SYNTAX, "cannot delete expression", цель.pos)

    def _удалить_имя(self, node):
        имя = node.id
        self._плата_за_имя(имя)
        global_scope = not self._кадры or имя in self._кадры[-1]["глобальные"]
        if global_scope and имя in self._прозвища:
            del self._прозвища[имя]
            return
        if self._кадры:
            кадр = self._кадры[-1]
            if имя in кадр["глобальные"]:
                if имя not in self._внешние:
                    raise TyphonError(ErrorKind.NAME, "name %r is not defined" % имя, node.pos, guest_type="NameError")
                del self._внешние[имя]
                return
            # `del x` делает `x` локальной (как присваивание): внешняя через неё не видна
            if имя not in self.names:
                if имя in self._внешние:
                    # текст общий с TyphonHeavy
                    raise TyphonError(
                        ErrorKind.NAME,
                        "local variable '%s' referenced before assignment; declare 'global %s' "
                        "to delete the outer one" % (имя, имя), node.pos)
                raise TyphonError(
                    ErrorKind.NAME,
                    "cannot access local variable '%s' where it is not associated with a value"
                    % имя, node.pos)
            del self.names[имя]
            return
        if имя not in self.names:
            raise TyphonError(ErrorKind.NAME, "name %r is not defined" % имя, node.pos, guest_type="NameError")
        del self.names[имя]

    def _exec_global(self, stmt):
        if not self._кадры:
            # На верхнем уровне все имена и так внешние — объявление бессмысленно, но
            # безобидно. Молчать нельзя: человек думает, что чего-то добился.
            raise TyphonError(ErrorKind.SYNTAX,
                              "'global' at module level has no effect: every name here is already global. Use it INSIDE a function to write to an outer name", stmt.pos)
        кадр = self._кадры[-1]
        # Число имён в объявлении задано текстом, а исполняется объявление на каждом вызове:
        # платим за список имён каждый раз, а не одну единицу за узел.
        self.serotonin.stress(len(stmt.names))
        for имя in stmt.names:
            self._плата_за_имя(имя)
            if имя in кадр["имена"]:
                # Именно ПРИСВОЕНО, а не «числится присваиваемым»: список локальных
                # собирается заранее по всему телу, и сверка с ним ругалась бы на
                # совершенно правильный `global n` перед `n = 99`.
                raise TyphonError(ErrorKind.SYNTAX,
                                  "name '%s' is assigned to before global declaration: put `global %s` before the first assignment"
                                  % (имя, имя), stmt.pos)
            кадр["глобальные"].add(имя)
            кадр["локальные"].discard(имя)

    def _вызвать_функцию(self, функция, аргументы, pos, kwargs=None):
        """Выполнить тело подпрограммы.

        Глубина НЕ считается отдельно: вход в тело увеличивает ту же `self.depth`, что и
        вложенность выражений, — и это правильно. Рекурсия с тяжёлым телом опаснее рекурсии
        с лёгким, а раздельные счётчики эту разницу скрывали бы: каждый видел бы
        свою половину, а питоновский стек платит за произведение."""
        from .values.DANGER_argbind import bind_function
        vararg = функция.node.vararg
        аргументы, rest = bind_function(
            self.serotonin, функция.имя, функция.параметры, функция.default_exprs,
            функция.defaults, аргументы, kwargs or {}, variadic=vararg is not None)
        self.serotonin.stress(1)                              # пол: плата за сам вызов
        self.serotonin.stress(len(функция.параметры))         # раскладка аргументов по именам
        локальные = dict(zip(функция.параметры, аргументы))
        if vararg is not None:
            self.serotonin.stress(1)
            self.serotonin.stress(len(vararg))
            локальные[vararg] = rest
        # Имена, которым в теле ПРИСВАИВАЮТ, считаются локальными с самого начала — как в
        # Python, где это решает компилятор. Без предварительного сбора рецепт про `global`
        # не сработал бы: `_name` не знал бы, что имя присваивается ниже по телу, и выдал
        # бы обычное «имя не определено» вместо объяснения.
        if функция.присваиваемые is None:
            функция.присваиваемые = frozenset(self._имена_присваиваемые(функция.тело))
        присваиваемые = функция.присваиваемые
        # Множество локальных собирается заново на КАЖДЫЙ вызов, и его размер задан телом, а не
        # работой вызова: функция с тысячами присваиваний и `return` в первой строке иначе
        # копировала бы тысячи имён за копейки на вызов.
        self.serotonin.stress(len(присваиваемые))
        self._кадры.append({"локальные": set(локальные) | присваиваемые,
                            "глобальные": set(),
                            "имена": локальные})
        # Пространство имён подменяется на локальное текущего вызова; внешние читаются
        # через `_name`, который смотрит и туда, и в глобальные.
        сохранённые = self.names
        self.names = локальные
        self.depth += 1
        if функция.из_вложенного:
            self.вложенный_прогон += 1
        try:
            self.serotonin.stress(depth_cost(self.depth))
            результат = None
            for stmt in функция.тело:
                значение = self._exec(stmt)
                # Без `return` значением становится последнее ВЫРАЖЕНИЕ — как у скрипта
                # целиком. Это уже конвенция языка, и функция ей следует.
                результат = значение if isinstance(stmt, ast.ExprStmt) else None
            return результат
        except _Return as e:
            return e.value
        finally:
            if функция.из_вложенного:
                self.вложенный_прогон -= 1
            self.depth -= 1
            self.names = сохранённые
            self._кадры.pop()

    def _имена_присваиваемые(self, тело):
        """Имена, которым в теле присваивают: цели присваиваний (в том числе распаковкой),
        `+=`, цели `for` и моржового оператора. Считается один раз на функцию — тело не
        меняется, а его размер уже оплачен разбором.

        Во вложенные объявления функций не заходим: вложенных объявлений нет, но `exec` может
        положить функцию в общую таблицу, и чужое тело нам не нужно. Переменные включений
        (`for` внутри `[... for x in ...]`) не утекают и локальными не считаются, а морж внутри
        включения пишет в функцию — как в Python."""
        найденные = set()

        def моржи(узел):
            стек = [узел]
            while стек:
                у = стек.pop()
                # Обход платит сам за каждый узел: тело уже оплачено разбором, но слой на это не
                # полагается — `def` в цикле создаёт новую функцию на каждом проходе, и обход
                # без платы повторялся бы на каждой.
                self.serotonin.stress(1)
                if isinstance(у, list):
                    self.serotonin.stress(len(у))
                    стек.extend(у)
                    continue
                if not isinstance(у, ast.Node) or isinstance(у, ast.FunctionDef):
                    continue
                if isinstance(у, ast.NamedExpr) and isinstance(у.target, ast.Name):
                    найденные.add(у.target.id)
                for поле in у._fields:
                    стек.append(getattr(у, поле))

        def обойти(узлы, level=0):
            self.serotonin.stress(depth_cost(level))
            self.serotonin.stress(len(узлы))
            for узел in узлы:
                self.serotonin.stress(1)                      # пол за инструкцию
                if isinstance(узел, ast.FunctionDef):
                    continue
                if isinstance(узел, ast.Assign):
                    for цель in узел.targets:
                        self._collect_target_names(цель, найденные)
                elif isinstance(узел, ast.AugAssign):
                    if isinstance(узел.target, ast.Name):
                        найденные.add(узел.target.id)
                elif isinstance(узел, ast.Delete):
                    # `del x` делает `x` локальной, как присваивание
                    for цель in узел.targets:
                        self._collect_target_names(цель, найденные)
                elif isinstance(узел, ast.For):
                    self._collect_target_names(узел.target, найденные)
                    обойти(узел.body, level + 1)
                elif isinstance(узел, ast.While):
                    обойти(узел.body, level + 1)
                elif isinstance(узел, ast.If):
                    обойти(узел.body, level + 1); обойти(узел.orelse, level + 1)
                elif isinstance(узел, ast.Try):
                    обойти(узел.body, level + 1)
                    обойти(узел.orelse, level + 1)
                    обойти(узел.finalbody, level + 1)
                    for handler in узел.handlers:
                        self.serotonin.stress(1)
                        if handler.target is not None:
                            self._collect_target_names(handler.target, найденные)
                        обойти(handler.body, level + 1)
                моржи([getattr(узел, поле) for поле in узел._fields
                       if поле not in ("body", "orelse", "finalbody", "handlers")])
        обойти(тело)
        return найденные


    def _ordinary(self, error):
        # Только явная классификация источника открывает путь к гостевому коду.
        if error.guest_type is None:
            self.serotonin.mark_terminal(error)
            raise error
        self.serotonin.check_running()
        self.serotonin.stress(1)
        return error


    def _exception_value(self, error):
        self.serotonin.stress(1)
        if error.guest_value is None:
            error.guest_value = exceptions.from_error(self.serotonin, error)
        return error.guest_value


    def _exec_try(self, stmt):
        self.serotonin.stress(1)
        pending = None
        try:
            try:
                self._exec_block(stmt.body)
            except TyphonError as error:
                self._ordinary(error)
                self.serotonin.stress(1)
                self._active_exceptions.append(error)
                try:
                    for handler in stmt.handlers:
                        self.serotonin.stress(1)
                        if handler.type is not None:
                            spec = self.eval_node(handler.type)
                            if not exceptions.matches(self.serotonin, self._exception_value(error), spec):
                                continue
                        if handler.target is not None:
                            self._assign_to(handler.target, self._exception_value(error))
                        try:
                            self._exec_block(handler.body)
                        finally:
                            # Служебная очистка привязки, даже при окончательном останове.
                            if handler.target is not None:
                                scope = (self._внешние if self._кадры and handler.target.id in self._кадры[-1]["глобальные"] else self.names)
                                scope.pop(handler.target.id, None)
                        break
                    else:
                        raise
                finally:
                    self._active_exceptions.pop()
            else:
                self._exec_block(stmt.orelse)
        except TyphonError as error:
            pending = self._ordinary(error)
        except (_Break, _Continue, _Exit, _Return) as control:
            pending = control
        # Хостовые исключения и немаркированные отказы сюда НЕ проходят.
        self.serotonin.check_running()
        active = isinstance(pending, TyphonError)
        if active:
            self.serotonin.stress(1)
            self._active_exceptions.append(pending)
        try:
            self._exec_block(stmt.finalbody)
        finally:
            if active:
                self._active_exceptions.pop()
        if pending is not None:
            raise pending


    def _exec_raise(self, stmt):
        self.serotonin.stress(1)
        if stmt.value is None:
            if not self._active_exceptions:
                raise TyphonError(ErrorKind.VALUE, "No active exception to reraise",
                                  guest_type="RuntimeError")
            # Один транспорт при повторном raise не копит хостовые кадры.
            raise self._active_exceptions[-1].with_traceback(None)
        value = exceptions.normalize(self.serotonin, self.eval_node(stmt.value))
        if stmt.cause is not None:
            cause = self.eval_node(stmt.cause)
            value._cause = (None if cause is None else exceptions.normalize(self.serotonin, cause))
        raise exceptions.to_error(self.serotonin, value)


    def _exec_assert(self, stmt):
        self.serotonin.stress(1)
        if not ops.truthiness(self.serotonin, self.eval_node(stmt.test)):
            args = () if stmt.message is None else (self.eval_node(stmt.message),)
            value = exceptions.create(self.serotonin, exceptions.type_by_name("AssertionError"), args)
            raise exceptions.to_error(self.serotonin, value)


    def _проверить_контекст_импорта(self, pos):
        self.serotonin.stress(1)
        if self._кадры:
            raise TyphonError(ErrorKind.PYTHON_MISMATCH,
                              "import inside a function is blocked, including eval/exec; move it to the top level",
                              pos, mismatch="import-nested")

    def _связать_импорт(self, name, value):
        self._плата_за_имя(name)
        self._прозвища.pop(name, None)
        self.names[name] = value

    def _exec_import(self, node):
        self._проверить_контекст_импорта(node.pos)
        from .values import DANGER_imports as imports
        for name, alias in node.names:
            self.serotonin.stress(1)
            value = imports.module(self.serotonin, name, node.pos)
            self._связать_импорт(alias if alias is not None else name, value)

    def _exec_import_from(self, node):
        self._проверить_контекст_импорта(node.pos)
        from .values import DANGER_imports as imports
        if node.level:
            raise TyphonError(ErrorKind.PYTHON_MISMATCH,
                              "relative imports are blocked; use math or re", node.pos, mismatch="import")
        if node.names and node.names[0][0] == "*":
            raise TyphonError(ErrorKind.PYTHON_MISMATCH,
                              "import * is blocked; import names one by one", node.pos, mismatch="import-star")
        value = imports.module(self.serotonin, node.module, node.pos)
        for name, alias in node.names:
            self.serotonin.stress(1)
            method, member = imports.member(self.serotonin, value, name, node.pos)
            target = alias if alias is not None else name
            self._плата_за_имя(target)
            if method:
                self.names.pop(target, None)
                self._прозвища[target] = (value, name)
            else:
                self._связать_импорт(target, member)

    def _exec_block(self, body):
        for stmt in body:
            self._exec(stmt)

    def _exec_expr(self, stmt):
        return self.eval_node(stmt.value)

    def _exec_pass(self, stmt):
        return None

    def _exec_break(self, stmt):
        raise _Break()

    def _exec_continue(self, stmt):
        raise _Continue()

    def _exec_if(self, stmt):
        if ops.truthiness(self.serotonin, self.eval_node(stmt.test)):
            self._exec_block(stmt.body)
        else:
            self._exec_block(stmt.orelse)         # elif — это вложенный If внутри orelse
        return None

    def _exec_while(self, stmt):
        while ops.truthiness(self.serotonin, self.eval_node(stmt.test)):
            try:
                self._exec_block(stmt.body)
            except _Break:
                break
            except _Continue:
                continue
        return None

    def _exec_for(self, stmt):
        items = ops.iter_stream(self.serotonin, self.eval_node(stmt.iter))  # поток: жадные — снимок, ленивые — поэлементно
        for item in items:
            self._assign_to(stmt.target, item)    # цель — имя или кортеж (распаковка)
            try:
                self._exec_block(stmt.body)
            except _Break:
                break
            except _Continue:
                continue
        return None

    def _exec_assign(self, stmt):
        value = self.eval_node(stmt.value)
        for target in stmt.targets:               # a = b = value
            self._assign_to(target, value)
        return None

    def _exec_augassign(self, stmt):
        base = stmt.op[:-1]                        # "+=" → "+"
        value = self.eval_node(stmt.value)
        target = stmt.target
        if isinstance(target, ast.Name):           # цель вычисляется ОДИН раз
            cur = self._name(target)
            # запись — как у обычного присваивания: внутри функции с `global` идёт наружу
            self._assign_to(target, self._augment(base, cur, value))
            return None
        if isinstance(target, ast.Subscript):
            container = self.eval_node(target.value)
            if isinstance(target.index, ast.Slice):
                raise TyphonError(ErrorKind.TYPE,
                                  "augmented slice assignment is restricted", target.pos)
            key = self.eval_node(target.index)     # индекс — тоже один раз (читаем и пишем по нему)
            cur = ops.get_item(self.serotonin, container, key)
            ops.set_item(self.serotonin, container, key, self._augment(base, cur, value))
            return None
        if isinstance(target, ast.Attribute):
            obj = self.eval_node(target.value)                  # объект вычисляется ОДИН раз
            getter = ops.resolve_member_read(self.serotonin, obj, target.attr)   # нужен и читаемый,
            cur = getter(self.serotonin)
            setter = ops.resolve_member_write(self.serotonin, obj, target.attr)  # и записываемый
            setter(self.serotonin, self._augment(base, cur, value))
            return None
        raise TyphonError(ErrorKind.SYNTAX, "illegal expression for augmented assignment", target.pos)

    def _augment(self, base, cur, value):
        # выбор по СТРОКЕ оператора, не по типу значения; список-vs-нет решается внутри ops
        if base == "+":
            return ops.in_place_add(self.serotonin, cur, value)
        if base == "*":
            return ops.in_place_mul(self.serotonin, cur, value)
        func = _BINOPS.get(base)
        if func is None:
            raise TyphonError(ErrorKind.INTERNAL, "internal error", None, debug="неизвестная составная операция %r" % base)
        return func(self.serotonin, cur, value)

    def _assign_to(self, target, value):
        if isinstance(target, ast.Name):
            self._плата_за_имя(target.id)
            # Внутри функции присваивание создаёт ЛОКАЛЬНУЮ — как в Python. Писать наружу
            # можно только объявив `global`.
            #
            # Аналогия с VB6 здесь НЕ работает: там присваивание внутри процедуры пишет в
            # модульную переменную. Следуем Python, потому что эта семантика у языковых
            # моделей в весах, и удивлять их дороже, чем быть непохожими на VB6.
            if self._кадры:
                кадр = self._кадры[-1]
                if target.id in кадр["глобальные"]:
                    self._прозвища.pop(target.id, None)
                    self._внешние[target.id] = value
                    return
                кадр["локальные"].add(target.id)
            else:
                self._прозвища.pop(target.id, None)
            self.names[target.id] = value
            return
        if isinstance(target, ast.Subscript):
            container = self.eval_node(target.value)
            if isinstance(target.index, ast.Slice):
                raise TyphonError(ErrorKind.TYPE, "slice assignment is restricted", target.pos)
            key = self.eval_node(target.index)
            ops.set_item(self.serotonin, container, key, value)
            return
        if isinstance(target, ast.Attribute):
            obj = self.eval_node(target.value)
            setter = ops.resolve_member_write(self.serotonin, obj, target.attr)   # нет в списке записи → ошибка
            setter(self.serotonin, value)
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            self._unpack(target.elts, value)
            return
        if isinstance(target, ast.Starred):
            raise TyphonError(ErrorKind.SYNTAX,
                              "starred expression is only allowed in tuple/list unpacking", target.pos)
        raise TyphonError(ErrorKind.INTERNAL,
                          "cannot assign to %s" % type(target).__name__, target.pos)

    def _unpack(self, targets, value):
        items = ops.iter_elements(self.serotonin, value)        # снимок элементов
        star_idx = None
        for i, t in enumerate(targets):
            if isinstance(t, ast.Starred):
                if star_idx is not None:
                    raise TyphonError(ErrorKind.SYNTAX,
                                      "multiple starred expressions in assignment", t.pos)
                star_idx = i
        n_targets = len(targets)
        n_items = len(items)
        if star_idx is None:
            if n_items != n_targets:
                raise TyphonError(ErrorKind.VALUE,
                                  # Порядок аргументов в коде — (значений, целей); текст написан
                                  # под него, а не скопирован из Python, где порядок обратный.
                                  "cannot unpack %d values into %d targets" % (n_items, n_targets), None)
            for t, v in zip(targets, items):
                self._assign_to(t, v)
            return
        n_before = star_idx
        n_after = n_targets - star_idx - 1
        if n_items < n_before + n_after:
            raise TyphonError(ErrorKind.VALUE,
                              "not enough values to unpack (got %d, expected at least %d)" % (n_items, n_before + n_after),
                              None)
        for i in range(n_before):
            self._assign_to(targets[i], items[i])
        middle = items[n_before:n_items - n_after]         # середина звёздочке — отдельным списком
        self._assign_to(targets[star_idx].value, ops.make_list(self.serotonin, middle))
        for j in range(n_after):
            self._assign_to(targets[star_idx + 1 + j], items[n_items - n_after + j])

    # ───────── обход с стрессом по глубине ─────────

    def eval_node(self, node):
        self.serotonin.check_running()
        self.depth += 1
        try:
            self.serotonin.stress(1)                            # пол: плата за сам шаг
            self.serotonin.stress(depth_cost(self.depth))       # экспонента по глубине
            handler = self._handlers.get(type(node))
            if handler is None:
                raise TyphonError(ErrorKind.INTERNAL,
                                  "internal error", node.pos, debug="обход узла %s не поддержан"
                                  % type(node).__name__)
            return handler(node)
        finally:
            self.depth -= 1

    # ───────── атомы ─────────

    def _num(self, node):
        return node.value

    def _str(self, node):
        return node.value

    def _bytes(self, node):
        return node.value

    def _fstring(self, node):
        """f-строка: склеиваем литеральные куски и подстановки. Литералы — под стресс по символам;
        подстановки — через наш вывод в текст (format_value/преобразования), а не питоновский."""
        pieces = []
        for part in node.parts:
            # ПОЛ ВЫНЕСЕН НАД УСЛОВИЕМ. Раньше он стоял внутри ветки литерала, и путь через
            # `else` (подстановка) проходил без собственной платы — она делегировалась
            # `_formatted_value`. Слой вооружён сам и не полагается на то, что
            # спишет вызванный; списывать надо ВЕЗДЕ. Оборот цикла — шаг на любом пути.
            self.serotonin.stress(1)                           # пол за оборот: плата за сам шаг
            if isinstance(part, str):                  # литеральный кусок шаблона
                # Длина куска задана ВХОДОМ (текстом программы). Разбор её уже оплатил, но
                # Слой обязан платить сам. Порог 25 бит ≈ 32 МБ: столько
                # текста в ОДНОМ литеральном куске f-строки — уже не программа, а данные,
                # засунутые в исходник.
                self.serotonin.stress_magnitude(len(part), 25)
                self.serotonin.stress(len(part))               # величина
                pieces.append(part)
            else:                                      # FormattedValue
                pieces.append(self._formatted_value(part))
        return "".join(pieces)

    def _formatted_value(self, node):
        """Одно поле f-строки {expr!conv:spec}: вычислить, затем общий финишёр (преобразование +
        указатель) — тот же render.render_field, что и у str.format. Вложенный указатель ({x:{w}})
        здесь уже разобран парсером в под-FString и собирается в строку до финишёра."""
        value = self.eval_node(node.value)
        spec = node.format_spec
        if isinstance(spec, ast.FString):              # вложенный указатель {x:{width}} — мини-шаблон
            spec = self._fstring(spec)                 # вычисляем его поля и собираем строку указателя
        elif spec is None:
            spec = ""
        return render.render_field(self.serotonin, value, node.conversion, spec)

    def _const(self, node):
        return node.value                 # True / False / None

    def _плата_за_имя(self, имя):
        """Поиск имени в таблицах сравнивает строку целиком, если ключ — другой объект с тем же
        текстом (у каждого вхождения имени в исходнике свой объект). Обычное имя короче порога и
        не стоит ничего сверх шага; длинное платит за свою длину на КАЖДОМ обращении — иначе
        имя в мегабайт читалось бы в цикле за единицу."""
        if len(имя) > _ИМЯ_ДЁШЕВО:
            self.serotonin.stress(len(имя))

    def _name(self, node):
        self._плата_за_имя(node.id)
        if node.id in self.names:
            if node.id in self.input_reads:
                self.input_reads[node.id] += 1      # обращение к входной переменной (учёт доступа)
            return self.names[node.id]
        if self._кадры:
            кадр = self._кадры[-1]
            # РЕЦЕПТ. Имя присваивается где-то в теле, значит оно ЛОКАЛЬНОЕ (как решает
            # компилятор Python), а прочитать его пытаются до присваивания. Внешнее с тем
            # же именем при этом существует — и именно это сбивает с толку: кажется, что
            # читается оно.
            #
            # Проверка стоит ДО чтения внешних намеренно. Первая версия читала внешнее
            # раньше, и `n = n + 1` при `n = 0` снаружи тихо возвращала 1 — то есть
            # поведение расходилось с Python МОЛЧА, что хуже честной ошибки.
            if node.id in кадр["локальные"] and node.id not in кадр["глобальные"]:
                подсказка = ""
                if node.id in self._внешние:
                    подсказка = (". If you meant the outer variable, put `global %s` at the start of the function" % node.id)
                raise TyphonError(
                    ErrorKind.NAME,
                    "cannot access local variable '%s' where it is not associated with a value%s" % (node.id, подсказка),
                    node.pos, guest_type="UnboundLocalError")
            # Внешние имена ЧИТАЮТСЯ без объявлений — как в Python.
            if node.id in self._внешние:
                if node.id in self.input_reads:
                    self.input_reads[node.id] += 1
                return self._внешние[node.id]
        # ⚠ ИМЯ СУЩЕСТВУЕТ, НО НЕ ЯВЛЯЕТСЯ ЗНАЧЕНИЕМ.
        #
        # Раньше всё это давало «имя не определено» — то есть отказ УТВЕРЖДАЛ НЕПРАВДУ и был
        # неотличим от отказа на опечатку. Автор читает «не определено», идёт искать опечатку
        # и не находит: `abs` написан верно, он просто не значение.
        #
        # Три случая — три разных ответа, и настоящая опечатка по-прежнему выглядит опечаткой.
        if node.id in self.функции:
            raise TyphonError(
                ErrorKind.PYTHON_MISMATCH,
                "`%s` is a function, not a value: it can only be called. Write `%s(...)`. %s"
                % (node.id, node.id, _ЭТО_НЕ_PYTHON), node.pos, mismatch="func-as-value")
        if node.id in self._прозвища:
            raise TyphonError(ErrorKind.PYTHON_MISMATCH, "function is not a value; call it by name", node.pos, mismatch="func-as-value")
        module = builtins.get_module(node.id)       # модули-пространства (re) доступны без import
        if module is not None:
            return module

        # Имя типа: `list`, `int`, `str`, `dict`. Оно И встройка (преобразование), И имя типа
        # для проверки — рецепт объединённый. Первая версия советовала только «вызови
        # list(...)»: верно для одного смысла и бесполезно для того, зачем имя написали, —
        # а пишут его чаще всего в `isinstance(x, list)`.
        # ⚠ ИМЯ ТИПА — ЗАКОННОЕ ЗНАЧЕНИЕ, а не отказ.
        #
        # Раньше здесь стоял `type-as-value`: `int` в позиции значения отвергался, потому что
        # типы передавались строками. Теперь типы — обычные значения, и `int` это ровно тип,
        # тот же объект, который вернёт `type(5)`.
        #
        # Имя одно на тип и на преобразование, как в Python: `int` — тип, `int("5")` — его же
        # вызов. Разводить их было расхождением, которого пишущий не угадает.
        #
        # `none` и `decimal` сюда тоже попадают: они типы-значения, просто не вызываются
        # (`none(...)` не существует). Прежние отказы, объяснявшие про `None` и
        # `Decimal("1.5")`, переехали в промпт языка — писать `x = none` стало законно, и
        # отказывать больше не в чем, а путаница осталась, и сказать о ней надо.
        # Проверка стоит ДО встроенных: `int` — И тип, И преобразование, и в позиции
        # значения имелся в виду тип. Вызов `int("5")` сюда не попадает вовсе — он идёт
        # через `_call_named`, где имя разбирается отдельно.
        тип = types_mod.тип_по_имени(node.id)
        if тип is not None:
            # Цена обращения к типу — как к строке с его именем, которую он заменил:
            # пол плюс длина имени. Пункт приёмки требует, чтобы тип не оказался ДЕШЕВЛЕ
            # строки; без второго списания выходило на единицу меньше (47 против 48).
            #
            # Считаем по имени, хотя объект уже существует и создавать его не надо:
            # платится обращение, а не создание. Это та же логика, что в `type()`.
            self.serotonin.stress(1)
            self.serotonin.stress(len(node.id))
            return тип

        if builtins.is_builtin(node.id):
            raise TyphonError(
                ErrorKind.PYTHON_MISMATCH,
                "`%s` is a built-in function, not a value: it can only be called, "
                "`%s(...)`. Functions are not values here, so they cannot be passed as "
                "arguments either -- `sorted(x, key=%s)` will not work. %s"
                % (node.id, node.id, node.id, _ЭТО_НЕ_PYTHON),
                node.pos, mismatch="func-as-value")

        # ⚠ ЛИТЕРАЛ ЧУЖОГО ЯЗЫКА: `null`, `true`, `false`.
        #
        # Пишется по инерции из JavaScript, JSON, Java, C#. В Python эти имена не определены
        # — то есть формально это обычная ошибка имени, и первый критерий («верно ли в
        # Python») сказал бы не помечать.
        #
        # Но помечать надо, и по той же причине, что `class A` без двоеточия: дописывать тут
        # нечего, нужное имя ДРУГОЕ. Отказ «имя не определено» верен и бесполезен — автор
        # пойдёт искать, где он забыл объявить `null`.
        #
        # Найдено сверкой двух деревьев: у соседей ключ есть, у нас его не было. Хост копит
        # опыт агента по ключам, и для одной ошибки он получал бы ключ в одном дереве и
        # пустоту в другом.
        замена = _ЛИТЕРАЛ_ЧУЖОГО_ЯЗЫКА.get(node.id)
        if замена is not None:
            raise TyphonError(
                ErrorKind.PYTHON_MISMATCH,
                "name '%s' is not defined: the constant is spelled `%s`"
                % (node.id, замена), node.pos, mismatch="literal-case")

        # Настоящая опечатка: имени нет нигде. Обычная ошибка, не расхождение с Python —
        # такой код неверен и в Python тоже.
        raise _имя_не_найдено(node.id, node.pos)

    @property
    def _глобальные(self):
        """Пространство имён головного кода — то же, что `self.names` вне вызова."""
        return self._внешние

    # ───────── операции ─────────

    def _binop(self, node):
        left = self.eval_node(node.left)
        right = self.eval_node(node.right)
        func = _BINOPS.get(node.op)
        if func is None:
            raise TyphonError(ErrorKind.INTERNAL, "internal error", node.pos, debug="неизвестная операция %r" % node.op)
        return func(self.serotonin, left, right)

    def _unaryop(self, node):
        x = self.eval_node(node.operand)
        if node.op == "-":
            return ops.neg(self.serotonin, x)
        if node.op == "+":
            return ops.pos(self.serotonin, x)
        if node.op == "~":
            return ops.invert(self.serotonin, x)
        if node.op == "not":
            return ops.not_(self.serotonin, x)
        raise TyphonError(ErrorKind.INTERNAL, "internal error", node.pos, debug="неизвестная унарная операция %r" % node.op)

    def _boolop(self, node):
        # and / or с обрывом, ВОЗВРАЩАЮТ операнд (не логическое)
        result = None
        if node.op == "and":
            for v in node.values:
                result = self.eval_node(v)
                if not ops.truthiness(self.serotonin, result):
                    return result          # первый ложный — он и есть результат
            return result                  # все истинны — последний операнд
        else:                              # "or"
            for v in node.values:
                result = self.eval_node(v)
                if ops.truthiness(self.serotonin, result):
                    return result          # первый истинный — он и есть результат
            return result                  # все ложны — последний операнд

    def _compare(self, node):
        # цепочка a < b <= c: каждый операнд считается ОДИН раз, обрыв на первом ложном
        left = self.eval_node(node.left)
        for op, comp_node in zip(node.ops, node.comparators):
            right = self.eval_node(comp_node)
            if not self._cmp(op, left, right):
                return False
            left = right
        return True

    def _cmp(self, op, a, b):
        if op == "<":      return ops.lt(self.serotonin, a, b)
        if op == "<=":     return ops.le(self.serotonin, a, b)
        if op == ">":      return ops.gt(self.serotonin, a, b)
        if op == ">=":     return ops.ge(self.serotonin, a, b)
        if op == "==":     return ops.equal(self.serotonin, a, b)
        if op == "!=":     return ops.not_equal(self.serotonin, a, b)
        if op == "is":     return ops.is_(self.serotonin, a, b)
        if op == "is not": return not ops.is_(self.serotonin, a, b)
        if op == "in":     return ops.contains(self.serotonin, a, b)
        if op == "not in": return not ops.contains(self.serotonin, a, b)
        raise TyphonError(ErrorKind.INTERNAL, "internal error", None, debug="неизвестное сравнение %r" % op)

    def _ifexp(self, node):
        if ops.truthiness(self.serotonin, self.eval_node(node.test)):
            return self.eval_node(node.body)
        return self.eval_node(node.orelse)

    def _namedexpr(self, node):
        # морж target := value ; target — Name. Пишем как обычное присваивание (с учётом
        # `global` внутри функции), возвращаем значение.
        value = self.eval_node(node.value)
        self._assign_to(node.target, value)
        return value

    # ───────── коллекции и доступ ─────────

    def _sequence_elements(self, nodes, *, for_call=False):
        elements = []
        for node in nodes:
            if isinstance(node, ast.Starred):
                self.serotonin.stress(1)
                values = ops.iter_stream(self.serotonin, self.eval_node(node.value))
            else:
                values = (self.eval_node(node),)
            for value in values:
                if for_call:
                    self.serotonin.stress_magnitude(len(elements) + 1, _АРГУМЕНТЫ_БИТ)
                self.serotonin.stress(1)
                elements.append(value)
        return elements

    def _mapping_pairs(self, node):
        self.serotonin.stress(1)
        return ops.unpack_mapping(self.serotonin, self.eval_node(node.value))

    def _list(self, node):
        return ops.make_list(self.serotonin, self._sequence_elements(node.elts))

    def _tuple(self, node):
        return ops.make_tuple(self.serotonin, self._sequence_elements(node.elts))

    def _dict(self, node):
        pairs = []
        for key, value in zip(node.keys, node.values):
            if key is None:
                for pair in self._mapping_pairs(value):
                    self.serotonin.stress(1)
                    pairs.append(pair)
            else:
                self.serotonin.stress(1)
                pairs.append((self.eval_node(key), self.eval_node(value)))
        return ops.make_dict(self.serotonin, pairs)

    def _subscript(self, node):
        container = self.eval_node(node.value)
        index = node.index
        if isinstance(index, ast.Slice):
            start = self.eval_node(index.lower) if index.lower is not None else None
            stop = self.eval_node(index.upper) if index.upper is not None else None
            step = self.eval_node(index.step) if index.step is not None else None
            return ops.get_slice(self.serotonin, container, start, stop, step)
        key = self.eval_node(index)
        return ops.get_item(self.serotonin, container, key)

    def _attribute(self, node):
        value = self.eval_node(node.value)
        return ops.read_member(self.serotonin, value, node.attr)

    # ───────── вызовы ─────────

    def _call_arguments(self, arg_nodes, kw_nodes):
        args = self._sequence_elements(arg_nodes, for_call=True)
        kwargs = {}
        for node in kw_nodes:
            if isinstance(node, ast.MappingUnpack):
                pairs = self._mapping_pairs(node)
            else:
                pairs = ((node.arg, self.eval_node(node.value)),)
            for name, value in pairs:
                self.serotonin.stress(1)
                if not isinstance(name, str):
                    raise TyphonError(ErrorKind.TYPE, "keywords must be strings",
                                      node.pos, guest_type="TypeError")
                self.serotonin.stress(len(name))
                if name in kwargs:
                    raise TyphonError(ErrorKind.TYPE,
                                      "got multiple values for keyword argument %r" % name[:120],
                                      node.pos, guest_type="TypeError")
                self.serotonin.stress_magnitude(len(kwargs) + 1, _АРГУМЕНТЫ_БИТ)
                self.serotonin.stress(1)
                kwargs[name] = value
        return args, kwargs

    def _call(self, node):
        func = node.func
        if isinstance(func, ast.Attribute):
            return self._call_method(func, node.args, node.keywords)
        if isinstance(func, ast.Name):
            return self._call_named(func, node.args, node.keywords)
        # любой другой вызываемый (например, (выражение)(...)) — вычислим и сообщим, что не зовётся
        value = self.eval_node(func)
        raise TyphonError(ErrorKind.TYPE,
                          "'%s' object is not callable" % ops.type_name(value), node.pos)

    def _call_method(self, attr_node, arg_nodes, kw_nodes):
        # x.метод(...) — порядок как в Python: объект, разрешение метода, потом аргументы (позиционные,
        # затем именованные). Связывание имён по спецификации метода прячется в обёртке слоя значений;
        # метод, не принимающий именованных аргументов, отвергнет их там же чистой ошибкой.
        value = self.eval_node(attr_node.value)
        method = ops.resolve_method(self.serotonin, value, attr_node.attr)   # нет метода → чистая ошибка
        args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
        return method(self.serotonin, args, kwargs)         # value уже привязан внутри (см. resolve_method)

    def _call_named(self, name_node, arg_nodes, kw_nodes):
        # имя как функция. Переменная-значение функцией не является; иначе ищем встроенную (слой 6).
        name = name_node.id
        self._плата_за_имя(name)
        # Свои подпрограммы ищем ПЕРВЫМИ: имя функции не живёт в пространстве имён, поэтому
        # переменная с тем же именем её не затеняет и наоборот.
        функция = self.функции.get(name)
        if функция is not None:
            аргументы, kwargs = self._call_arguments(arg_nodes, kw_nodes)
            return self._вызвать_функцию(функция, аргументы, name_node.pos, kwargs)
        if name in self.names or (self._кадры and (name in self._внешние or name in self._кадры[-1]["локальные"])):
            value = self._name(name_node)
            if exceptions.type_name(value) is not None:
                args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
                if kwargs:
                    raise TyphonError(ErrorKind.TYPE, "exception constructors take no keyword arguments", guest_type="TypeError")
                return exceptions.create(self.serotonin, value, args)
            raise TyphonError(ErrorKind.TYPE,
                              "'%s' object is not callable" % ops.type_name(value), name_node.pos, guest_type="TypeError")
        if name in self._прозвища:
            module, member = self._прозвища[name]
            method = ops.resolve_method(self.serotonin, module, member)
            args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
            return method(self.serotonin, args, kwargs)
        exception_type = exceptions.type_by_name(name)
        if exception_type is not None:
            args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
            if kwargs:
                raise TyphonError(ErrorKind.TYPE, "exception constructors take no keyword arguments", guest_type="TypeError")
            return exceptions.create(self.serotonin, exception_type, args)
        if not builtins.is_builtin(name):
            raise _имя_не_найдено(name, name_node.pos)
        args, kwargs = self._call_arguments(arg_nodes, kw_nodes)
        try:
            return builtins.call(self, name, args, kwargs)
        except TyphonError as error:
            if error.kind != ErrorKind.BURNOUT and not self.вложенный_прогон:
                error.приписать_позицию(name_node.pos)
            raise

    # ───────── включения списков и словарей ─────────

    def _listcomp(self, node):
        out = []
        self._run_comprehension(node.generators, lambda: out.append(self.eval_node(node.elt)))
        return ops.make_list(self.serotonin, out)

    def _dictcomp(self, node):
        pairs = []

        def emit():
            k = self.eval_node(node.key)
            v = self.eval_node(node.value)
            pairs.append((k, v))

        self._run_comprehension(node.generators, emit)
        return ops.make_dict(self.serotonin, pairs)

    def _set(self, node):
        elements = self._sequence_elements(node.elements)
        return ops.make_set(self.serotonin, elements)            # дедуп + проверка элементов внутри

    def _setcomp(self, node):
        elements = []
        self._run_comprehension(node.generators, lambda: elements.append(self.eval_node(node.elt)))
        return ops.make_set(self.serotonin, elements)

    def _run_comprehension(self, generators, emit):
        # «запомнить-вернуть» по ВСЕМ именам цели: переменные включения не утекают,
        # области видимости не вводим — точечно восстанавливаем имена целей после генератора.
        names = set()
        for gen in generators:
            self._collect_target_names(gen.target, names)
        saved = {n: self.names[n] for n in names if n in self.names}
        try:
            self._comp_loop(generators, 0, emit)
        finally:
            for n in names:
                if n in saved:
                    self.names[n] = saved[n]
                else:
                    self.names.pop(n, None)

    def _comp_loop(self, generators, i, emit):
        if i == len(generators):
            emit()                                   # все «for» пройдены — выпускаем элемент
            return
        # Каждый следующий «for» включения — уровень вложенности, как вложенный цикл: та же
        # глубина и та же экспонента. Без неё тысяча «for» подряд упиралась в стену стека
        # Python раньше, чем в серотонин.
        self.depth += 1
        try:
            self.serotonin.stress(depth_cost(self.depth))
            gen = generators[i]
            items = ops.iter_stream(self.serotonin, self.eval_node(gen.iter))
            for item in items:
                self._assign_to(gen.target, item)
                keep = True
                for cond in gen.ifs:                     # все if должны быть истинны (с обрывом)
                    if not ops.truthiness(self.serotonin, self.eval_node(cond)):
                        keep = False
                        break
                if keep:
                    self._comp_loop(generators, i + 1, emit)
        finally:
            self.depth -= 1

    def _collect_target_names(self, target, acc):
        self.serotonin.stress(1)                              # пол за узел цели
        if isinstance(target, ast.Name):
            acc.add(target.id)
        elif isinstance(target, ast.Starred):
            self._collect_target_names(target.value, acc)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for t in target.elts:
                self._collect_target_names(t, acc)
        # иные цели (индекс/атрибут) имён не вводят — запоминать нечего


# ───────── удобные точки входа ─────────

def evaluate(serotonin, module, names=None):
    """Выполнить уже разобранный модуль, вернуть результат. `names` — необязательное
    начальное пространство имён (входные данные 5.7, уже импортированные).

    RecursionError перехватываем как страховку: стресс по глубине должен исчерпать
    серотонин задолго до стены стека Python, но если вдруг нет — отдаём чистую ошибку, не сбой."""
    try:
        return Evaluator(serotonin, names).run(module)
    except RecursionError:
        raise TyphonError(ErrorKind.INTERNAL, "maximum nesting depth exceeded", None)


def run_source(serotonin, source):
    """Исходник → токены → дерево → результат. Один серотонин на весь конвейер."""
    return evaluate(serotonin, parse(serotonin, tokenize(serotonin, source)))


# ───────── интерфейс запуска ─────────

class _Вывод(object):
    """Накопитель печати без канала наружу.

    Нужен для внутрипроцессного режима: там некому показывать поток, но собранное всё равно
    отдаётся в результате. Полноценный накопитель с каналом живёт в `pool/output.py` —
    здесь дублируется только интерфейс, чтобы вычислитель не зависел от слоя процессов."""
    __slots__ = ("куски", "символов")

    def __init__(self):
        self.куски = []
        self.символов = 0

    def напечатать(self, текст):
        self.куски.append(текст)
        self.символов += len(текст)

    def собранное(self):
        return list(self.куски)


class RunResult:
    """Конверт результата запуска. Поля:
      ok              — успешно ли (логическое);
      value           — значение программы (последнее выражение верхнего уровня, иначе
                        «ничего»); при ошибке — «ничего»;
      serotonin_remaining  — остаток серотонина (потрачено = стартовый серотонин − остаток); отдаётся и при
                        ошибке;
      error           — None при успехе, иначе наш структурный TyphonError (вид/текст/позиция).
                        Сырая питоновская диагностика наружу не уходит никогда;
      input_reads     — словарь {имя входной переменной: сколько раз код её прочитал}. Каждый вход
                        присутствует (непрочитанный — со значением 0). 0 == код к этим данным НЕ
                        обращался (твёрдая гарантия: к значению входа нельзя добраться, не прочитав
                        его имя). Заполняется и при ошибке — учётом до точки сбоя. Аварийные исходы
                        границы процесса (крах/таймаут/протокол) дают пустой словарь."""
    __slots__ = ("ok", "value", "serotonin_remaining", "error", "input_reads", "output")

    def __init__(self, ok, value, serotonin_remaining, error, input_reads=None, output=None):
        self.ok = ok
        self.value = value
        self.serotonin_remaining = serotonin_remaining
        self.error = error
        self.input_reads = input_reads if input_reads is not None else {}
        # Всё, что скрипт напечатал: список кусков в порядке печати. Отдаётся и при ОШИБКЕ —
        # именно тогда он нужнее всего: печать до точки сбоя показывает, где сломалось.
        self.output = output if output is not None else []

    def __repr__(self):
        if self.ok:
            return "RunResult(ok=True, value=%r, serotonin_remaining=%d, input_reads=%r)" % (
                self.value, self.serotonin_remaining, self.input_reads)
        return "RunResult(ok=False, error=%r, serotonin_remaining=%d, input_reads=%r)" % (
            self.error, self.serotonin_remaining, self.input_reads)


def __run_internal(source, serotonin, inputs=None, output_sink=None):
    """Внутрипроцессное ядро запуска: исходник + серотонин (+ входы) → конверт результата.

    Это БЫВШИЙ публичный `run`. Теперь он внутренний: публичная точка входа (typhon_light.run) по умолчанию
    гоняет код в ОТДЕЛЬНОМ процессе через пул, а этим ядром пользуется либо процесс-исполнитель, либо
    публичный run с флагом DANGER_run_in_current_process=True (текущий процесс, без рубежа изоляции).

    Шаги: завести серотонин; импортировать входы (проверка типов, клонирование изменяемого в
    наши собственные значения, стресс за структуру и за содержимое скаляров; ни одна ссылка на
    наружный изменяемый объект внутрь не попадает); разобрать и выполнить; вернуть конверт.

    Граница ошибок: наша ошибка → структурно в `error`; ЛЮБАЯ непредвиденная питоновская
    ошибка → свежая INTERNAL-ошибка Typhon (сырое исключение наружу не уходит). Остаток серотонина
    отдаётся всегда, в т.ч. при ошибке. Результат пересобирается в нативные питоновские
    типы с сохранением ссылочной топологии (from_typhon — зеркало входа: общее остаётся общим, циклы
    конечны) и отдаётся с стрессом за обход (плата за выдачу теперь есть — выдача
    делает реальную работу, аллокацию нативных копий)."""
    serotonin = Serotonin(serotonin)
    # Эвалюатор строим сразу (до разбора), чтобы счётчик чтений входов был доступен даже если код упадёт.
    ev = Evaluator(serotonin, None, set(inputs) if inputs else None)
    # Накопитель печати. Канал наружу подставляет воркер; без него (внутрипроцессный режим)
    # печать копится, но никуда не течёт — там некому её показывать.
    ev.вывод = output_sink if output_sink is not None else _Вывод()
    try:
        if inputs is not None:
            memo = {}                                  # ОДНА память тождеств на все входы: общий объект,
            for name, value in inputs.items():         # пришедший в нескольких входах, остаётся общим (как и на выходе)
                ev.names[name] = convert.to_typhon(serotonin, value, memo=memo)   # проверка + клон + стресс
        module = parse(serotonin, tokenize(serotonin, source))
        value = ev.run(module)
        value = convert.from_typhon(serotonin, value)       # выдача наружу: пересборка в нативное + плата
        return RunResult(True, value, serotonin.remaining, None, ev.input_reads,
                         ev.вывод.собранное())
    except RecursionError:
        # страховка: стресс по глубине должен исчерпать серотонин раньше стены стека Python
        clean = TyphonError(ErrorKind.INTERNAL, "maximum nesting depth exceeded", None)
        return RunResult(False, None, serotonin.remaining, clean, ev.input_reads,
                         ev.вывод.собранное())
    except TyphonError as e:
        e.guest_value = None
        return RunResult(False, None, serotonin.remaining, e, ev.input_reads,
                         ev.вывод.собранное())
    except Exception as сбой:
        # непредвиденная питоновская ошибка не должна утечь наружу — отдаём чистую нашу
        #
        # ⚠ Public огрубляет правду до «internal error», поэтому правда обязана жить в debug
        # (эталон, п. 6). Первая версия отдавала «internal error» в обоих полях — и
        # отладка теряла всё: какой класс, какой текст. Debug в кадр не едет, агенту не виден.
        clean = TyphonError(ErrorKind.INTERNAL, "internal error", None,
                            debug="%s: %s" % (type(сбой).__name__, сбой))
        return RunResult(False, None, serotonin.remaining, clean, ev.input_reads,
                         ev.вывод.собранное())
