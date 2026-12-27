# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""`Milieu` — единый контекст внедрения, который получает каждый фасад.

В одном прогоне фасады разделяют учёт ресурсов через organism, файловые правила
через sfs и журнал trace. Методы eval и exec исполняют программы моделей с этими же
возможностями. Привязка к исполнителю действует только во время синхронного вызова
фасада. Конструктор может передать ссылки библиотеке, а хранить сам интерпретатор
в Milieu не требуется.

**Почему контекст лежит в конструкторе, а не приходит аргументом каждого метода.** У
питоновского `@property` геттер получает только `self` — вставить туда ещё один параметр
некуда. Поле в базовом классе решает это разом, и заодно держит сигнатуры фасада близкими
к образцу, который он повторяет.

**Серотонин здесь — ТОТ ЖЕ САМЫЙ объект, которым пользуется интерпретатор**, а не второй,
созданный по числу. Иначе появилась бы двойная бухгалтерия: фасад тратил бы из своего
счётчика, интерпретатор из своего, и общий предел перестал бы быть общим.
"""

from . import cortisol as _cortisol
from . import trace as _trace
from .errors import TyphonError, ErrorKind


class _НетФайловойСистемы(object):
    """Заглушка `sfs`, когда файловый доступ на прогон не настроен.

    # ─────────────── ⚠ зачем ───────────────

    Записка сессии фасадов: при `sfs=None` фасад, читающий файл, падал на
    `AttributeError: 'NoneType' has no attribute 'read_bytes'`, а скрипт видел безликое
    «failed inside the package». Ни фасад, ни автор скрипта не понимали, что дело в НАСТРОЙКЕ
    прогона (нужны `core_module` + `fs_rules` + `allow_core_directory`), а не в их коде.

    Заглушка отвечает понятным отказом на ЛЮБОЙ вызов. Два следствия:
      1. фасаду не нужно проверять `sfs is None` перед каждым чтением — вызывай как обычно;
      2. отказ доходит до агента текстом `file access is restricted here` — в стиле прочих
         запретов: «запрещено», не «сломалось».

    ⚠ Точная причина (что именно не настроено) — в `debug`, не в public.
    """

    __slots__ = ()

    def __getattr__(self, имя):
        def отказ(*_a, **_k):
            raise TyphonError(
                ErrorKind.VALUE,
                "file access is restricted here",
                debug="sfs не настроен: нужны core_module + fs_rules + allow_core_directory")
        return отказ


class Milieu:
    """Контекст одного прогона. Создаётся ОДИН РАЗ и попадает в каждый фасад.

    Не копия и не число — **тот же самый объект**. Поэтому все фасады всех библиотек
    тратят из одного кошелька автоматически, без всякой синхронизации: серотонин общий, и
    кортизол общий. Стоит раздать копии — и общий предел перестанет быть общим.
    """

    __slots__ = ("serotonin", "organism", "_trace", "_sfs_или_none")

    def __init__(self, serotonin, cortisol_cap=None, cortisol_start=0, sfs=None):
        self.serotonin = serotonin
        кора = (_cortisol.Cortisol(cortisol_cap, cortisol_start)
                if cortisol_cap is not None
                else _cortisol.Cortisol(start=cortisol_start))
        self.organism = _cortisol.Organism(serotonin, кора)
        # Канал trace — один на прогон, как и всё в Milieu. Из языка недостижим: у скрипта
        # нет доступа к Milieu, нет `import` и нет имени, по которому сюда можно обратиться.
        self._trace = _trace.TraceChannel()
        # Файловая система под правилами ЭТОГО прогона, или None — доступа нет.
        #
        # ⚠ Интерпретатор про правила не знает ничего: ни про режимы, ни про разрешение
        # конфликтов, ни про hide_and_deny. Он получает готовый объект и кладёт сюда. Вся
        # логика прав живёт в файловом интерфейсе, рядом с milieu_fs.
        #
        # `None` означает «доступа нет», а не «без ограничений»: не доехало ядро, не доехали
        # правила, сбой распаковки — фасад получит None и упадёт на первом же обращении.
        # Направление отказа единственно верное: при сомнении — отказ.
        # ⚠ Вместо голого None — заглушка с понятным отказом (см. `_НетФайловойСистемы`).
        # Фасаду не нужно проверять None перед чтением; обращение к файлу даёт отказ
        # `file access is restricted here`, а не `AttributeError` + «failed inside the package».
        #
        # ⚠ ИМЯ `sfs` — safe file system, а не `fs`.
        #
        # `fs` занято известным сторонним пакетом PyFilesystem2 с похожим назначением:
        # абстракцией над файловой системой с подставляемыми бэкендами. Агент, знающий его,
        # написал бы `fs.open_fs(...)` и получил отказ — причём отказ, который запутает
        # сильнее обычного, потому что имя знакомое.
        #
        # `sfs` свободно и читается одинаково в обоих языках: агент, научившийся писать
        # `sfs.read_bytes(...)`, пишет так и в Typhon, и в Python.
        self._sfs_или_none = sfs if sfs is not None else _НетФайловойСистемы()

    def eval(self, source, variables=None):
        """Evaluate a fresh model in this run and return its detached program value."""
        from .nested import execute
        return execute(self, source, variables, write_back=False)

    def exec(self, source, variables=None):
        """Execute a fresh model and commit only the supplied names on success."""
        from .nested import execute
        return execute(self, source, variables, write_back=True)

    @property
    def sfs(self):
        return self._sfs_или_none

    def trace(self, текст, detail=None):
        """Сообщить хосту о принятом решении, НЕ прерывая прогон.

            self.milieu.trace("font is not available, used built-in sans", detail=шрифт)

        ⚠ **Данные из скрипта подставляются ТОЛЬКО через `detail`, никогда в текст.**

            ПЛОХО:  trace("font %r is not available" % шрифт)
            НАДО:   trace("font is not available", detail=шрифт)

        Разница не косметическая. Имя шрифта пришло из скрипта, то есть от языковой модели,
        а сообщения trace хост может отдать модели следующим ходом — и текст, вписанный
        прямо в сообщение, выглядит как **факт о работе системы**. Через `detail` он
        выглядит как цитата: `... [from script: "Arial"]`, обрезанная по длине. Отфильтровать
        инъекцию нельзя, а пометить данные как данные — можно.

        Проверяется линтером фасадов: `python3 tools/facade_lint.py ПУТЬ`.

        ⚠ **Зовётся только из питоновского кода фасада.** В языке Typhon такого имени нет и
        быть не должно: строки отсюда хост показывает пользователю или отдаёт модели
        следующим ходом, и недоверенный код получил бы канал прямо в контекст, минуя всё.
        Подробности — в докстринге `typhon_heavy/trace.py`.

        Платит покомпонентно: каждый слой платит сам. Разумное использование цены не заметит;
        поток сообщений — остановится.
        """
        return self._trace.write(self.serotonin, текст, detail)

    def trace_messages(self):
        """Копия накопленных сообщений — для отправки хосту."""
        return self._trace.snapshot()
