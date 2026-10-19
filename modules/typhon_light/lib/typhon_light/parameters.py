# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Параметры запуска одним объектом.

## Зачем это вместо россыпи аргументов

Смысл не в опрятности вызова. Смысл в том, чтобы **ошибка вылезла раньше**: несогласованный
набор параметров выясняется при сборке объекта, а не в середине прогона, когда воркер уже
запущен и часть бюджета потрачена.

Второе — **собрал раз, гоняешь много**. Настройки запуска у вызывающего обычно постоянные
(запас, таймаут, способ запуска процессов), а меняется только исходник. `with_source` даёт
новый объект с другим скриптом, не трогая исходный.

## Почему неизменяемый

Иначе одна задача поправит параметры другой. Объект живёт дольше одного вызова — его собирают
при настройке и передают в каждый прогон; изменяемый общий объект в такой схеме означает
гонку, которую крайне тяжело поймать.

Неизменяемость обеспечена `__slots__` плюс запретом на присваивание после сборки: `frozen`
у `dataclass` не годится, потому что проверки в конструкторе с ним неудобны, а проверки тут
главное.

## Чем отличается от TyphonHeavyRunParameters

У Heavy четырнадцать полей: ядро файловой системы, правила доступа, фасады, канал к
вызывающему. **У Light этого нет по построению**, и переносить состав было бы враньём — в
классе стояли бы поля, которые никуда не идут.

Перенесена ФОРМА: неизменяемость, порождение с другим скриптом, проверки в конструкторе.
"""

from .config import check_serotonin_transportable
from .pool.async_process import DEFAULT_TIMEOUT_SECONDS


class TyphonLightRunParameters(object):
    """Набор параметров одного запуска. Неизменяемый.

    Имя длинное намеренно: у TyphonHeavy свой класс, и путать их нельзя — наборы полей
    разные, и объект одного дерева в другом работать не должен.

        параметры = TyphonLightRunParameters(source="2 + 2", serotonin=1_000_000)
        результат = typhon_light.run(параметры)

        # тот же запас и таймаут, другой скрипт
        второй = параметры.with_source("40 + 2")
    """

    __slots__ = ("_source", "_serotonin", "_inputs", "_timeout",
                 "_in_current_process", "_frozen")

    def __init__(self, source, serotonin, inputs=None, timeout=None,
                 DANGER_run_in_current_process=False):
        # ── ПРОВЕРКИ. Главное в классе: несогласованность выясняется ЗДЕСЬ, при сборке,
        #    а не в середине прогона, когда воркер запущен и бюджет частично потрачен.

        if not isinstance(source, str):
            raise TypeError("source: ожидалась строка с исходником, получено %s"
                            % type(source).__name__)

        # Запас проверяется тем же кодом, что и при прямом вызове `run`: иначе объект
        # принял бы значение, которое потом отвергнет транспорт, — и ошибка вылезла бы
        # именно там, где мы её и стараемся не допустить.
        check_serotonin_transportable(serotonin)

        if inputs is not None and not isinstance(inputs, dict):
            raise TypeError("inputs: ожидался словарь или None, получено %s"
                            % type(inputs).__name__)

        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
                raise TypeError("timeout: ожидалось число секунд или None, получено %s"
                                % type(timeout).__name__)
            if timeout <= 0:
                raise ValueError("timeout: должен быть положительным, получено %r" % (timeout,))

        if not isinstance(DANGER_run_in_current_process, bool):
            raise TypeError("DANGER_run_in_current_process: ожидалось True или False")

        # ── НЕСОГЛАСОВАННЫЕ СОЧЕТАНИЯ ──
        #
        # Внутрипроцессный прогон идёт БЕЗ пула, а таймаут — это сторож пула: снять
        # зависшую задачу можно только убив процесс, а в текущем процессе убивать нечего.
        # Молча проигнорировать таймаут нельзя: вызывающий будет уверен, что сторож стоит.
        if DANGER_run_in_current_process and timeout is not None:
            raise ValueError(
                "timeout вместе с DANGER_run_in_current_process: сторож времени работает "
                "только для отдельного процесса — в текущем прогоне снимать нечего. "
                "Уберите таймаут или откажитесь от внутрипроцессного запуска")

        object.__setattr__(self, "_source", source)
        object.__setattr__(self, "_serotonin", serotonin)
        # Копия словаря: без неё вызывающий, поправив свой словарь после сборки, изменил бы
        # параметры задним числом — та самая беда, ради которой объект неизменяемый.
        object.__setattr__(self, "_inputs", dict(inputs) if inputs is not None else None)
        object.__setattr__(self, "_timeout", timeout)
        object.__setattr__(self, "_in_current_process", DANGER_run_in_current_process)
        object.__setattr__(self, "_frozen", True)

    # ── чтение ──

    @property
    def source(self):
        return self._source

    @property
    def serotonin(self):
        return self._serotonin

    @property
    def inputs(self):
        # Копия наружу: иначе получивший словарь поправит его и изменит параметры.
        return dict(self._inputs) if self._inputs is not None else None

    @property
    def timeout(self):
        return self._timeout

    @property
    def DANGER_run_in_current_process(self):
        return self._in_current_process

    # ── порождение ──

    def with_source(self, source):
        """Новый объект с другим исходником. Исходный не меняется.

        Ради этого класс и заводится: настройки у вызывающего постоянные, меняется скрипт."""
        return TyphonLightRunParameters(
            source=source,
            serotonin=self._serotonin,
            inputs=self._inputs,
            timeout=self._timeout,
            DANGER_run_in_current_process=self._in_current_process)

    def with_inputs(self, inputs):
        """Новый объект с другими входными данными. Исходный не меняется."""
        return TyphonLightRunParameters(
            source=self._source,
            serotonin=self._serotonin,
            inputs=inputs,
            timeout=self._timeout,
            DANGER_run_in_current_process=self._in_current_process)

    # ── неизменяемость ──

    def __setattr__(self, имя, значение):
        if getattr(self, "_frozen", False):
            raise AttributeError(
                "TyphonLightRunParameters неизменяем: поправить `%s` нельзя. Используйте "
                "with_source() или with_inputs(), они дают новый объект" % имя)
        object.__setattr__(self, имя, значение)

    def __delattr__(self, имя):
        raise AttributeError("TyphonLightRunParameters неизменяем: удалить `%s` нельзя" % имя)

    def __repr__(self):
        # Исходник обрезан: он бывает длинным, а в сообщении об ошибке нужен признак, а не
        # весь текст. Входные данные не печатаются вовсе — там могут быть чужие секреты.
        начало = self._source[:40].replace("\n", " ")
        если_длинный = "..." if len(self._source) > 40 else ""
        return ("TyphonLightRunParameters(source=%r%s, serotonin=%d, inputs=%s, timeout=%s%s)"
                % (начало, если_длинный, self._serotonin,
                   "%d ключей" % len(self._inputs) if self._inputs else "нет",
                   self._timeout if self._timeout is not None else "по умолчанию (%d с)"
                   % DEFAULT_TIMEOUT_SECONDS,
                   ", в текущем процессе" if self._in_current_process else ""))

    def __eq__(self, other):
        if not isinstance(other, TyphonLightRunParameters):
            return NotImplemented
        return (self._source == other._source and self._serotonin == other._serotonin
                and self._inputs == other._inputs and self._timeout == other._timeout
                and self._in_current_process == other._in_current_process)

    def __hash__(self):
        # Неизменяемый объект имеет право быть ключом. `inputs` — словарь, поэтому в хеш
        # идёт его размер, а не содержимое: равенство всё равно проверяется полностью.
        return hash((self._source, self._serotonin, self._timeout,
                     self._in_current_process,
                     len(self._inputs) if self._inputs else 0))
