# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Параметры запуска одним объектом.

## Какую проблему решаем

У `run` было тринадцать аргументов, и они **разнородные**:

    source, serotonin, inputs, values      что исполнять и на чём
    multiplier, cortisol_cap               гормоны
    facade_module, core_module             что подгрузить
    fs_rules, fs_base, deny_*              файловый доступ
    script_files                           файловые операции из самого скрипта
    allow_del                              инструкция `del` (по умолчанию есть)
    DANGER_run_in_current_process          режим

**Список растёт.** Обработчик запросов ядра — четырнадцатый. Каждый новый — правка в трёх
местах: сигнатура, упаковка в кадр, распаковка.

**Согласованность не проверялась.** Указали правила без ядра, обработчик без ядра, множитель
отрицательный — выяснится по ходу прогона, а не при сборке.

**Нельзя собрать один раз и переиспользовать.** Десять задач с одними правами — тринадцать
аргументов копируются каждый раз.

## Почему объектом

Тот же приём, которым в этой системе уже свели описание библиотеки в `Facade`: набор
разнородных параметров превращается в **вещь**, которую можно собрать, проверить и передать
целиком.

    собрали ОДИН РАЗ → проверилось при сборке → гоняем сколько нужно

## ⚠ Объект неизменяемый

Иначе одна задача поправит параметры другой — а они, скорее всего, идут через один и тот же
базовый набор. Порождение нового делается `with_source` и `replace`; исходный не меняется.
"""

from .config import check_serotonin_transportable


МНОЖИТЕЛЬ_НАИБОЛЬШИЙ = 1000


def _число(значение):
    return not isinstance(значение, bool) and isinstance(значение, (int, float))


def проверить_параметры(source=None, serotonin=None, inputs=None, values=None,
                        multiplier=None, cortisol_cap=None, facade_module=None,
                        core_module=None, fs_rules=None, fs_base=None,
                        on_core_request=None, run_in_current_process=False, timeout=None,
                        on_output=None, без_исходника=False, script_files=False,
                        allow_del=True, link_mode="deny", link_exceptions=None):
    """Проверить параметры прогона. ОДНА функция для `run`, `run_async` и объекта.

    Было: объект и `run` проверяли каждый своё. `serotonin=0` и `multiplier=0` `run`
    принимал, объект — нет; `fs_rules` без `fs_base` объект отвергал, `run` — нет; таймаут
    при запуске в текущем процессе принимался и молча не действовал. Стало: правила одни,
    и где у TyphonLight есть такое же правило, оно такое же.

    Проверяется ФОРМА и согласованность. Белые списки каталогов здесь не проверяются: они
    зависят от настройки процесса на момент запуска, и объект параметров законно собирают
    раньше, чем объявлены каталоги.

    Возвращает `facade_module`, приведённый к списку путей (`None` остаётся `None`).
    `без_исходника=True` — разрешить `source=None`: объект-заготовка, которому скрипт дадут
    через `with_source`.
    """
    # ── что исполнять ──
    if source is None:
        if not без_исходника:
            raise ValueError("source — текст скрипта, строка. Получено None")
    elif not isinstance(source, str):
        raise ValueError("source — текст скрипта, строка. Получено %s"
                         % type(source).__name__)
    # Пустой исходник законен, как в Python: значение прогона — None.

    # ── запас: от 0 до 2**32-1, ноль законен (прогон сразу выгорает) ──
    if serotonin is None:
        raise ValueError("serotonin обязателен: без запаса прогон не имеет смысла")
    check_serotonin_transportable(serotonin)

    if multiplier is not None:
        if not _число(multiplier):
            raise ValueError("multiplier — число")
        if not 0 < multiplier <= МНОЖИТЕЛЬ_НАИБОЛЬШИЙ:
            # Ноль обнулил бы оба запаса, отрицательный сделал бы их отрицательными; верхняя
            # граница — потому что множитель это осознанная ответственность вызывающего, а
            # не способ снять защиту вовсе.
            raise ValueError(
                "multiplier должен быть больше 0 и не больше %d, получено %r"
                % (МНОЖИТЕЛЬ_НАИБОЛЬШИЙ, multiplier))

    if cortisol_cap is not None:
        if isinstance(cortisol_cap, bool) or not isinstance(cortisol_cap, int):
            raise ValueError("cortisol_cap — целое число байт")
        if cortisol_cap <= 0:
            raise ValueError("cortisol_cap должен быть положительным")

    if timeout is not None:
        if not _число(timeout):
            raise ValueError("timeout — число секунд")
        if timeout <= 0:
            raise ValueError(
                "timeout должен быть положительным, получено %r. Ноль или отрицательный "
                "означал бы «не ждать вовсе», и задача умирала бы, не начавшись"
                % (timeout,))
        if run_in_current_process:
            # Как у TyphonLight: сторож времени снимает задачу, убивая процесс-исполнитель,
            # а в текущем процессе убивать нечего. Молча проигнорировать нельзя — хост был
            # бы уверен, что сторож стоит.
            raise ValueError(
                "timeout вместе с запуском в текущем процессе: сторож времени работает "
                "только для отдельного процесса. Уберите таймаут или откажитесь от "
                "внутрипроцессного запуска")

    if inputs is not None and not isinstance(inputs, dict):
        raise ValueError("inputs — словарь имя → значение")
    if values is not None and not isinstance(values, (list, tuple)):
        raise ValueError("values — список пар (имя, значение) и инструкций create(...)")

    if on_output is not None and not callable(on_output):
        raise ValueError("on_output — функция, принимающая кусок печати")

    # ── что подгрузить ──
    for имя, значение in (("core_module", core_module), ("fs_base", fs_base)):
        if значение is not None and not isinstance(значение, str):
            raise ValueError("%s — путь, строка. Получено %s"
                             % (имя, type(значение).__name__))
    if core_module is not None and not core_module:
        raise ValueError("core_module — путь к .py с функцией build_core, получена пустая "
                         "строка")

    # ⚠ `facade_module` — СПИСОК путей: один скрипт законно работает с несколькими
    # пакетами. Строка принимается как список из одного. Пустой список законен и означает
    # «объявлено ничего — не видно ничего».
    пути = None
    if facade_module is not None:
        if isinstance(facade_module, str):
            пути = [facade_module]
        elif isinstance(facade_module, (list, tuple)):
            пути = list(facade_module)
        else:
            raise ValueError("facade_module — путь или список путей. Получено %s"
                             % type(facade_module).__name__)
        for путь in пути:
            if not isinstance(путь, str) or not путь:
                raise ValueError(
                    "facade_module — путь или список путей. В списке встретилось %r"
                    % (путь,))

    # ── согласованность ──
    if fs_rules is not None and core_module is None:
        raise ValueError(
            "fs_rules заданы, а core_module нет: правила есть, а применять их не к чему. "
            "Ядро читает файлы, правила решают, какие можно — одно без другого "
            "бессмысленно")
    if core_module is not None and fs_rules is None:
        raise ValueError(
            "core_module задан, а fs_rules нет: это доступ БЕЗ ОГРАНИЧЕНИЙ. Скажите "
            "явно, что хотите: [(\"/\", \"deny\")] запрещает всё, [(\"/\", \"rw\")] "
            "разрешает всё")
    if fs_rules is not None:
        if not isinstance(fs_rules, (list, tuple)) or not fs_rules:
            raise ValueError("fs_rules — непустой список пар (путь, режим)")
        for правило in fs_rules:
            if not isinstance(правило, (list, tuple)):
                raise ValueError("fs_rules — список пар (путь, режим), встретилось %r"
                                 % (правило,))
        if fs_base is None:
            raise ValueError(
                "fs_rules заданы, а fs_base нет. Правила сравниваются с путями, какими их "
                "видит ядро, и без рабочего каталога скрипт не сможет обратиться "
                "относительным путём")
    if on_core_request is not None:
        if core_module is None:
            # Обработчик без ядра — некому спрашивать. Молча проигнорировать значило бы
            # оставить хоста в уверенности, что канал работает.
            raise ValueError(
                "on_core_request задан, а core_module нет: обработчик отвечает на запросы "
                "ЯДРА, и без ядра спрашивать некому")
        if not callable(on_core_request):
            raise ValueError("on_core_request — функция или корутина bytes -> bytes")
    if not isinstance(script_files, bool):
        raise ValueError("script_files — True или False, получено %r" % (script_files,))
    if script_files and core_module is None:
        # ⚠ Флаг не создаёт файловую систему, а только открывает скрипту ту, что задана.
        # Без неё молча выключить флаг значило бы оставить хоста в уверенности, что файлы
        # у скрипта есть, а агента — с описанием языка, обещающим `open`, который откажет.
        raise ValueError(
            "script_files=True, а файловой системы прогона нет: скрипту нечего открывать. "
            "Флаг работает вместе с core_module, fs_rules и fs_base")
    if not isinstance(allow_del, bool):
        raise ValueError("allow_del — True или False, получено %r" % (allow_del,))
    _проверить_ссылки(link_mode, link_exceptions, core_module)
    return пути


РЕЖИМЫ_ССЫЛОК = ("deny", "deny_except", "allow")


def _проверить_ссылки(link_mode, link_exceptions, core_module):
    """Режим ссылок и список папок-исключений: форма и согласованность.

    Смысл путей (абсолютный ли, без шаблона ли) проверяет слой правил при сборке файловой
    системы, как и правила: разбор пути — его дело. Ошибка там приходит хосту видом
    `host_setup` с причиной в `debug`.
    """
    if not isinstance(link_mode, str) or link_mode not in РЕЖИМЫ_ССЫЛОК:
        raise ValueError("link_mode — один из %s, получено %r"
                         % (", ".join(РЕЖИМЫ_ССЫЛОК), link_mode))
    if link_exceptions is not None:
        if isinstance(link_exceptions, str) or not isinstance(link_exceptions, (list, tuple)):
            raise ValueError("link_exceptions — список абсолютных путей папок, получено %r"
                             % (link_exceptions,))
        for путь in link_exceptions:
            if not isinstance(путь, str) or not путь:
                raise ValueError("link_exceptions — список путей, встретилось %r" % (путь,))
        if link_exceptions and link_mode != "deny_except":
            # Молча не действующий список оставил бы хоста в уверенности, что шрифты
            # читаются по исключению.
            raise ValueError("link_exceptions действуют только при link_mode=\"deny_except\", "
                             "а задан %r" % (link_mode,))
    if core_module is None and (link_mode != "deny" or link_exceptions):
        # Без файловой системы ссылкам взяться неоткуда — режим не значил бы ничего.
        raise ValueError(
            "link_mode/link_exceptions заданы, а core_module нет: ссылки бывают только в "
            "файлах прогона, а файловой системы у него нет")


class TyphonHeavyRunParameters(object):
    """Параметры одного прогона. Проверяются при сборке, не в середине работы.

    Имя длинное намеренно: у TyphonLight будет свой класс, и путать их нельзя.

        params = TyphonHeavyRunParameters(
            source=script_text,
            serotonin=200_000_000,
            values=[create("MicroImg", as_="Image")],
            facade_module="/facades/microimgfacade.py",
            core_module="/cores/my_core.py",
            fs_base="/working/agent_7",
            fs_rules=rules,
            on_core_request=handler,
        )
        result = typhon_heavy.run(params)
    """

    __slots__ = ("source", "serotonin", "inputs", "values", "multiplier", "cortisol_cap",
                 "facade_module", "core_module", "fs_rules", "fs_base",
                 "link_mode", "link_exceptions", "on_core_request",
                 "run_in_current_process", "timeout", "script_files", "allow_del")

    _ПОЛЯ = ("source", "serotonin", "inputs", "values", "multiplier", "cortisol_cap",
             "facade_module", "core_module", "fs_rules", "fs_base",
             "link_mode", "link_exceptions", "on_core_request",
             "run_in_current_process", "timeout", "script_files", "allow_del")

    def __init__(self, source=None, serotonin=None, inputs=None, values=None,
                 multiplier=None, cortisol_cap=None, facade_module=None, core_module=None,
                 fs_rules=None, fs_base=None, link_mode="deny", link_exceptions=None,
                 on_core_request=None, run_in_current_process=False, timeout=None,
                 script_files=False, allow_del=True):
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "serotonin", serotonin)
        object.__setattr__(self, "inputs", inputs)
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "multiplier", multiplier)
        object.__setattr__(self, "cortisol_cap", cortisol_cap)
        object.__setattr__(self, "facade_module", facade_module)
        object.__setattr__(self, "core_module", core_module)
        object.__setattr__(self, "fs_rules", fs_rules)
        object.__setattr__(self, "fs_base", fs_base)
        # Ссылки в файлах прогона (0.11.1, вместо двух флажков `deny_symlinks` /
        # `deny_multilink`): `deny`, `deny_except` со списком папок, `allow`. Смысл — у слоя
        # правил (`facades/fs_layer.py`), здесь — форма и согласованность.
        object.__setattr__(self, "link_mode", link_mode)
        object.__setattr__(self, "link_exceptions", link_exceptions)
        object.__setattr__(self, "on_core_request", on_core_request)
        object.__setattr__(self, "run_in_current_process", bool(run_in_current_process))
        # Сколько ждать ЗАДАЧУ. `None` — взять умолчание пула.
        #
        # ⚠ Без этого поля таймаут был зашит намертво: 300 секунд, дотянуться неоткуда. Хост,
        # которому нужен быстрый отказ (интерактивный запрос) или наоборот долгая обработка
        # (пачка файлов), не мог сказать этого вовсе.
        object.__setattr__(self, "timeout", timeout)
        # Скрипту можно работать с файлами (`open`, `os`) — в пределах правил прогона. Без
        # приведения к bool: проверка ниже отвергнет не-bool, а не поймёт его по-своему.
        object.__setattr__(self, "script_files", script_files)
        # `del` у скрипта (0.10.0). По умолчанию есть; False — прежний отказ, побайтно.
        object.__setattr__(self, "allow_del", allow_del)
        self._проверить()

    # ───────────────────────── неизменяемость ─────────────────────────

    def __setattr__(self, имя, значение):
        raise AttributeError(
            "TyphonHeavyRunParameters неизменяем: одна задача не должна править параметры "
            "другой. Используйте with_source(...) или replace(...) — они возвращают НОВЫЙ "
            "объект, оставляя исходный нетронутым")

    def __delattr__(self, имя):
        raise AttributeError("TyphonHeavyRunParameters неизменяем")

    # ───────────────────────── порождение ─────────────────────────

    def replace(self, **изменения):
        """Новый объект с изменёнными полями. Исходный не тронут.

        Проверки при этом проходят заново: изменив одно поле, легко разрушить согласованность
        — например, убрать ядро, оставив обработчик.
        """
        неизвестные = set(изменения) - set(self._ПОЛЯ)
        if неизвестные:
            raise ValueError("неизвестные параметры: %s. Возможные: %s"
                             % (", ".join(sorted(неизвестные)), ", ".join(self._ПОЛЯ)))
        поля = {имя: getattr(self, имя) for имя in self._ПОЛЯ}
        поля.update(изменения)
        return TyphonHeavyRunParameters(**поля)

    def with_source(self, source):
        """Тот же набор, другой скрипт. Основной способ переиспользования:

            base = TyphonHeavyRunParameters(serotonin=..., fs_rules=..., ...)
            for task in tasks:
                result = run(base.with_source(task.code))

        Права, ядро, фасады собраны один раз — меняется только скрипт.
        """
        return self.replace(source=source)

    # ───────────────────────── проверки ─────────────────────────

    def _проверить(self):
        """⚠ Смысл в том, чтобы ошибка вылезла ПРИ СБОРКЕ, а не в середине прогона.

        Проверка — та же функция, которой пользуется `run` (`проверить_параметры`): раньше
        объект и `run` проверяли каждый своё, и одно и то же значение одним входом
        принималось, а другим отвергалось.
        """
        пути = проверить_параметры(
            source=self.source, serotonin=self.serotonin, inputs=self.inputs,
            values=self.values, multiplier=self.multiplier, cortisol_cap=self.cortisol_cap,
            facade_module=self.facade_module, core_module=self.core_module,
            fs_rules=self.fs_rules, fs_base=self.fs_base,
            on_core_request=self.on_core_request,
            run_in_current_process=self.run_in_current_process, timeout=self.timeout,
            без_исходника=True, script_files=self.script_files, allow_del=self.allow_del,
            link_mode=self.link_mode, link_exceptions=self.link_exceptions)
        if self.link_exceptions is not None:
            # Свой кортеж: список хоста, поправленный после сборки, не должен менять объект.
            object.__setattr__(self, "link_exceptions", tuple(self.link_exceptions))
        # ⚠ Порядок путей СОХРАНЯЕТСЯ: он определяет порядок в промпте, а модель читает
        # сверху вниз и первой должна видеть точку входа.
        object.__setattr__(self, "facade_module", пути)

    # ───────────────────────── вид ─────────────────────────

    def __repr__(self):
        куски = []
        for имя in self._ПОЛЯ:
            значение = getattr(self, имя)
            if значение in (None, False):
                continue
            if имя == "source":
                куски.append("source=<%d символов>" % len(значение))
            elif имя == "on_core_request":
                куски.append("on_core_request=<задан>")
            elif имя in ("inputs", "values", "fs_rules", "link_exceptions"):
                куски.append("%s=<%d>" % (имя, len(значение)))
            else:
                куски.append("%s=%r" % (имя, значение))
        return "TyphonHeavyRunParameters(%s)" % ", ".join(куски)

    def as_kwargs(self):
        """Поля для передачи в старый путь запуска. Внутреннее."""
        return {имя: getattr(self, имя) for имя in self._ПОЛЯ}
