# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 1 — ошибки.

Единый тип ошибки Typhon с тремя полями: вид (kind), текст (message), позиция (position).
Устройство такое: внутри библиотеки всё бросает этот один тип; на границе он
перехватывается и отдаётся как структурированный результат; любая неожиданная питоновская
ошибка тоже заворачивается в этот тип (вид «внутренняя»). Питоновская диагностика наружу
не уходит никогда.
"""

from collections import namedtuple

# Позиция в исходном тексте: номер строки и столбца (с 1). None — когда позиция неизвестна
# (например, у серотонина исходника нет). Лексер и парсер её проставляют.
Position = namedtuple("Position", ["line", "column"])


class ErrorKind:
    """Виды ошибок. Набор пополняется по мере появления слоёв (синтаксис, имена,
    типы и т.д.)."""
    BURNOUT = "burnout"   # серотонин исчерпан
    INTERNAL = "internal"         # неожиданная ошибка в самой библиотеке (заворачивается на границе)

    # ⚠ ОШИБКА ФАСАДА — отдельный вид, а не `internal`.
    #
    # Испытатель: «слово `internal` заставляет думать, что сломался интерпретатор, а не мой
    # код. Первой мыслью было "баг стенда", и я потерял на этом прогон».
    #
    # Он прав: `internal` означает «сломалась библиотека», то есть отправляет чинить не своё.
    # А ломается тут переходник к чужой библиотеке — код, который писал автор фасада.
    #
    # Из двух предложенных слов взято `facade`, а не `unknown`. `unknown` честно говорит
    # «непонятно, что случилось», но не говорит ГДЕ; `facade` называет место, и по нему сразу
    # видно, к кому идти. Непонятность остаётся (тип исключения мы всё равно показываем), а
    # адресат появляется.
    FACADE = "facade"
    TYPE = "type"                 # операция к несовместимым типам
    VALUE = "value"               # недопустимое значение (например, неверный ключ словаря)
    NAME = "name"                 # обращение к необъявленному имени (слой 5)
    INDEX = "index"               # выход за границы списка / кортежа / строки
    KEY = "key"                   # нет такого ключа в словаре
    ZERO_DIVISION = "zero_division"  # деление на ноль
    SYNTAX = "syntax"             # ошибка разбора (лексер/парсер): кривой текст программы

    # ── Расхождение с Python ──
    #
    # Автор написал ПРАВИЛЬНЫЙ питоновский код, и он здесь не работает. Это не то же самое,
    # что ошибка: в Python оно бы отработало, и виноват не автор, а различие языков.
    #
    # Отдельный вид нужен ХОСТУ, а не нам. Он накапливает опыт конкретного агента: какие
    # расхождения тот уже цеплял, — и дописывает персональную памятку в следующий ответ.
    # Разбирать текст сообщения строкой для этого нельзя: текст правится, а накопленный
    # опыт при правке формулировки терять недопустимо.
    #
    # ГРАНИЦА: помечается только то, что верно в Python. Опечатка в имени, деление на ноль,
    # выход за границы списка — обычные ошибки, они неверны и в Python тоже.
    PYTHON_MISMATCH = "python_mismatch"
    # Слой 8 (исполнение в отдельном процессе): эти виды рождаются не в гостевом коде, а в
    # обвязке над процессом-исполнителем.
    WORKER_CRASHED = "worker_crashed"          # исполнитель неожиданно погиб (крах рантайма, нехватка памяти ОС)
    TIMEOUT = "timeout"                         # исполнитель снят по сторожу (превышено отведённое время)
    PROTOCOL_VIOLATION = "protocol_violation"   # исполнитель прислал невозможное — признак порчи или атаки

    # ⚠ ОШИБКА НАСТРОЙКИ ХОСТА — отдельный вид, а не `value`.
    #
    # Рождается не в скрипте, а в том, что хозяин дал прогону: файловая система не собралась
    # (правило с путём, который набор не принимает), ядро ФС не разрешено или не загрузилось,
    # фасад не загрузился, канал к ядру не ответил. Скрипт в этом не виноват и починить это
    # не может.
    #
    # Под видом `value` такую ошибку нельзя было отличить от ошибки скрипта: модуль говорил
    # агенту «an invalid value», агент семь минут чинил исправный `print(1)`, а оператору
    # нечего было показать — причина лежала в `debug` и из исполнителя не выходила. У этого
    # вида `debug` пересекает границу процесса (`pool/message.py`): хозяин получает причину,
    # агент — по-прежнему только нейтральный `message`.
    HOST_SETUP = "host_setup"

    # ⚠ ОШИБКА ФАЙЛОВОЙ ОПЕРАЦИИ СКРИПТА (0.9.0, флаг `script_files`) — отдельный вид.
    #
    # Под `value` её нельзя было бы отличить от ошибки в данных, под `host_setup` — свалить
    # на хозяина то, что скрипт может починить сам: проверить `os.path.exists` заранее,
    # писать в разрешённую папку. Текст — как `str(исключение)` в Python с классом впереди
    # (`FileNotFoundError: [Errno 2] ...`): модель узнаёт его без описания языка.
    #
    # `debug` у этого вида через границу процесса НЕ едет, в отличие от `host_setup`: в нём
    # могла бы оказаться настоящая раскладка диска хоста.
    FILE = "file"


def _позиция_в_тексте(текст):
    """Уже ли названа позиция. Защита от двойного добавления при перезаворачивании ошибки."""
    return текст.startswith("line ") or текст.startswith("строка ")


class TyphonError(Exception):
    """Единственный тип ошибки Typhon.

    kind     — вид ошибки (одна из строк ErrorKind);
    message  — человекочитаемый текст;
    position — Position или None;
    mismatch — ⚠ МАШИННЫЙ ПРИЗНАК расхождения с Python: короткий ключ латиницей.

    Признак нужен потому, что текст читает модель, а разбирать его программе нельзя: он
    длинный, английский и меняется. Хост копит по ключу личную памятку агента — «ты уже
    третий раз пишешь lambda» — и для этого ключ обязан быть устойчивым.

    Ключи переносятся ТОЧНО из соседнего дерева: разные ключи для одного и того же означают,
    что половина накопленного опыта потеряется.
    """

    def __init__(self, kind, message, position=None, mismatch=None, debug=None, *, guest_type=None):
        if not isinstance(kind, str) or not kind:
            raise ValueError("error kind must be a non-empty string")
        if not isinstance(message, str):
            raise ValueError("error message must be a string")
        if mismatch is not None and (not isinstance(mismatch, str) or not mismatch):
            raise ValueError("mismatch tag must be a non-empty string")
        self.mismatch = mismatch
        if position is not None and not isinstance(position, Position):
            raise ValueError("position must be a Position or None")
        from .exception_catalog import PARENTS, GUEST_ERROR_KINDS
        if guest_type is not None:
            if (not isinstance(guest_type, str) or guest_type not in PARENTS
                    or kind not in GUEST_ERROR_KINDS or mismatch is not None):
                raise ValueError("invalid guest exception classification")
        self.guest_value = None  # только виртуальное значение; не сериализуется
        self.guest_type = guest_type
        self.guest_message = message  # public без позиции; никогда не debug
        self.kind = kind
        # ⚠ ПОЗИЦИЯ ВХОДИТ В ТЕКСТ, а не только в поле.
        #
        # Испытатель: «для синтаксической ошибки позиция — главное, что нужно. Позиция в
        # объекте есть, я проверял; значит дело в том, что она не попадает в текст».
        #
        # Он прав: `_format` её добавлял, но `message` — нет, а наружу через кадр результата
        # едет именно `message`. Поле оставалось у нас, читатель его не видел.
        #
        # ⚠ Префикс АНГЛИЙСКИЙ — `line N:`, а не «строка N».
        #
        # Тесты поймали противоречие: тексты расхождений с Python переведены на английский
        # намеренно (их читает модель в англоязычном контексте), а я приписывал к ним русское
        # «строка». Получалась смесь, которая выглядит сбоем окружения.
        #
        # Русские тексты остаются русскими — к ним префикс тоже английский, и это осознанно:
        # позиция часть машинной рамки, а не сообщения. Так же поступают компиляторы.
        if position is not None and not _позиция_в_тексте(message):
            message = "line %d: %s" % (position.line, message)
        # ⚠ ДВА ТЕКСТА. `message` — public, его видит агент, он едет в кадр. `debug` — для
        # НАС: любой язык, любые внутренние понятия, в кадр НЕ едет (см. `_error_to_repr`).
        # Одно исключение — вид `host_setup`: его `debug` едет к хозяину, потому что чинить
        # это хозяину, а не скрипту. Агенту хозяин отдаёт по-прежнему только `message`.
        #
        # Правило: public обязателен; debug необязателен технически, но ОБЯЗАТЕЛЕН по смыслу
        # там, где public огрубляет правду — иначе для отладки остаётся только неправда.
        # Нет debug → его роль играет public.
        #
        # Имя `message` оставлено за public намеренно: все существующие `.message` продолжают
        # отдавать текст для агента, и кадр менять не надо.
        self.message = message
        self.debug = debug if debug is not None else message
        self.position = position
        super().__init__(self._format())

    def _format(self):
        """Текст для `str(e)` — PUBLIC. Всегда, кто бы ни позвал.

        ⚠ Не debug. `str(e)` не должен решать судьбу текста: иначе он становится вторым
        каналом к агенту, который надо стеречь переключателем-состоянием (а упавший тест
        забудет его вернуть). `str` безопасен по построению — он просто всегда public.

        debug читается ЯВНО, обращением к `e.debug` в нашем логе. Единственный путь debug
        наружу — кадр (`_error_to_repr`), и туда он кладётся только у `host_setup`; это
        стережёт тест.

        Позиция по-английски, как и префикс в `message`: она часть машинной рамки.
        """
        # Позиция уже впереди `message` («line N: ...»), а вид — в поле `kind`. Прежний
        # формат «[kind] message (line N, col M)» печатал позицию дважды. Как у TyphonLight.
        return self.message

    def in_model(self, write_back):
        """Keep the original guest value. Leave position for the caller's source."""
        label = "model execution" if write_back else "model evaluation"
        method = "exec" if write_back else "eval"
        at = ""
        text = self.message
        if self.position is not None:
            at = " at line %d, column %d" % (self.position.line, self.position.column)
            text = text.removeprefix("line %d: " % self.position.line)
        self.debug = "Milieu.%s%s: %s" % (method, at, self.debug)
        self.message = "%s%s: %s" % (label, at, text)
        self.position = None
        self.args = (self._format(),)

    def приписать_позицию(self, position):
        """Поставить позицию ошибке, родившейся без неё, — тем же «line N:» впереди текста.

        ⚠ Раньше позицию несли только ошибки разбора. Отказ, поднятый слоем значений во
        время исполнения (`'a'.foo`, `len(1, 2)`, `1 / 0`), приходил без строки, и автор
        скрипта не знал, где ошибка. Слой значений позиции не знает и знать не должен —
        её ставит исполнитель инструкции (`Evaluator._exec`), на выходе ошибки из неё.

        Уже названная позиция не меняется: самая внутренняя инструкция ставит её первой,
        внешние её не перебивают."""
        if self.position is not None or _позиция_в_тексте(self.message):
            return
        прежний = self.message
        self.position = position
        self.message = "line %d: %s" % (position.line, прежний)
        if self.debug == прежний:
            self.debug = self.message
        self.args = (self._format(),)

    def to_dict(self):
        """Структурированное представление для отдачи на границе.
        Возвращает только простые данные."""
        pos = None
        if self.position is not None:
            pos = {"line": self.position.line, "column": self.position.column}
        # `mismatch` — признак расхождения с Python: хосту он нужен именно здесь, в простых
        # данных, а не только как поле объекта. Раньше в словарь не попадал (у Light — есть).
        return {"kind": self.kind, "message": self.message, "position": pos,
                "mismatch": self.mismatch}

    def __repr__(self):
        return "TyphonError(kind=%r, message=%r, position=%r)" % (
            self.kind, self.message, self.position)


# ⚠ ОДИН текст на оба места, а не два одинаковых литерала.
#
# Выгорание рождается в двух точках — при списании (`serotonin.py`) и готовой ошибкой здесь,
# для процессных путей. Два литерала разъехались бы при первой же правке: у соседей ровно так
# и вышло, у них тоже два места.
#
# Текст перенесён от них БУКВА В БУКВУ: он общий для обоих деревьев, и расхождение означало
# бы, что модель, работающая с обоими, видит разные объяснения одного и того же.
#
# Текст намеренно не называет механизм ограничения (слово «серотонин» внутреннее), но
# называет причину: «did too much work» плюс рецепт.
ТЕКСТ_ВЫГОРАНИЯ = ("Analysis of the run reports: the script did too much work. "
                   "Reduce the amount of data or the number of steps")


def burnout():
    """Готовая ошибка выгорания."""
    return TyphonError(ErrorKind.BURNOUT, ТЕКСТ_ВЫГОРАНИЯ)


def worker_crashed(detail=None):
    """Ошибка «процесс-исполнитель неожиданно погиб»."""
    # Public не называет устройство исполнения: ни процесса, ни исполнителя. Причина и
    # подробности — в debug.
    правда = "процесс-исполнитель неожиданно завершился"
    if detail:
        правда = правда + ": " + detail
    return TyphonError(ErrorKind.WORKER_CRASHED, "the script stopped unexpectedly", debug=правда)


def timed_out():
    """Ошибка «исполнитель снят по сторожу» (слой 8)."""
    return TyphonError(ErrorKind.TIMEOUT, "the script did not finish in time and was stopped", debug="исполнитель снят по сторожу: превышено отведённое время")


def protocol_violation(detail=None):
    """Ошибка «исполнитель прислал невозможное» — признак порчи или атаки (слой 8)."""
    # Порча протокола — дело хоста; агенту достаточно «internal error». Правда — в debug.
    правда = "исполнитель прислал невозможные данные (признак порчи или атаки)"
    if detail:
        правда = правда + ": " + detail
    return TyphonError(ErrorKind.PROTOCOL_VIOLATION, "internal error", debug=правда)
