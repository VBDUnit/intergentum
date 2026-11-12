# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Конверт задачи и результата (слой 8) — что именно лежит в теле кадра.

Тело кадра — это упакованный (DANGER_serialize) граф значений. Здесь — соглашение, КАКОЙ именно граф:

  • задача (хозяин → исполнитель): пятёрка (режим, исходник, входные_данные, инструкции_создать,
    параметры), где режим — "run", "analyze" или "catalog", входные — словарь или «ничего»;
  • результат (исполнитель → хозяин): семёрка (успех, значение, ошибка, счётчик чтений входов,
    записи trace, тронутые файлы, вывод), где ошибка — «ничего» или четвёрка (вид, текст, позиция,
    признак расхождения с Python), а позиция — «ничего» или пара (строка, столбец). Остаток
    серотонина едет НЕ здесь, а в заголовке кадра.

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


# ⚠ Третий режим — «catalog»: узнать имена и описания пакетов, НЕ исполняя фасады у хозяина.
#
# Имя пакета и его описание живут ВНУТРИ файла фасада (`Facade(name=..., description=...)`),
# и узнать их можно только выполнив файл. А выполнять фасады в процессе, который их
# запрашивает, нельзя: за фасадом стоит настоящая библиотека, бывает и бинарь — ровно то, от
# чего вся конструкция с воркерами и защищает.
#
# Манифест рядом с файлом отвергнут: это второй источник правды о том же самом, и он
# разъедется с фасадом.
_TASK_MODES = frozenset(("run", "analyze", "catalog"))


def pack_task(serotonin, source, inputs, mode="run", creates=None, options=None):
    """Упаковать задачу в тело кадра. Тратит серотонин (как любая упаковка).

    `mode` — "run" (выполнить) или "analyze" (статический анализ имён).

    `creates` — список инструкций создать: пары `(имя_типа, псевдоним)` и больше ничего.
    **Живой объект по трубе не поедет**: у воркера другая память, класс там не существует,
    а по каналу идут байты. Поэтому едет не объект, а указание его создать — воркер
    подставит свой `Milieu` и создаст экземпляр у себя.

    `options` — параметры прогона: множитель гормонов, потолок кортизола, путь к модулю
    фасадов. Словарь строк и чисел, ничего сложнее.
    """
    return S.pack(serotonin, (mode, source, inputs, creates or [], options or {}))


def unpack_task(serotonin, body):
    """Распаковать тело кадра в (режим, исходник, входы, инструкции_создать, параметры).

    **Вход недоверенный, и это не формальность**: кадр приходит по каналу, а канал — часть
    периметра. Проверяется структура целиком, до последнего элемента; всё, что не совпало,
    даёт PROTOCOL_VIOLATION, а не попытку разобраться.
    """
    obj = S.unpack(serotonin, body)
    if not (isinstance(obj, tuple) and len(obj) == 5):
        raise protocol_violation("кадр задачи — не пятёрка")
    mode, source, inputs, creates, options = obj
    if mode not in _TASK_MODES:
        raise protocol_violation("неизвестный режим задачи")
    if not isinstance(source, str):
        raise protocol_violation("исходник задачи — не строка")
    if inputs is not None and not isinstance(inputs, dict):
        raise protocol_violation("входные данные — не словарь и не «ничего»")
    _проверить_создания(creates)
    _проверить_параметры(options)
    return mode, source, inputs, creates, options


# Параметры прогона — закрытый набор. Неизвестный ключ отвергается, а не игнорируется:
# молча проглоченный параметр означал бы, что хозяин думает, будто настроил прогон, а тот
# идёт с умолчаниями. Тихое расхождение ожидания с фактом — худший вид отказа.
_ИЗВЕСТНЫЕ_ПАРАМЕТРЫ = frozenset(("multiplier", "cortisol_cap", "facade_module",
                                  "core_module", "fs_rules", "fs_base",
                                  "link_mode", "link_exceptions", "script_files",
                                  "allow_del"))

# Режимы ссылок — те же, что принимает хозяин (`run_params.РЕЖИМЫ_ССЫЛОК`).
_РЕЖИМЫ_ССЫЛОК = frozenset(("deny", "deny_except", "allow"))

# Потолок на число папок-исключений для ссылок. Типичный список — папки шрифтов ОС,
# одна-три. Тяжёлый-но-честный — десяток (шрифты пользователя, приложений). Сотня — уже не
# исключения, а попытка снять запрет ссылок целиком перечислением.
_МАКСИМУМ_ИСКЛЮЧЕНИЙ = 128


def _проверить_создания(creates):
    """Инструкции создать: список пар строк, и ничего кроме."""
    if not isinstance(creates, (list, tuple)):
        raise protocol_violation("инструкции создания — не список")
    for пара in creates:
        if not (isinstance(пара, (list, tuple)) and len(пара) == 2):
            raise protocol_violation("инструкция создания — не пара")
        имя_типа, псевдоним = пара
        if not isinstance(имя_типа, str) or not имя_типа:
            raise protocol_violation("имя типа в инструкции создания — не строка")
        if not isinstance(псевдоним, str) or not псевдоним:
            raise protocol_violation("псевдоним в инструкции создания — не строка")


# Потолок на число правил в одном кадре. Обычный набор — несколько правил (рабочая папка,
# шаблон чужих, своя, uploads); сотни правил — уже не настройка доступа, а попытка нагрузить
# разбор.
_МАКСИМУМ_ПРАВИЛ = 256
_МАКСИМУМ_ДЛИНЫ_ПУТИ = 4096


def _проверить_правила(значение):
    """Форма набора правил: список пар строк. Смысла НЕ разбираем — это дело слоя."""
    if not isinstance(значение, (list, tuple)):
        raise protocol_violation("набор правил ФС — не список")
    if len(значение) > _МАКСИМУМ_ПРАВИЛ:
        raise protocol_violation("слишком много правил ФС")
    for пара in значение:
        if not (isinstance(пара, (list, tuple)) and len(пара) == 2):
            raise protocol_violation("правило ФС — не пара")
        путь, режим = пара
        if not isinstance(путь, str) or not путь:
            raise protocol_violation("путь правила ФС — не строка")
        if len(путь) > _МАКСИМУМ_ДЛИНЫ_ПУТИ:
            raise protocol_violation("путь правила ФС слишком длинный")
        if not isinstance(режим, str) or not режим:
            raise protocol_violation("режим правила ФС — не строка")


def _выбросить_локальные(options):
    """Убрать параметры, которые НЕ едут через трубу.

    ⚠ Канал — живой объект с трубами, его нельзя ни упаковать, ни передать: он собирается на
    той стороне, где есть трубы. Попади он в кадр — сериализация упала бы на непонятном типе.
    """
    return {к: з for к, з in (options or {}).items() if not к.startswith("_")}


def _проверить_параметры(options):
    if not isinstance(options, dict):
        raise protocol_violation("параметры прогона — не словарь")
    for ключ, значение in options.items():
        if ключ not in _ИЗВЕСТНЫЕ_ПАРАМЕТРЫ:
            raise protocol_violation("неизвестный параметр прогона")
        if ключ == "facade_module":
            # ⚠ Список путей: один прогон может объявить несколько пакетов. Строка тоже
            # принимается — старые вызовы не ломаем.
            пути = [значение] if isinstance(значение, str) else значение
            if not isinstance(пути, (list, tuple)):
                raise protocol_violation("facade_module — не путь и не список путей")
            if len(пути) > 64:
                # Потолок на число пакетов в одном прогоне: шесть десятков путей означают не
                # работу, а попытку нагрузить загрузку.
                raise protocol_violation("слишком много путей к фасадам")
            for путь in пути:
                if not isinstance(путь, str) or not путь:
                    raise protocol_violation("путь к фасаду — не строка")
        elif ключ in ("core_module", "fs_base"):
            if not isinstance(значение, str):
                raise protocol_violation("путь в параметрах прогона — не строка")
        elif ключ == "fs_rules":
            # ⚠ Кадр — периметр, и правила проверяются на приёме как всё остальное: форма,
            # тип, размер. Интерпретатор при этом НЕ разбирает их смысла — он убеждается,
            # что это список пар строк, и отдаёт дальше. Что значит каждое правило, решает
            # слой в файловом интерфейсе.
            _проверить_правила(значение)
        elif ключ == "link_mode":
            if not isinstance(значение, str) or значение not in _РЕЖИМЫ_ССЫЛОК:
                raise protocol_violation("режим ссылок — не из известных")
        elif ключ == "link_exceptions":
            # Форма, тип, размер. Смысл путей проверит слой правил при сборке.
            if not isinstance(значение, (list, tuple)):
                raise protocol_violation("папки-исключения для ссылок — не список")
            if len(значение) > _МАКСИМУМ_ИСКЛЮЧЕНИЙ:
                raise protocol_violation("слишком много папок-исключений для ссылок")
            for путь in значение:
                if not isinstance(путь, str) or not путь:
                    raise protocol_violation("папка-исключение для ссылок — не строка")
                if len(путь) > _МАКСИМУМ_ДЛИНЫ_ПУТИ:
                    raise protocol_violation("путь папки-исключения слишком длинный")
        elif ключ == "script_files":
            # Флаг доступа к файлам: только логическое. Согласованность с ядром и правилами
            # проверил хозяин; без них исполнитель флаг не применит (`_собрать_fs`).
            if not isinstance(значение, bool):
                raise protocol_violation("флаг файлов скрипта — не логическое значение")
        elif ключ == "allow_del":
            # Флаг `del` (0.10.0): только логическое; едет лишь выключенным.
            if not isinstance(значение, bool):
                raise protocol_violation("флаг del — не логическое значение")
        elif isinstance(значение, bool) or not isinstance(значение, (int, float)):
            raise protocol_violation("параметр прогона — не число")


def _error_to_repr(error):
    if error is None:
        return None
    pos = error.position
    pos_repr = None if pos is None else (pos.line, pos.column)
    # Четвёрка, а не тройка: признак расхождения с Python едет ВМЕСТЕ с ошибкой. Без этого
    # он виден только внутри воркера и бесполезен — хост накапливает опыт агента именно по
    # нему, а разбирать текст сообщения строкой хрупко.
    #
    # ⚠ В кадр едет `message` — PUBLIC-текст. `debug` остаётся в процессе воркера у всех
    # видов, кроме одного: ПЯТОЕ поле — причина для хозяина, и ТОЛЬКО у ошибки настройки хоста
    # (`host_setup`). Без неё хозяин видел нейтральный текст и не знал, что чинить у себя:
    # правило с путём Windows роняло каждый прогон, а причина оставалась в исполнителе.
    # Агенту хозяин отдаёт по-прежнему `message`.
    подробность = None
    if error.kind == ErrorKind.HOST_SETUP and error.debug and error.debug != error.message:
        подробность = error.debug[:ПРЕДЕЛ_ПОДРОБНОСТИ]
    return (error.kind, error.message, pos_repr, getattr(error, "mismatch", None), подробность)


# Предел причины ошибки настройки в кадре. Причина — строка-другая с путём и рецептом; ×10 с
# запасом. Длиннее — обрезается в исполнителе, а принятая длиннее — порча кадра.
ПРЕДЕЛ_ПОДРОБНОСТИ = 4096


def pack_result(serotonin, ok, value, error, input_reads=None, trace=None,
                files_touched=None, output=None):
    """Упаковать результат в тело кадра. Тратит серотонин. input_reads — счётчик чтений входов
    (словарь {имя: число}); сериализатор уже умеет {строка: целое}, нового формата не нужно."""
    # ⚠ Записи едут ПАРАМИ [текст, деталь], а не строками: разделение на две кучки
    # структурное, и склеивать их для передачи значило бы терять его ровно на границе.
    пары = []
    for запись in (trace or ()):
        пары.append(запись.as_pair() if hasattr(запись, "as_pair") else [str(запись), None])

    return S.pack(serotonin, (bool(ok), value, _error_to_repr(error), input_reads or {},
                              пары, files_touched or {}, list(output or ())))


def unpack_result(serotonin, body):
    """Распаковать тело кадра в (успех, значение, ошибка|None, счётчик чтений входов, записи trace,
    тронутые файлы, вывод). Вход недоверенный."""
    obj = S.unpack(serotonin, body)
    if not (isinstance(obj, tuple) and len(obj) == 7):
        raise protocol_violation("кадр результата — не семёрка")
    ok, value, err_repr, input_reads, trace, files_touched, output = obj
    if not isinstance(ok, bool):
        raise protocol_violation("поле «успех» — не логическое")
    # Вход недоверенный: проверяется форма каждой записи trace. Записи поедут в лог хоста и,
    # возможно, в контекст модели, поэтому чужой тип здесь пропускать нельзя. Текст обязателен
    # и строка, деталь — строка либо «ничего».
    if not isinstance(trace, list):
        raise protocol_violation("сообщения trace — не список")
    for запись in trace:
        if not (isinstance(запись, (list, tuple)) and len(запись) == 2):
            raise protocol_violation("запись trace — не пара [текст, деталь]")
        текст, деталь = запись
        if not isinstance(текст, str):
            raise protocol_violation("текст записи trace — не строка")
        if деталь is not None and not isinstance(деталь, str):
            raise protocol_violation("деталь записи trace — не строка и не «ничего»")
    if not isinstance(input_reads, dict):
        raise protocol_violation("счётчик чтений входов — не словарь")
    # Список тронутого — периметр, как всё в кадре: словарь четырёх списков строк.
    if not isinstance(files_touched, dict):
        raise protocol_violation("список тронутых файлов — не словарь")
    for ключ in ("read", "written", "deleted"):
        значение = files_touched.get(ключ, [])
        if not (isinstance(значение, list) and all(isinstance(с, str) for с in значение)):
            raise protocol_violation("список %s — не список строк" % ключ)
    отказы = files_touched.get("denied", [])
    if not isinstance(отказы, list):
        raise protocol_violation("список отказов — не список")
    for запись in отказы:
        if not (isinstance(запись, (list, tuple)) and len(запись) == 2
                and all(isinstance(с, str) for с in запись)):
            raise protocol_violation("запись отказа — не пара строк")
    # Вывод скрипта — периметр, как всё в кадре: список строк.
    if not (isinstance(output, list) and all(isinstance(с, str) for с in output)):
        raise protocol_violation("вывод скрипта — не список строк")
    return ok, value, _repr_to_error(err_repr), input_reads, trace, files_touched, output


def _repr_to_error(err_repr):
    if err_repr is None:
        return None
    if not (isinstance(err_repr, tuple) and len(err_repr) == 5):
        raise protocol_violation("ошибка в результате — не пятёрка")
    kind, message, pos_repr, mismatch, подробность = err_repr
    if подробность is not None:
        if kind != ErrorKind.HOST_SETUP:
            # Причина едет только у ошибки настройки: у другого вида это чужой текст в поле,
            # которое хозяин считает своим.
            raise protocol_violation("причина для хозяина у ошибки не того вида")
        if not isinstance(подробность, str) or len(подробность) > ПРЕДЕЛ_ПОДРОБНОСТИ:
            raise protocol_violation("причина ошибки настройки — не строка или слишком длинная")
    # Кадр — периметр: новое поле проверяется на приёме, как всё остальное.
    if mismatch is not None:
        if not isinstance(mismatch, str) or not mismatch:
            raise protocol_violation("признак расхождения — не непустая строка")
        if len(mismatch) > 64:
            raise protocol_violation("признак расхождения слишком длинный")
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
    return TyphonError(kind, message, position, mismatch=mismatch, debug=подробность)


# Готовые тела на случай, когда упаковать настоящий результат в остаток серотонина не вышло (результат
# не влез) либо случился внутренний сбой. Считаются один раз при загрузке на щедром серотонине — это
# постоянные байты, а не работа на запрос. Отдаются с остатком 0 (честно: серотонина не осталось).
BURNOUT_BODY = pack_result(Serotonin(SEROTONIN_CAP), False, None, burnout())
INTERNAL_BODY = pack_result(
    Serotonin(SEROTONIN_CAP), False, None,
    TyphonError(ErrorKind.INTERNAL, "internal error", debug="внутренняя ошибка исполнителя"))
