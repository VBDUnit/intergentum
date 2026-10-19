# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Конверт задачи и результата (слой 8) — что именно лежит в теле кадра.

Тело кадра — это упакованный (DANGER_serialize) граф значений. Здесь — соглашение, КАКОЙ именно граф:

  • задача (хозяин → исполнитель): кортеж (исходник, входные_данные), где входные — словарь или «ничего»;
  • результат (исполнитель → хозяин): кортеж (успех, значение, ошибка), где ошибка — «ничего» или
    кортеж (вид, текст, позиция), а позиция — «ничего» или кортеж (строка, столбец). Остаток серотонина
    едет НЕ здесь, а в заголовке кадра.

Распаковка задачи/результата считает данные недоверенными: любое несоответствие структуре → чистая
ошибка PROTOCOL_VIOLATION. Вид ошибки в результате принимается только из известного набора ErrorKind.
"""

from ..values import DANGER_serialize as S
from ..serotonin import Serotonin
from ..errors import TyphonError, ErrorKind, Position, protocol_violation, burnout
from ..config import SEROTONIN_CAP


# Допустимые виды ошибок — ровно строковые значения ErrorKind (исполнитель не может назвать чужой вид).
_KNOWN_KINDS = frozenset(
    v for k, v in vars(ErrorKind).items() if not k.startswith("_") and isinstance(v, str))


_TASK_MODES = frozenset(("run", "analyze"))


def pack_task(serotonin, source, inputs, mode="run"):
    """Упаковать задачу в тело кадра. Тратит серотонин (как любая упаковка).
    mode — "run" (выполнить) или "analyze" (статический анализ имён)."""
    return S.pack(serotonin, (mode, source, inputs))


def unpack_task(serotonin, body):
    """Распаковать тело кадра в (режим, исходник, входные_данные). Вход недоверенный."""
    obj = S.unpack(serotonin, body)
    if not (isinstance(obj, tuple) and len(obj) == 3):
        raise protocol_violation("кадр задачи — не тройка")
    mode, source, inputs = obj
    if mode not in _TASK_MODES:
        raise protocol_violation("неизвестный режим задачи")
    if not isinstance(source, str):
        raise protocol_violation("исходник задачи — не строка")
    if inputs is not None and not isinstance(inputs, dict):
        raise protocol_violation("входные данные — не словарь и не «ничего»")
    return mode, source, inputs


def _error_to_repr(error):
    if error is None:
        return None
    pos = error.position
    pos_repr = None if pos is None else (pos.line, pos.column)
    # Четвёрка, а не тройка: признак расхождения с Python едет ВМЕСТЕ с ошибкой. Без этого
    # он виден только внутри воркера и бесполезен — хост накапливает опыт агента именно по
    # нему, а разбирать текст сообщения строкой хрупко.
    #
    # ⚠ В кадр едет `message` — PUBLIC-текст. `debug` НЕ кладётся сюда НИКОГДА: он остаётся в
    # процессе воркера, и агенту недоступен физически, а не по обещанию текста. На этом
    # держится всё сокрытие — не на аккуратности перевода. Добавлять `error.debug` в этот
    # кортеж нельзя; тест `test_error_text_agent.DebugНеУезжает` это сторожит.
    return (error.kind, error.message, pos_repr, getattr(error, "mismatch", None))


def pack_result(serotonin, ok, value, error, input_reads=None, output=None):
    """Упаковать результат в тело кадра. Тратит серотонин.

    `output` — то, что скрипт напечатал: список строк в порядке печати. Едет вместе с
    результатом, хотя по ходу работы уже ушёл потоком через stderr. Дублирование намеренное:
    поток видит тот, кто слушает в реальном времени, а `RunResult.output` получает КАЖДЫЙ —
    в том числе тот, кто просто дождался результата."""
    return S.pack(serotonin, (bool(ok), value, _error_to_repr(error), input_reads or {},
                              list(output or ())))


def unpack_result(serotonin, body):
    """Распаковать тело кадра. Вход недоверенный.

    Возвращает (успех, значение, ошибка|None, счётчик чтений входов, вывод)."""
    obj = S.unpack(serotonin, body)
    if not (isinstance(obj, tuple) and len(obj) == 5):
        raise protocol_violation("кадр результата — не пятёрка")
    ok, value, err_repr, input_reads, output = obj
    if not isinstance(ok, bool):
        raise protocol_violation("поле «успех» — не логическое")
    if not isinstance(input_reads, dict):
        raise protocol_violation("счётчик чтений входов — не словарь")
    if not isinstance(output, list):
        raise protocol_violation("вывод скрипта — не список")
    for кусок in output:
        if not isinstance(кусок, str):
            raise protocol_violation("кусок вывода — не строка")
    return ok, value, _repr_to_error(err_repr), input_reads, output


def _repr_to_error(err_repr):
    if err_repr is None:
        return None
    if not (isinstance(err_repr, tuple) and len(err_repr) == 4):
        raise protocol_violation("ошибка в результате — не четвёрка")
    kind, message, pos_repr, mismatch = err_repr
    if not isinstance(kind, str) or kind not in _KNOWN_KINDS:
        raise protocol_violation("неизвестный вид ошибки в результате")
    if not isinstance(message, str):
        raise protocol_violation("текст ошибки — не строка")
    position = None
    if pos_repr is not None:
        if not (isinstance(pos_repr, tuple) and len(pos_repr) == 2):
            raise protocol_violation("позиция ошибки — не пара")
        line, column = pos_repr
        if (isinstance(line, bool) or isinstance(column, bool)
                or not isinstance(line, int) or not isinstance(column, int)):
            raise protocol_violation("строка/столбец позиции — не целые")
        position = Position(line, column)
    # ПЕРИМЕТР: новое поле проверяется так же, как остальные. Кадр приходит из другого
    # процесса и доверия не заслуживает — ни по типу, ни по длине.
    if mismatch is not None:
        if not isinstance(mismatch, str) or not mismatch:
            raise protocol_violation("признак расхождения — не непустая строка")
        if len(mismatch) > 64:
            # Признак короткий по устройству: он ключ, а не текст. Длинный означает либо
            # порчу, либо попытку протащить через него данные.
            raise protocol_violation("признак расхождения длиннее допустимого")
        if kind != ErrorKind.PYTHON_MISMATCH:
            raise protocol_violation("признак расхождения при чужом виде ошибки")
    return TyphonError(kind, message, position, mismatch)


# Готовые тела на случай, когда упаковать настоящий результат в остаток серотонина не вышло (результат
# не влез) либо случился внутренний сбой. Считаются один раз при загрузке на щедром серотонине — это
# постоянные байты, а не работа на запрос. Отдаются с остатком 0 (честно: серотонина не осталось).
BURNOUT_BODY = pack_result(Serotonin(SEROTONIN_CAP), False, None, burnout())
INTERNAL_BODY = pack_result(
    Serotonin(SEROTONIN_CAP), False, None,
    TyphonError(ErrorKind.INTERNAL, "internal error", None,
                debug="внутренняя ошибка исполнителя"))
