# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 7 — матчер-ВМ: интерпретатор байткода регекса с ЯВНЫМ стеком бэктрекинга (не питон-рекурсия) и
серотонином за каждый шаг.

Состояние «потока»: pc (указатель инструкции), sp (позиция в строке), captures (массив захватов,
общий с подпрограммами), reg (регистры — счётчики {n,m} и метки sp для защиты от пустого цикла).
На SPLIT в стек кладётся снимок (альт-pc, sp, копия captures, копия reg, кадр вызова); на провале —
откат: снять снимок и продолжить. Lookaround и атомарные группы — ВЛОЖЕННЫЕ прогоны того же матчера
(свой стек и регистры, общий массив захватов и общее серотонин/счётчики шагов; их вложенность ограничена
глубиной паттерна, которую кап depth_cost держит ниже потолка стека Python). Рекурсия же (CALL/(?R)/
(?N)) — ОТМАТЫВАЕМАЯ и живёт в ТОМ ЖЕ цикле: CALL кладёт кадр возврата в callstack (связный список в
куче, не питон-стек) и переключается в подпрограмму, её MATCH делает RET; точки отката носят кадр,
поэтому откат естественно заходит и выходит из рекурсии. Глубина рекурсии ограничена только серотонином
(depth_cost), а не стеком Python — поэтому переполнения стека быть не может.

МОДЕЛЬ ТОПЛИВА. За каждый шаг: база(инструкция) × tariff(шаг). База: CHAR/JMP/SAVE/… = 1;
SPLIT = 2 (создаёт точку отката — риск); BACKREF = 2 + длина захвата; LOOK/ATOMIC = 1 (вложенный
прогон сам берёт стресс за свои шаги → «LOOK ∝ шагам»). tariff(шаг): ≤100k → 1, ≤500k → 2,
дальше 2+ceil((шаг−500k)/500k) — мягкий общий рост против длинных прогонов. ТОЧЕЧНАЯ надбавка на
ОТКАТАХ: на k-м откате +(1 + k + k//100) → суммарно ≈ B²/2 → число откатов ≲ √(2·серотонин): мера
против катастрофического бэктрекинга (экспонента сжигает серотонин квадратично быстро).
"""

from ..errors import TyphonError, ErrorKind
from ..config import depth_cost
from . import bytecode as bc
import unicodedata

_TIER1 = 100_000
_TIER2 = 500_000
_TIER_STEP = 500_000

# база за инструкцию (работа + риск)
_BASE = {
    bc.CHAR: 1, bc.ANY: 1, bc.CLASS: 1, bc.JMP: 1, bc.SAVE: 1, bc.MATCH: 1,
    bc.ASSERT: 1, bc.ZERO: 1, bc.INC: 1, bc.CMPLT: 1, bc.CMPGE: 1, bc.MARK: 1,
    bc.PROGRESS: 1, bc.COND: 1, bc.LOOK: 1, bc.ATOMIC: 1, bc.SETLAST: 1, bc.CALL: 1,
    bc.SPLIT: 2, bc.BACKREF: 2,
}

_WHITESPACE = " \t\n\r\f\v"

# \h — горизонтальный пробел (как у regex): таб, пробел и юникодные горизонтальные пробелы.
# Выверено по regex: U+0009, U+0020, U+00A0, U+1680, U+2000–U+200A, U+202F, U+205F, U+3000.
_HSPACE = frozenset("\t \xa0\u1680\u202f\u205f\u3000" + "".join(chr(c) for c in range(0x2000, 0x200b)))

# Регистронезависимость (флаг i): правило в точности как у Python re — совпадают, если равны их
# простые/полные фолды (lower/upper/casefold), плюс взаимно эквивалентный класс турецкого I
# {I, i, İ, ı}. Выверено дифференциалом на 1.7 млн пар символов: ноль расхождений с re.I.
_TURKISH_I = frozenset((0x49, 0x69, 0x130, 0x131))

# ASCII-режим (флаг a / re.A): \d\w\s и регистронезависимость работают только по ASCII, не по Юникоду.
_ASCII_DIGITS = frozenset("0123456789")
_ASCII_ALPHA = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_ASCII_WORD = _ASCII_DIGITS | _ASCII_ALPHA | frozenset("_")
_ASCII_SPACE = frozenset(" \t\n\r\f\v")


def _eq_ci(a, b, ascii=False):
    if a == b:
        return True
    if ascii:                                       # ASCII-фолд: только буквы a–z/A–Z, без Юникода
        return a in _ASCII_ALPHA and b in _ASCII_ALPHA and a.lower() == b.lower()
    if a.lower() == b.lower() or a.upper() == b.upper() or a.casefold() == b.casefold():
        return True
    return ord(a) in _TURKISH_I and ord(b) in _TURKISH_I


def _ci_variants(ch, ascii=False):
    """Односимвольные регистровые варианты ch (для проверки попадания в диапазон класса под флагом i)."""
    out = {ch}
    if ascii:                                       # под ASCII — только ASCII-регистр
        if ch in _ASCII_ALPHA:
            out.add(ch.lower())
            out.add(ch.upper())
        return out
    for v in (ch.lower(), ch.upper(), ch.casefold()):
        if len(v) == 1:
            out.add(v)
    return out


# ── Пороги гейтов по величине (в битах): подобраны по типичным объёмам с запасом ──

# Длина захваченной группы в символах. 25 бит ≈ 32 МБ: захват целого документа проходит,
# захват в сотни мегабайт внутри регулярки — уже не разбор, а перекачка.
_ПОРОГ_ЗАХВАТА = 25

# Число слотов в снимке захватов (2 × число групп). 14 бит = 16384 слота (8000 групп).
_ПОРОГ_СНИМКА = 14

# _ПОРОГ_ПОЗИЦИИ — позиция в тексте. Уже был зашит числом 16 прямо в списание;
# вынесен сюда и оставлен как есть (менять формулы цен ТЗ запрещает).
#   16 бит = 65536: позиция дальше — длинный текст, каждый символ которого уже оплачен.
_ПОРОГ_ПОЗИЦИИ = 16

# Счётчик откатов бэктрекинга. 22 бита ≈ 4 млн.
_ПОРОГ_ОТКАТОВ = 22

# Вес инструкции из таблицы _BASE. 10 бит = 1024 — выше любого веса в таблице.
_ПОРОГ_ВЕСА = 10

# Номер шага ВМ (счётчик упорства). 28 бит ≈ 268 млн.
_ПОРОГ_ШАГА = 28


# Снимок не длиннее этого — копия в несколько ячеек, её стоимость покрывает пол шага.
# Шаблон с десятком групп даёт 22 ячейки захватов; дорогими снимки делают сотни и тысячи.
_СНИМОК_ДЁШЕВО = 32


def _плата_за_снимок(serotonin, длина):
    """Копия массива захватов или регистров: работа ∝ длине, а длина задана ШАБЛОНОМ (число групп,
    число счётчиков повторов). Пол, гейт по величине, потом сама длина — до копии.

    Снимки в точках отката живут до отката, то есть это ещё и память: ленивые повторители кладут
    точку на каждом шаге без провалов. Поэтому сверх работы — доплата за память по той же ставке,
    что у списка (три единицы на элемент), иначе память на единицу была бы втрое дешевле, чем у
    `[0] * n`."""
    if длина <= _СНИМОК_ДЁШЕВО:
        # Короткая копия — часть шага, который уже оплачен полом (позиция поиска, инструкция).
        # Без порога каждая стартовая позиция поиска платила втрое больше, чем раньше, за копию
        # из двух ячеек, и честный поиск по большому тексту дорожал без всякой опасности.
        return
    serotonin.stress(1)
    serotonin.stress_magnitude(длина, _ПОРОГ_СНИМКА)
    serotonin.stress(длина)                          # работа копии
    serotonin.stress(длина)                          # доплата за память снимка: вторая единица
    serotonin.stress(длина)                          #   и третья — как у элемента списка


def _tariff(step):
    if step <= _TIER1:
        return 1
    if step <= _TIER2:
        return 2
    return 2 + -(-(step - _TIER2) // _TIER_STEP)     # 2 + ceil((step−500k)/500k)


def _shorthand_match(k, ch, ascii=False):
    if ascii:                                       # ASCII-семантика \d\w\s
        if k == "d":
            return ch in _ASCII_DIGITS
        if k == "D":
            return ch not in _ASCII_DIGITS
        if k == "w":
            return ch in _ASCII_WORD
        if k == "W":
            return ch not in _ASCII_WORD
        if k == "s":
            return ch in _ASCII_SPACE
        if k == "S":
            return ch not in _ASCII_SPACE
        if k == "h":
            return ch in frozenset("\t ")
        return False
    if k == "d":
        return ch.isdigit()
    if k == "D":
        return not ch.isdigit()
    if k == "w":
        return ch.isalnum() or ch == "_"
    if k == "W":
        return not (ch.isalnum() or ch == "_")
    if k == "s":
        return ch in _WHITESPACE
    if k == "S":
        return ch not in _WHITESPACE
    if k == "h":
        return ch in _HSPACE
    return False


def _class_match(serotonin, negated, items, ch, ci=False, ascii=False):
    hit = False
    for item in items:
        serotonin.stress(1)                      # +1 за итерацию: страховка на случай НАШЕГО бага в цикле
        kind = item[0]
        if kind == "ch":
            if (_eq_ci(ch, item[1], ascii) if ci else ch == item[1]):
                hit = True
                break
        elif kind == "range":
            lo, hi = item[1], item[2]
            if lo <= ch <= hi or (ci and any(lo <= v <= hi for v in _ci_variants(ch, ascii))):
                hit = True
                break
        else:  # shorthand (\d\w\s — регистр не при чём, но ASCII-режим важен)
            if kind == "prop":                       # \p{L}/\P{Lu} — общая категория Юникода
                cat = unicodedata.category(ch)
                name, neg = item[1], item[2]
                ok = cat[0] == name if len(name) == 1 else cat == name
                if ok != neg:                        # учесть отрицание самого пункта (\P)
                    hit = True
                    break
            elif _shorthand_match(item[1], ch, ascii):
                hit = True
                break
    return hit != negated


class _Matcher:
    def __init__(self, serotonin, text, endpos=None):
        self.serotonin = serotonin
        self.text = text                            # полная строка (символы до pos видны для ^/\b/look-behind)
        self.n = len(text) if endpos is None else endpos   # ЛОГИЧЕСКИЙ конец: $/\b/потребление/require_end
        self.step = 0
        self.backtracks = 0
        self.captures = None        # массив захватов текущей попытки (ставится перед _exec)
        self.last_index = None      # номер последней ЗАКРЫТОЙ группы (для m.lastindex); откатываемый
        self.search_pos = 0         # позиция, с которой начат поиск (для якоря \G); ставится в search/match

    def _word(self, i, ascii=False):
        if i < 0 or i >= self.n:
            return False
        c = self.text[i]
        return (c in _ASCII_WORD) if ascii else (c.isalnum() or c == "_")

    def _assert(self, kind, sp, multiline=False, ascii=False):
        n, text = self.n, self.text
        if kind == "line_start":
            if multiline:
                return sp == 0 or text[sp - 1] == "\n"      # ^ на любой границе строки
            return sp == 0
        if kind == "line_end":
            if multiline:
                return sp == n or text[sp] == "\n"          # $ перед любым переводом строки
            return sp == n or (sp == n - 1 and text[sp] == "\n")
        if kind == "string_start":
            return sp == 0
        if kind == "string_end":
            return sp == n
        if kind == "word_boundary":
            if self.n == 0:                 # endpos==0: логический конец совпал с началом строки →
                return False                #   у \b границы нет (как в re на пустой строке)
            return self._word(sp - 1, ascii) != self._word(sp, ascii)
        if kind == "not_word_boundary":
            if self.n == 0:                 # то же и для \B: на пустой области он тоже ложен
                return False
            return self._word(sp - 1, ascii) == self._word(sp, ascii)
        if kind == "word_start":            # \m — слева НЕ слово (или начало), справа слово
            return (not self._word(sp - 1, ascii)) and self._word(sp, ascii)
        if kind == "word_end":              # \M — слева слово, справа НЕ слово (или конец)
            return self._word(sp - 1, ascii) and (not self._word(sp, ascii))
        if kind == "search_start":          # \G — позиция, с которой начат поиск (pos)
            return sp == self.search_pos
        return False

    def _do_look(self, instr, sp):
        behind, negate, subprog = instr[1], instr[2], instr[3]
        # снимок и восстановление захватов — до копии; повтор `{n}` над окружением идёт через
        # CMPLT без SPLIT, так что платы снимка SPLIT здесь не будет
        _плата_за_снимок(self.serotonin, len(self.captures))
        snap = tuple(self.captures)
        snap_last = self.last_index
        if behind:
            start = sp - instr[4]                    # фиксированная ширина → начало = sp − width
            matched = start >= 0 and self._exec(subprog, start) is not None
        else:
            matched = self._exec(subprog, sp) is not None
        if negate:
            self.captures[:] = snap                  # отрицательное окружение не сохраняет захваты
            self.last_index = snap_last              #   (и не двигает lastindex)
            return not matched
        if matched:
            return True                              # положительное: захваты и lastindex изнутри живут
        self.captures[:] = snap
        self.last_index = snap_last
        return False

    def _exec(self, program, sp, require_end=False):
        """Прогнать программу от позиции sp. Вернуть конечную sp при MATCH или None при провале.
        require_end (только верхний уровень fullmatch): MATCH засчитывается лишь при sp==конец строки;
        вложенные прогоны (lookaround/atomic) зовут _exec без него."""
        code = program.code
        captures = self.captures                     # общий массив (мутируется на месте)
        _плата_за_снимок(self.serotonin, program.ncounters)   # регистры повторов — до выделения
        reg = [0] * program.ncounters
        stack = []
        callstack = None        # связный список кадров вызова (CALL/RET); None — пусто. Несётся в точках отката
        call_depth = 0          # глубина вложенных CALL (для стресса depth_cost), локальна этому прогону
        pc = 0
        text, n = self.text, self.n

        while True:
            instr = code[pc]
            op = instr[0]
            # Вес инструкции и накрутка за упорство — разные страхи, и раньше
            # они перемножались в одно списание. Оба множителя задаются КОДОМ (таблица
            # весов и счётчик шагов), длинными числами стать не могут — гейт не нужен.
            # Произведение сохранено доплатой, как положено: «списать ширину», потом
            # «списать ширину × (высота − 1)».
            вес = _BASE.get(op, 1)
            self.serotonin.stress_magnitude(вес, _ПОРОГ_ВЕСА)          # гейт на вес
            self.serotonin.stress_magnitude(self.step, _ПОРОГ_ШАГА)    # гейт на номер шага
            self.serotonin.stress(вес)                                 # «списать ширину»
            # безопасно: оба множителя (вес и номер шага) ограничены гейтами выше и оплачены по отдельности
            self.serotonin.stress(вес * (_tariff(self.step) - 1))      # доплата за упорство
            self.step += 1
            ok = True                                # удалось ли продвинуться (иначе откат)

            if op == bc.CHAR:
                ci = len(instr) > 2 and instr[2]
                asc = len(instr) > 3 and instr[3]
                if sp < n and (_eq_ci(text[sp], instr[1], asc) if ci else text[sp] == instr[1]):
                    sp += 1; pc += 1
                else:
                    ok = False
            elif op == bc.ANY:
                dotall = len(instr) > 1 and instr[1]
                if sp < n and (dotall or text[sp] != "\n"):
                    sp += 1; pc += 1
                else:
                    ok = False
            elif op == bc.CLASS:
                ci = len(instr) > 3 and instr[3]
                asc = len(instr) > 4 and instr[4]
                if sp < n and _class_match(self.serotonin, instr[1], instr[2], text[sp], ci, asc):
                    sp += 1; pc += 1
                else:
                    ok = False
            elif op == bc.BACKREF:
                gi = instr[1]
                ci = len(instr) > 2 and instr[2]
                asc = len(instr) > 3 and instr[3]
                s, e = captures[2 * gi], captures[2 * gi + 1]
                # Длина захвата приходит ИЗ ВХОДНОГО ТЕКСТА — гейт обязателен. Длина считается по
                # позициям, срез берётся только после платы.
                длина = (e - s) if (s is not None and e is not None and e > s) else 0
                self.serotonin.stress(1)                                   # пол: плата за сам шаг
                self.serotonin.stress_magnitude(длина, _ПОРОГ_ЗАХВАТА)     # гейт ДО умножения
                self.serotonin.stress_magnitude(self.step, _ПОРОГ_ШАГА)    # гейт на номер шага
                self.serotonin.stress(длина)                               # «списать ширину»
                # безопасно: оба множителя (длина захвата и номер шага) ограничены гейтами выше и оплачены по отдельности
                self.serotonin.stress(длина * (_tariff(self.step) - 1))    # доплата за упорство
                cap = text[s:e] if длина else ""
                seg = text[sp:sp + len(cap)]
                if ci:
                    matched = len(seg) == len(cap) and all(_eq_ci(x, y, asc) for x, y in zip(seg, cap))
                else:
                    matched = seg == cap
                if matched:
                    sp += len(cap); pc += 1
                else:
                    ok = False
            elif op == bc.SAVE:
                captures[instr[1]] = sp; pc += 1
            elif op == bc.JMP:
                pc = instr[1]
            elif op == bc.SPLIT:
                self.serotonin.stress(1)                                   # пол: плата за сам шаг
                self.serotonin.stress_magnitude(len(captures), _ПОРОГ_СНИМКА)
                self.serotonin.stress(len(captures))         # снимок облагается линейно — за размер копии
                _плата_за_снимок(self.serotonin, len(reg))   # и регистры: тоже копия, ∝ числу счётчиков
                stack.append((program, instr[2], sp, tuple(captures), tuple(reg),
                              self.last_index, callstack, call_depth))   # точка отката (с кадром вызова)
                pc = instr[1]
            elif op == bc.MATCH:
                if callstack is None:                 # верхний уровень — общий успех
                    if require_end and sp != n:
                        ok = False                    # не до конца строки — назад искать длиннее
                    else:
                        return sp
                else:                                 # конец подпрограммы → RET к вызывающему
                    ret_prog, ret_pc, ret_reg, cap_snap, last_snap, parent = callstack
                    # кадр возврата может восстанавливаться повторно после отката внутрь вызова —
                    # платим за обе копии на каждом возврате
                    _плата_за_снимок(self.serotonin, len(ret_reg))
                    _плата_за_снимок(self.serotonin, len(cap_snap))
                    program = ret_prog; code = ret_prog.code; pc = ret_pc
                    reg = list(ret_reg)
                    captures[:] = cap_snap            # захваты вызова МЕСТНЫЕ — восстановить (как regex)
                    self.last_index = last_snap
                    callstack = parent
                    call_depth -= 1
            elif op == bc.ASSERT:
                if self._assert(instr[1], sp, len(instr) > 2 and instr[2], len(instr) > 3 and instr[3]):
                    pc += 1
                else:
                    ok = False
            elif op == bc.COND:
                gi = instr[1]
                if captures[2 * gi] is not None and captures[2 * gi + 1] is not None:
                    pc += 1
                else:
                    pc = instr[2]
            elif op == bc.LOOK:
                if self._do_look(instr, sp):
                    pc += 1
                else:
                    ok = False
            elif op == bc.ATOMIC:
                end = self._exec(instr[1], sp)
                if end is not None:
                    sp = end; pc += 1                 # зафиксировать (без отката внутрь)
                else:
                    ok = False
            elif op == bc.ZERO:
                reg[instr[1]] = 0; pc += 1
            elif op == bc.INC:
                reg[instr[1]] += 1; pc += 1
            elif op == bc.CMPLT:
                pc = instr[3] if reg[instr[1]] < instr[2] else pc + 1
            elif op == bc.CMPGE:
                pc = instr[3] if reg[instr[1]] >= instr[2] else pc + 1
            elif op == bc.MARK:
                reg[instr[1]] = sp; pc += 1
            elif op == bc.SETLAST:
                g = instr[1]
                self.last_index = g                          # запомнить последнюю закрытую группу
                s, e = captures[2 * g], captures[2 * g + 1]   # позиционный bit_count-стресс (подстраховка):
                if s is not None and e is not None:           #   большие номера позиций дороже (в норме ~1)
                    # Две позиции — два страха. Ручной расчёт `max(биты−16, 0)`
                    # заменён примитивом: это ровно он и есть, только со своим чеком.
                    self.serotonin.stress_magnitude(s, _ПОРОГ_ПОЗИЦИИ)
                    self.serotonin.stress_magnitude(e, _ПОРОГ_ПОЗИЦИИ)
                pc += 1
            elif op == bc.CALL:
                # вызов подпрограммы по номеру из ОБЩЕГО реестра — ОТМАТЫВАЕМАЯ рекурсия. Кладём кадр
                # возврата в callstack и продолжаем В ТОМ ЖЕ цикле бэктрекинга внутрь подпрограммы; её
                # MATCH сделает RET. Точки отката внутри подпрограммы лежат в общем stack, поэтому откат
                # снаружи естественно заходит ВНУТРЬ рекурсии (подбор длины и т.п.). Серотонин: экспонента
                # за глубину + линейно за снимок захватов кадра; ReDoS выгорает по серотонину.
                sub = program.subprograms[instr[1]]
                call_depth += 1
                self.serotonin.stress(depth_cost(call_depth))
                self.serotonin.stress(1)                                   # пол: плата за сам шаг
                self.serotonin.stress_magnitude(len(captures), _ПОРОГ_СНИМКА)
                self.serotonin.stress(len(captures))
                _плата_за_снимок(self.serotonin, len(reg))            # снимок регистров кадра
                _плата_за_снимок(self.serotonin, sub.ncounters)       # регистры подпрограммы
                callstack = (program, pc + 1, tuple(reg), tuple(captures), self.last_index, callstack)
                program = sub; code = sub.code; pc = 0; reg = [0] * sub.ncounters
            elif op == bc.PROGRESS:
                pc = instr[2] if sp == reg[instr[1]] else pc + 1
            else:
                raise TyphonError(ErrorKind.INTERNAL, "internal error", debug="ВМ: неизвестная инструкция %r" % op)

            if ok:
                continue
            # провал → откат
            if not stack:
                return None
            self.backtracks += 1
            # Откат и его номер — разные страхи. Счётчик задан кодом, но растёт от ВХОДА
            # (злой шаблон крутит откаты), поэтому гейт по величине уместен.
            self.serotonin.stress(1)                                   # сам откат
            self.serotonin.stress_magnitude(self.backtracks, _ПОРОГ_ОТКАТОВ)
            self.serotonin.stress(self.backtracks)                     # величина: номер отката
            # безопасно: частное меньше self.backtracks, который ограничен гейтом и оплачен выше
            self.serotonin.stress(self.backtracks // 100)              # надбавка за упорство
            program, pc, sp, capsnap, regsnap, lastsnap, callstack, call_depth = stack.pop()
            code = program.code                                # программа могла смениться (заход в подпрограмму)
            captures[:] = capsnap                              # восстановить захваты на месте
            reg = list(regsnap)
            self.last_index = lastsnap                         # и последнюю закрытую группу


def search(serotonin, program, text, pos=0, endpos=None):
    """Найти первое совпадение, перебирая стартовые позиции в окне [pos, endpos]. `^` срабатывает на
    РЕАЛЬНОМ начале строки (0), а не на pos; `$`/`\\b`/потребление символов ограничены endpos. Вернуть
    (массив захватов [нач0,кон0,нач1,кон1,…], lastindex) или None."""
    m = _Matcher(serotonin, text, endpos)
    ncap = 2 * (program.ngroups + 1)
    m.search_pos = pos                          # \G цепляется к позиции старта поиска, не к кандидатам
    for start in range(pos, m.n + 1):           # m.n == endpos (логический конец окна)
        serotonin.stress(1)                          # +1 за итерацию: страховка на случай НАШЕГО бага в цикле
        _плата_за_снимок(serotonin, ncap)            # массив захватов на каждую позицию ∝ числу групп
        m.captures = [None] * ncap
        m.last_index = None                     # сброс перед каждой попыткой (вложенные _exec не сбрасывают)
        if m._exec(program, start) is not None:
            return list(m.captures), m.last_index
    return None


def match(serotonin, program, text, pos=0, endpos=None):
    """Совпадение, заякоренное в позиции pos (по умолчанию 0). Вернуть (захваты, lastindex) или None."""
    m = _Matcher(serotonin, text, endpos)
    if pos > m.n:                               # невалидное окно (pos>endpos) → нет совпадения,
        return None                             #   единообразно с search (CPython здесь сам противоречив)
    m.search_pos = pos
    serotonin.stress(1)                          # пол: плата за сам шаг
    _плата_за_снимок(serotonin, 2 * (program.ngroups + 1))
    m.captures = [None] * (2 * (program.ngroups + 1))
    m.last_index = None
    return (list(m.captures), m.last_index) if m._exec(program, pos) is not None else None


def fullmatch(serotonin, program, text, pos=0, endpos=None):
    """Совпадение, занимающее всё окно [pos, endpos] (старт pos, конец = endpos). (захваты, lastindex)|None."""
    m = _Matcher(serotonin, text, endpos)
    if pos > m.n:
        return None
    m.search_pos = pos
    serotonin.stress(1)                          # пол: плата за сам шаг
    _плата_за_снимок(serotonin, 2 * (program.ngroups + 1))
    m.captures = [None] * (2 * (program.ngroups + 1))
    m.last_index = None
    return (list(m.captures), m.last_index) if m._exec(program, pos, require_end=True) is not None else None
