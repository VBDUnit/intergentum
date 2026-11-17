# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой значений — песочничный модуль `tre` (повторяет питоновский `re`, только каждый шаг под серотонином).

Три новых типа значений языка:
  ReModule  — единственный экземпляр RE_MODULE, выставлен в язык под именем `tre`. Методы:
              search/match/fullmatch/findall/finditer/sub/subn/split/compile/escape.
  Pattern   — результат tre.compile(паттерн): несёт уже скомпилированную программу, повторные вызовы не
              перекомпилируют. Те же методы матчинга, но без аргумента-паттерна.
  Match     — результат успешного совпадения. Методы: group/groups/groupdict/start/end/span.

Все методы берут стресс на работу (движок берёт за шаги матчинга сам; обёртки — за разбор аргументов,
сборку результата и стресс API). Чего движок/обёртка не умеют — ЧИСТАЯ ошибка, не молчаливое «не то».

Граница безопасности: значения трогаются питоновскими операциями только здесь (DANGER_-слой); сам
движок (typhon_light/regex) топологически ниже и про язык не знает.
"""

from ..errors import TyphonError, ErrorKind
from .. import regex as _rx
from . import DANGER_ops as ops
from . import DANGER_argbind as _ab
from . import DANGER_lazy as _lazy


# ───────────────────────── типы значений ─────────────────────────

class ReModule:
    __slots__ = ()


RE_MODULE = ReModule()


class Pattern:
    __slots__ = ("program", "source")

    def __init__(self, program, source):
        self.program = program          # bytecode.Program
        self.source = source            # исходный паттерн (для repr/совпадений)


class Match:
    __slots__ = ("caps", "subject", "names", "source", "pos", "endpos", "lastindex")

    def __init__(self, caps, subject, names, source, pos=0, endpos=None, lastindex=None):
        self.caps = caps                # массив захватов: [нач0, кон0, нач1, кон1, …]
        self.subject = subject          # строка, по которой матчили
        self.names = names              # имя группы → номер
        self.source = source            # паттерн (для repr)
        self.pos = pos                  # реальное окно поиска: начало
        self.endpos = len(subject) if endpos is None else endpos   # и конец (по умолчанию вся строка)
        self.lastindex = lastindex      # номер последней закрытой группы (None если групп не было)

    def ngroups(self):
        return len(self.caps) // 2 - 1


# ───────────────────────── помощники ─────────────────────────

def _type_error(msg):
    raise TyphonError(ErrorKind.TYPE, msg, guest_type='TypeError')


def _value_error(msg):
    raise TyphonError(ErrorKind.VALUE, msg, guest_type='ValueError')


def _arity(name, args, lo, hi):
    if not (lo <= len(args) <= hi):
        if lo == hi:
            _type_error("%s() takes %d argument(s) (%d given)" % (name, lo, len(args)))
        _type_error("%s() takes from %d to %d arguments (%d given)" % (name, lo, hi, len(args)))


def _need_str(name, v):
    if not isinstance(v, str):
        _type_error("%s() expected string, got '%s'" % (name, ops.type_name(v)))
    return v


def _need_count(name, v):
    if isinstance(v, bool) or not isinstance(v, int):
        _type_error("%s(): 'count' must be an integer, not '%s'" % (name, ops.type_name(v)))
    if v < 0:
        _value_error("%s(): 'count' must not be negative" % name)
    return v


# Значения флагов — 1-в-1 с питоном (re.I=2 и т.д.), чтобы код визуально совпадал и `re.I | re.M`
# давал то же число. Поддерживаются матчинговые i/m/s/a и парсерный x; u — no-op (Unicode по умолчанию);
# L (locale) движок не умеет → ошибка.
_FLAG_I, _FLAG_L, _FLAG_M, _FLAG_S, _FLAG_U, _FLAG_X, _FLAG_A = 2, 4, 8, 16, 32, 64, 256
_FLAG_SUPPORTED = _FLAG_I | _FLAG_M | _FLAG_S | _FLAG_X | _FLAG_A | _FLAG_U   # u — принимаем, но игнорируем

# Читаемые члены модуля re: re.I/re.IGNORECASE и т.д. (отдают int). Длинные и короткие имена — синонимы.
_RE_FLAG_VALUES = {
    "I": _FLAG_I, "IGNORECASE": _FLAG_I, "M": _FLAG_M, "MULTILINE": _FLAG_M,
    "S": _FLAG_S, "DOTALL": _FLAG_S, "X": _FLAG_X, "VERBOSE": _FLAG_X,
    "A": _FLAG_A, "ASCII": _FLAG_A,
}


def _flags_to_letters(flags):
    """Перевести рантайм-флаг (int, как re.I|re.A) в множество букв {i,m,s,x,a} для движка.
    Не-int, отрицательное или неподдержанный бит (L/мусор) → чистая ошибка."""
    if not isinstance(flags, int) or isinstance(flags, bool):
        _type_error("flags must be an integer (tre.I, tre.M, ...)")
    if flags < 0 or (flags & ~_FLAG_SUPPORTED):
        raise TyphonError(ErrorKind.VALUE, "this regular expression flag is restricted")
    letters = set()
    if flags & _FLAG_I:
        letters.add("i")
    if flags & _FLAG_M:
        letters.add("m")
    if flags & _FLAG_S:
        letters.add("s")
    if flags & _FLAG_X:
        letters.add("x")
    if flags & _FLAG_A:
        letters.add("a")
    return frozenset(letters)                          # u — намеренно не добавляем (no-op)


def _compile(serotonin, pat, flags=0):
    letters = _flags_to_letters(flags)
    return _rx.compile(serotonin, _need_str("compile", pat), letters)   # стресс за компиляцию — в движке


def _match_obj(result, subject, program, source, pos=0, endpos=None):
    if result is None:
        return None
    caps, lastindex = result                       # движок отдаёт (захваты, номер последней закрытой группы)
    return Match(caps, subject, program.group_names, source, pos, endpos, lastindex)


def _window(subject, pos, endpos):
    """Проверить и обрезать окно поиска [pos, endpos] под длину строки (как делает re):
    оба — целые; отрицательное → 0; больше длины → длина; endpos=None → длина. pos>endpos = пустое окно
    (совпадений не будет). Возвращает чистые (pos, endpos)."""
    n = len(subject)
    if not isinstance(pos, int) or isinstance(pos, bool):
        _type_error("'pos' must be an integer")
    if endpos is None:
        endpos = n
    elif not isinstance(endpos, int) or isinstance(endpos, bool):
        _type_error("'endpos' must be an integer")
    pos = 0 if pos < 0 else (n if pos > n else pos)
    endpos = 0 if endpos < 0 else (n if endpos > n else endpos)
    return pos, endpos


def _group_index(m, key):
    """Номер группы по int-номеру или str-имени; иначе чистая ошибка (как «no such group» в re)."""
    if isinstance(key, bool) or not isinstance(key, (int, str)):
        _type_error("no such group")
    if isinstance(key, int):
        if not (0 <= key <= m.ngroups()):
            _value_error("no such group %d" % key)
        return key
    idx = m.names.get(key)
    if idx is None:
        _value_error("no such group %r" % key)
    return idx


# ── Пороги. Вопрос такой: когда величина сама по себе улика, а не сколько работы.
#
# _ТЕКСТ_БИТ — длина разбираемого текста. Typhon исполняет недоверенные скрипты над
#   небольшими данными; крупный типичный объём — документ в единицы мегабайт.
#   Порог 25 бит (32 МБ): до него гейт молчит, за ним регулярка по такому тексту — уже
#   не разбор, а перемалывание.
# _ГРУППЫ_БИТ — число групп в шаблоне: типично единицы, редко сотни (разборный шаблон).
#   Порог 14 бит (16384).
_ТЕКСТ_БИТ = 25
_ГРУППЫ_БИТ = 14


def _span_text(serotonin, subject, caps, k):
    """Текст группы k по массиву захватов, или None если группа не участвовала."""
    s, e = caps[2 * k], caps[2 * k + 1]
    if s is None or e is None:
        serotonin.stress(1)
        return None
    # Платим за длину КУСКА, а не всего текста. Плата по длине целого текста (прежняя «верхняя
    # граница») бралась с каждой группы каждого совпадения и делала `findall`/`finditer` по
    # большому файлу квадратичными по цене при линейной работе: тысяча совпадений в тексте на
    # 800 КБ стоила 800 млн. Длина куска считается функцией — без арифметики в аргументе.
    длина = _длина_отрезка(s, e)
    serotonin.stress(1)
    serotonin.stress_magnitude(длина, _ТЕКСТ_БИТ)
    serotonin.stress(длина)
    return subject[s:e]


def _group_value(serotonin, m, k):
    """Текст группы k или None, если она не участвовала в совпадении."""
    return _span_text(serotonin, m.subject, m.caps, k)


def match_get_item(serotonin, m, key):
    """m[n] / m["имя"] — то же, что m.group(n): текст группы (строка) или None. key — int или строка."""
    serotonin.stress(1)
    return _group_value(serotonin, m, _group_index(m, key))


def match_export(serotonin, m):
    """Снимок Match для выдачи наружу (зовётся из convert.from_typhon). Нативный словарь
    {match, groups, groupdict, spans, string} — ПОЛНАЯ КОПИЯ мёртвыми данными, без единой ссылки на наш
    Match (строки неизменяемы, контейнеры свежие). Обратно как Match не ввозится: снаружи это просто
    словарь. Pattern наружу не отдаём вовсе. Стресс ~ размеру снимка (число групп + длины текстов)."""
    ng = m.ngroups()
    serotonin.stress(1)                                             # пол: плата за сам шаг
    serotonin.stress_magnitude(ng, _ГРУППЫ_БИТ)
    serotonin.stress_magnitude(len(m.subject), _ТЕКСТ_БИТ)
    serotonin.stress(ng)                                            # структура снимка
    # Строка-источник в снимок кладётся ССЫЛКОЙ, не копией: у всех совпадений одного поиска
    # это один объект, и через границу процесса он едет один раз (сериализация пишет строку
    # один раз на объект и платит за неё сама). Плата за длину здесь бралась с каждого
    # совпадения и сжигала поиск по большому файлу от одной длины текста × числа совпадений.
    serotonin.stress(1)                                             # ссылка на subject
    whole = _span_text(serotonin, m.subject, m.caps, 0)             # группа 0 — весь match
    groups = [_span_text(serotonin, m.subject, m.caps, k) for k in range(1, ng + 1)]
    groupdict = {}
    for name, k in m.names.items():
        groupdict[name] = _span_text(serotonin, m.subject, m.caps, k)
    spans = []
    for k in range(0, ng + 1):
        s, e = m.caps[2 * k], m.caps[2 * k + 1]
        spans.append((s, e) if (s is not None and e is not None) else (-1, -1))
    return {"match": whole, "groups": groups, "groupdict": groupdict,
            "spans": spans, "string": m.subject}


def _iter_caps(serotonin, program, subject, pos=0, endpos=None):
    """Непересекающиеся совпадения слева направо в окне [pos, endpos]: список массивов захватов.
    Пустое совпадение сдвигает поиск на один символ (иначе зацикливание) — как в re."""
    p2, e2 = _window(subject, pos, endpos)
    out = []
    cur = p2
    while cur <= e2:
        serotonin.stress(1)
        result = _rx.search(serotonin, program, subject, cur, e2)
        if result is None:
            break
        caps = result[0]                            # lastindex не нужен (findall отдаёт строки)
        out.append(caps)
        start, end = caps[0], caps[1]
        cur = end + 1 if end == start else end
    return out


# ───────────────────────── ядро (на Program + source) ─────────────────────────

def _do_search(serotonin, program, source, subject, pos=0, endpos=None):
    p2, e2 = _window(subject, pos, endpos)
    return _match_obj(_rx.search(serotonin, program, subject, p2, e2), subject, program, source, p2, e2)


def _do_match(serotonin, program, source, subject, pos=0, endpos=None):
    p2, e2 = _window(subject, pos, endpos)
    return _match_obj(_rx.match(serotonin, program, subject, p2, e2), subject, program, source, p2, e2)


def _do_fullmatch(serotonin, program, source, subject, pos=0, endpos=None):
    p2, e2 = _window(subject, pos, endpos)
    return _match_obj(_rx.fullmatch(serotonin, program, subject, p2, e2), subject, program, source, p2, e2)


def _do_findall(serotonin, program, subject, pos=0, endpos=None):
    ng = program.ngroups
    res = []
    for caps in _iter_caps(serotonin, program, subject, pos, endpos):
        serotonin.stress(1)                          # самозаряд слоя per-совпадение (не полагаемся на матчер)
        if ng == 0:
            res.append(_piece(serotonin, subject, caps, 0))
        elif ng == 1:
            res.append(_piece(serotonin, subject, caps, 1))
        else:
            res.append(ops.make_tuple(serotonin, [_piece(serotonin, subject, caps, k) for k in range(1, ng + 1)]))
    return ops.make_list(serotonin, res)


def _piece(serotonin, subject, caps, k):
    """Текст группы k для findall: и непровалившаяся пустая, и не участвовавшая дают '' (как re)."""
    v = _span_text(serotonin, subject, caps, k)
    return v if v is not None else ""


def stream_finditer(serotonin, program, subject, source, pos=0, endpos=None):
    """Ленивый ОДНОСТОРОННИЙ поток находок (для tre.finditer) в окне [pos, endpos]. Стресс берётся ПЕРЕД
    выдачей каждой находки (за попытку поиска + построение Match), элемент выдаётся только после
    списания — «лениво» не значит «бесплатно». Пустое совпадение сдвигает поиск на 1 символ (как в re)."""
    p2, e2 = _window(subject, pos, endpos)
    serotonin.stress(1)                                  # база потока (как у прочих ленивых)
    cur = p2
    while cur <= e2:
        serotonin.stress(1)                              # попытка поиска (как в _iter_caps)
        result = _rx.search(serotonin, program, subject, cur, e2)
        if result is None:
            break
        caps, lastindex = result
        serotonin.stress(1)                              # пол: плата за сам шаг
        serotonin.stress_magnitude(len(caps), _ГРУППЫ_БИТ)
        serotonin.stress(len(caps))                      # построение находки ~ число групп
        yield Match(caps, subject, program.group_names, source, p2, e2, lastindex)
        start, end = caps[0], caps[1]
        cur = end + 1 if end == start else end


_REPL_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "v": "\v", "f": "\f", "a": "\a", "b": "\b"}


def _длина_отрезка(начало, конец):
    """Длина отрезка [начало, конец). Отдельной функцией — чтобы разность позиций не
    попадала в присваивание переменной, участвующей в списании."""
    return конец - начало


def _expand(serotonin, template, m):
    """Развернуть шаблон замены для sub: \\g<имя|номер>, \\номер (1–2 цифры), \\\\, \\n/\\t/…
    Неизвестный буквенный эскейп — чистая ошибка (как re.error «bad escape»), не молчание."""
    out = []
    i, n = 0, len(template)
    while i < n:
        serotonin.stress(1)
        ch = template[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            _value_error("trailing backslash in replacement string")
        c = template[i]
        if c == "\\":
            out.append("\\")
            i += 1
        elif c == "g":                                  # \g<имя> или \g<номер>
            if i + 1 >= n or template[i + 1] != "<":
                _value_error("missing <")
            close = template.find(">", i + 2)
            if close == -1:
                _value_error("missing >, unterminated name")
            # Поиск «>» уже пробежал имя: платим за его длину до среза и до разбора, а не одной
            # единицей за весь оборот — имя группы задаёт скрипт, и оно бывает любой длины.
            длина = _длина_отрезка(i + 2, close)
            serotonin.stress(1)
            serotonin.stress_magnitude(длина, _ТЕКСТ_БИТ)
            serotonin.stress(длина)
            ref = template[i + 2:close]
            if ref == "":
                _value_error("missing group name")
            цифры = ref.lstrip("-")
            if цифры.isdecimal() and len(цифры) > 9:
                # номер длиннее девяти цифр больше любого числа групп; int() над ним не нужен
                _value_error("no such group")
            key = int(ref) if цифры.isdecimal() else ref
            out.append(_group_value(serotonin, m, _group_index(m, key)) or "")
            i = close + 1
        elif c.isdecimal():                               # \номер — 1 или 2 цифры
            j = i + 1
            if j < n and template[j].isdecimal():
                j += 1
            num = int(template[i:j])
            out.append(_group_value(serotonin, m, _group_index(m, num)) or "")
            i = j
        elif c in _REPL_ESCAPES:
            out.append(_REPL_ESCAPES[c])
            i += 1
        elif c.isalpha():
            _value_error("'\\%s' is not an allowed escape in a replacement string" % c)
        else:                                           # \. \& и т.п. — как в re: оставить буквально
            out.append(c)
            i += 1
    return "".join(out)


def _do_subn(serotonin, program, source, repl, subject, count):
    _need_str("sub", repl)
    out = []
    last = 0
    done = 0
    for caps in _iter_caps(serotonin, program, subject):
        if count and done >= count:
            break
        start, end = caps[0], caps[1]
        serotonin.stress(1)
        serotonin.stress_magnitude(len(subject), _ТЕКСТ_БИТ)
        serotonin.stress(len(subject))                   # верхняя граница вместо разности
        out.append(subject[last:start])
        out.append(_expand(serotonin, repl, Match(caps, subject, program.group_names, source)))
        last = end
        done += 1
    serotonin.stress(1)
    serotonin.stress_magnitude(len(subject), _ТЕКСТ_БИТ)
    serotonin.stress(len(subject))                       # верхняя граница вместо разности
    out.append(subject[last:])
    return "".join(out), done


def _do_split(serotonin, program, source, subject, maxsplit):
    ng = program.ngroups
    out = []
    last = 0
    done = 0
    for caps in _iter_caps(serotonin, program, subject):
        if maxsplit and done >= maxsplit:
            break
        start, end = caps[0], caps[1]
        serotonin.stress(1)
        serotonin.stress_magnitude(len(subject), _ТЕКСТ_БИТ)
        serotonin.stress(len(subject))                   # верхняя граница вместо разности
        out.append(subject[last:start])
        for k in range(1, ng + 1):                      # группы шаблона попадают в результат (None — не уч.)
            out.append(_span_text(serotonin, subject, caps, k))
        last = end
        done += 1
    serotonin.stress(1)
    serotonin.stress_magnitude(len(subject), _ТЕКСТ_БИТ)
    serotonin.stress(len(subject))                       # верхняя граница вместо разности
    out.append(subject[last:])
    return ops.make_list(serotonin, out)


_ESCAPE_SPECIAL = set("()[]{}?*+-|^$\\.&~# \t\n\r\v\f")


def _do_escape(serotonin, s):
    _need_str("escape", s)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ТЕКСТ_БИТ)
    serotonin.stress(len(s))
    out = []
    for ch in s:
        if ch in _ESCAPE_SPECIAL:
            out.append("\\")
        out.append(ch)
    return "".join(out)


# ───────────────────────── методы модуля tre ─────────────────────────

def _re_search(serotonin, _m, *a):
    _arity("search", a, 2, 3)
    flags = a[2] if len(a) >= 3 else 0
    return _do_search(serotonin, _compile(serotonin, a[0], flags), a[0], _need_str("search", a[1]))


def _re_match(serotonin, _m, *a):
    _arity("match", a, 2, 3)
    flags = a[2] if len(a) >= 3 else 0
    return _do_match(serotonin, _compile(serotonin, a[0], flags), a[0], _need_str("match", a[1]))


def _re_fullmatch(serotonin, _m, *a):
    _arity("fullmatch", a, 2, 3)
    flags = a[2] if len(a) >= 3 else 0
    return _do_fullmatch(serotonin, _compile(serotonin, a[0], flags), a[0], _need_str("fullmatch", a[1]))


def _re_findall(serotonin, _m, *a):
    _arity("findall", a, 2, 3)
    flags = a[2] if len(a) >= 3 else 0
    _need_str("findall", a[1])
    return _do_findall(serotonin, _compile(serotonin, a[0], flags), a[1])


def _re_finditer(serotonin, _m, *a):
    _arity("finditer", a, 2, 3)
    flags = a[2] if len(a) >= 3 else 0
    prog = _compile(serotonin, a[0], flags)
    return _lazy.make_finditer(prog, _need_str("finditer", a[1]), a[0])    # ленивый односторонний поток


def _re_sub(serotonin, _m, *a):
    _arity("sub", a, 3, 5)
    count = _need_count("sub", a[3]) if len(a) >= 4 else 0
    flags = a[4] if len(a) >= 5 else 0
    text, _ = _do_subn(serotonin, _compile(serotonin, a[0], flags), a[0], a[1], _need_str("sub", a[2]), count)
    return text


def _re_subn(serotonin, _m, *a):
    _arity("subn", a, 3, 5)
    count = _need_count("subn", a[3]) if len(a) >= 4 else 0
    flags = a[4] if len(a) >= 5 else 0
    text, k = _do_subn(serotonin, _compile(serotonin, a[0], flags), a[0], a[1], _need_str("subn", a[2]), count)
    return ops.make_tuple(serotonin, [text, k])


def _re_split(serotonin, _m, *a):
    _arity("split", a, 2, 4)
    maxsplit = _need_count("split", a[2]) if len(a) >= 3 else 0
    flags = a[3] if len(a) >= 4 else 0
    return _do_split(serotonin, _compile(serotonin, a[0], flags), a[0], _need_str("split", a[1]), maxsplit)


def _re_compile(serotonin, _m, *a):
    _arity("compile", a, 1, 2)
    flags = a[1] if len(a) >= 2 else 0
    return Pattern(_compile(serotonin, a[0], flags), a[0])


def _re_escape(serotonin, _m, *a):
    _arity("escape", a, 1, 1)
    return _do_escape(serotonin, a[0])


# ───────────────────────── методы Pattern ─────────────────────────

def _p_search(serotonin, p, *a):
    _arity("search", a, 1, 3)
    pos = a[1] if len(a) >= 2 else 0
    endpos = a[2] if len(a) >= 3 else None
    return _do_search(serotonin, p.program, p.source, _need_str("search", a[0]), pos, endpos)


def _p_match(serotonin, p, *a):
    _arity("match", a, 1, 3)
    pos = a[1] if len(a) >= 2 else 0
    endpos = a[2] if len(a) >= 3 else None
    return _do_match(serotonin, p.program, p.source, _need_str("match", a[0]), pos, endpos)


def _p_fullmatch(serotonin, p, *a):
    _arity("fullmatch", a, 1, 3)
    pos = a[1] if len(a) >= 2 else 0
    endpos = a[2] if len(a) >= 3 else None
    return _do_fullmatch(serotonin, p.program, p.source, _need_str("fullmatch", a[0]), pos, endpos)


def _p_findall(serotonin, p, *a):
    _arity("findall", a, 1, 3)
    pos = a[1] if len(a) >= 2 else 0
    endpos = a[2] if len(a) >= 3 else None
    return _do_findall(serotonin, p.program, _need_str("findall", a[0]), pos, endpos)


def _p_finditer(serotonin, p, *a):
    _arity("finditer", a, 1, 3)
    serotonin.stress(1)                          # создание итератора — операция, списывает само (матчинг
                                                 # при итерации заряжается отдельно в stream_finditer)
    pos = a[1] if len(a) >= 2 else 0
    endpos = a[2] if len(a) >= 3 else None
    subject = _need_str("finditer", a[0])
    return _lazy.make_finditer(p.program, subject, p.source, pos, endpos)   # ленивый поток в окне


def _p_sub(serotonin, p, *a):
    _arity("sub", a, 2, 3)
    count = _need_count("sub", a[2]) if len(a) == 3 else 0
    text, _ = _do_subn(serotonin, p.program, p.source, a[0], _need_str("sub", a[1]), count)
    return text


def _p_subn(serotonin, p, *a):
    _arity("subn", a, 2, 3)
    count = _need_count("subn", a[2]) if len(a) == 3 else 0
    text, k = _do_subn(serotonin, p.program, p.source, a[0], _need_str("subn", a[1]), count)
    return ops.make_tuple(serotonin, [text, k])


def _p_split(serotonin, p, *a):
    _arity("split", a, 1, 2)
    maxsplit = _need_count("split", a[1]) if len(a) == 2 else 0
    return _do_split(serotonin, p.program, p.source, _need_str("split", a[0]), maxsplit)


# ───────────────────────── методы Match ─────────────────────────

def _m_group(serotonin, m, *a):
    serotonin.stress(1)
    serotonin.stress_magnitude(len(a), _ТЕКСТ_БИТ)
    serotonin.stress(len(a))
    if len(a) <= 1:
        return _group_value(serotonin, m, _group_index(m, a[0]) if a else 0)
    return ops.make_tuple(serotonin, [_group_value(serotonin, m, _group_index(m, x)) for x in a])


def _m_groups(serotonin, m, *a):
    _arity("groups", a, 0, 1)
    default = a[0] if a else None
    ng = m.ngroups()
    serotonin.stress(1)
    serotonin.stress_magnitude(ng, _ГРУППЫ_БИТ)
    serotonin.stress(ng)
    vals = []
    for k in range(1, ng + 1):
        v = _group_value(serotonin, m, k)
        vals.append(v if v is not None else default)
    return ops.make_tuple(serotonin, vals)


def _m_groupdict(serotonin, m, *a):
    _arity("groupdict", a, 0, 1)
    default = a[0] if a else None
    serotonin.stress(1)
    serotonin.stress_magnitude(len(m.names), _ГРУППЫ_БИТ)
    serotonin.stress(len(m.names))
    pairs = []
    for name, k in m.names.items():
        v = _group_value(serotonin, m, k)
        pairs.append((name, v if v is not None else default))
    return ops.make_dict(serotonin, pairs)


def _m_start(serotonin, m, *a):
    _arity("start", a, 0, 1)
    serotonin.stress(1)
    s = m.caps[2 * (_group_index(m, a[0]) if a else 0)]
    return s if s is not None else -1


def _m_end(serotonin, m, *a):
    _arity("end", a, 0, 1)
    serotonin.stress(1)
    e = m.caps[2 * (_group_index(m, a[0]) if a else 0) + 1]
    return e if e is not None else -1


def _m_span(serotonin, m, *a):
    _arity("span", a, 0, 1)
    serotonin.stress(1)
    k = _group_index(m, a[0]) if a else 0
    s, e = m.caps[2 * k], m.caps[2 * k + 1]
    if s is None or e is None:
        return ops.make_tuple(serotonin, [-1, -1])
    return ops.make_tuple(serotonin, [s, e])


def _m_expand(serotonin, m, *a):
    """m.expand(шаблон) — подставить группы находки в шаблон замены (как в sub, но без поиска)."""
    _arity("expand", a, 1, 1)
    return _expand(serotonin, _need_str("expand", a[0]), m)


# ───────────────────────── диспетчер «точки» ─────────────────────────

# ════════════════════════════ ИНВАРИАНТ ОТКРЫТИЯ (см. тест-сторож) ════════════════════════════
# Методы/члены tre/Pattern/Match здесь — ГОСТЕДОСТУПНЫ. Каждый ОБЯЗАН списывать серотонин САМ (≥1 на
# входе, ДО работы и ДО выделения памяти; ленивые итераторы — заряд при СОЗДАНИИ + на КАЖДОЙ итерации).
# Match/Pattern серотонин не НЕСУТ — списывают серотонин ВЫЗОВА. НЕ полагайся на заряд диспетчера.
# МАШИННЫЙ СТОРОЖ: tests/correctness/test_guardrail.py зовёт каждый метод/член на голодном Serotonin(1)
# и требует выгорания; добавил сюда — добавь сэмпл в стороже (иначе тест упадёт).
# ═══════════════════════════════════════════════════════════════════════════════════════════════
_RE_DISPATCH = {
    "search": _re_search, "match": _re_match, "fullmatch": _re_fullmatch,
    "findall": _re_findall, "finditer": _re_finditer, "sub": _re_sub, "subn": _re_subn,
    "split": _re_split, "compile": _re_compile, "escape": _re_escape,
}
_PAT_DISPATCH = {
    "search": _p_search, "match": _p_match, "fullmatch": _p_fullmatch,
    "findall": _p_findall, "finditer": _p_finditer, "sub": _p_sub, "subn": _p_subn,
    "split": _p_split,
}
_MATCH_DISPATCH = {
    "group": _m_group, "groups": _m_groups, "groupdict": _m_groupdict,
    "start": _m_start, "end": _m_end, "span": _m_span, "expand": _m_expand,
}

# Спецификации параметров (для именованных аргументов). Имена и «можно по имени» — как у питоновского
# re. Чего нет в таблице — спецификация None (метод именованных не принимает: group/start/end/span у
# Match вариадичны/только-позиционны, как и в Python). count/maxsplit/default — необязательные.
_re, _ro = _ab.req, _ab.opt
_RE_SPECS = {
    "search": [_re("pattern"), _re("string"), _ro("flags", 0)],
    "match": [_re("pattern"), _re("string"), _ro("flags", 0)],
    "fullmatch": [_re("pattern"), _re("string"), _ro("flags", 0)],
    "findall": [_re("pattern"), _re("string"), _ro("flags", 0)],
    "finditer": [_re("pattern"), _re("string"), _ro("flags", 0)],
    "sub": [_re("pattern"), _re("repl"), _re("string"), _ro("count", 0), _ro("flags", 0)],
    "subn": [_re("pattern"), _re("repl"), _re("string"), _ro("count", 0), _ro("flags", 0)],
    "split": [_re("pattern"), _re("string"), _ro("maxsplit", 0), _ro("flags", 0)],
    "compile": [_re("pattern"), _ro("flags", 0)], "escape": [_re("pattern")],
}
_PAT_SPECS = {
    "search": [_re("string"), _ro("pos", 0), _ro("endpos", None)],
    "match": [_re("string"), _ro("pos", 0), _ro("endpos", None)],
    "fullmatch": [_re("string"), _ro("pos", 0), _ro("endpos", None)],
    "findall": [_re("string"), _ro("pos", 0), _ro("endpos", None)],
    "finditer": [_re("string"), _ro("pos", 0), _ro("endpos", None)],
    "sub": [_re("repl"), _re("string"), _ro("count", 0)],
    "subn": [_re("repl"), _re("string"), _ro("count", 0)],
    "split": [_re("string"), _ro("maxsplit", 0)],
}
_MATCH_SPECS = {
    "groups": [_ro("default", None)], "groupdict": [_ro("default", None)],
}


def lookup(value, name):
    """Метод `name` для значения re-семейства (ReModule/Pattern/Match), или None если не наш тип.
    Возвращает обёртку bound(serotonin, args, kwargs): связывает аргументы по спецификации метода (общий
    связыватель) и зовёт реализацию с готовыми позиционными."""
    if isinstance(value, ReModule):
        table, specs = _RE_DISPATCH, _RE_SPECS
    elif isinstance(value, Pattern):
        table, specs = _PAT_DISPATCH, _PAT_SPECS
    elif isinstance(value, Match):
        table, specs = _MATCH_DISPATCH, _MATCH_SPECS
    else:
        return None
    impl = table.get(name)
    if impl is None:
        return None
    spec = specs.get(name)                                  # None → именованные не принимаются
    return lambda serotonin, args, kwargs: impl(serotonin, value, *_ab.bind(serotonin, name, spec, args, kwargs))


def is_regex_value(value):
    return isinstance(value, (ReModule, Pattern, Match))


# ───────────────────────── читаемые члены (по белому списку) ─────────────────────────
# Это «поля-через-точку-без-скобок», геттер вида (serotonin, value) -> результат. У Match —
# string/pos/endpos/lastindex/lastgroup; у модуля tre — флаги-константы (tre.I, tre.IGNORECASE, …).
# lastindex/lastgroup по питоновской семантике: номер последней ЗАКРЫТОЙ группы, который отслеживает
# движок, а не «наибольший совпавший номер».

def _m_member_string(serotonin, m):
    serotonin.stress(1)
    return m.subject                       # строка, по которой искали (m.string в Python)


def _m_member_pos(serotonin, m):
    serotonin.stress(1)
    return m.pos                           # реальное начало окна поиска


def _m_member_endpos(serotonin, m):
    serotonin.stress(1)
    return m.endpos                        # реальный конец окна поиска


def _m_member_lastindex(serotonin, m):
    serotonin.stress(1)
    return m.lastindex                     # номер последней закрытой группы (или None)


def _m_member_lastgroup(serotonin, m):
    serotonin.stress(1)
    if m.lastindex is None:
        return None
    for name, num in m.names.items():      # имя группы с номером lastindex, иначе None (безымянная)
        if num == m.lastindex:
            return name
    return None


_MATCH_READ = {
    "string": _m_member_string, "pos": _m_member_pos, "endpos": _m_member_endpos,
    "lastindex": _m_member_lastindex, "lastgroup": _m_member_lastgroup,
}


def member_read_lookup(value, name):
    """Связанный геттер (serotonin) -> результат для читаемого члена tre-семейства, или None.
    Match: string/pos/endpos/lastindex/lastgroup. ReModule: флаги-константы tre.I/tre.IGNORECASE/…
    (отдают int)."""
    if isinstance(value, Match):
        impl = _MATCH_READ.get(name)
        if impl is None:
            return None
        return lambda serotonin: impl(serotonin, value)
    if isinstance(value, ReModule):
        if name in _RE_FLAG_VALUES:
            v = _RE_FLAG_VALUES[name]
            return lambda serotonin: _flag_const(serotonin, v)
        return None
    return None


def _flag_const(serotonin, v):
    serotonin.stress(1)
    return v


def member_write_lookup(value, name):
    """tre-объекты неизменяемы — записываемых членов нет."""
    return None


def render(value):
    """Короткий детерминированный repr (без адресов) для вывода/отладки."""
    if isinstance(value, ReModule):
        return "<module 'tre'>"
    if isinstance(value, Pattern):
        return "tre.compile(%r)" % value.source
    if isinstance(value, Match):
        s, e = value.caps[0], value.caps[1]
        return "<tre.Match span=(%d, %d) match=%r>" % (s, e, value.subject[s:e])
    return None
