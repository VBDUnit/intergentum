# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Публичная точка входа (слой 8): run / run_async.

Это последний рубеж изоляции. По умолчанию чужой код гоняется в ОТДЕЛЬНОМ процессе-исполнителе через
пул; флаг DANGER_run_in_current_process=True переключает на внутрипроцессное ядро (без рубежа изоляции —
только для доверенного или отладочного использования, оттого и громкое DANGER в имени).

Величина серотонина обязана помещаться в 32 бита (она путешествует в заголовке кадра между процессами) —
иначе ValueError ещё до запуска.

Пулы ленивые: создаются при первом запуске в отдельном процессе. Асинхронный пул привязан к циклу
событий вызывающего; синхронный — к циклу, в котором дверь хоста исполняет блокирующие вызовы
(`run_blocking`).

Всё взаимодействие с внешним миром — процессы, окружение, время, ожидание, фоновые задачи,
регистрация при завершении — идёт через дверь хоста (`host.py`), на обоих путях. Синхронный путь
исполняет ту же асинхронную работу через `run_blocking` двери; двери без этого метода синхронный
путь недоступен.
"""

import asyncio

from .config import check_serotonin_transportable
from .evaluator import __run_internal, RunResult
from .analyze import _analyze_internal, _runresult_to_analyze, AnalyzeResult
from .pool.async_pool import AsyncWorkerPool
from .parameters import TyphonLightRunParameters
from . import host as _host_mod
from .pool import process_io as _process_io

class _Слот(object):
    """Пул, привязанный к циклу событий.

    Привязка обязательна: условие внутри пула принадлежит тому циклу, в котором создано, и
    попытка использовать его из другого цикла даёт трудноуловимые зависания. Цикл сменился —
    заводим новый пул, а воркеров старого снимаем сразу (см. `_kill_orphans`). Зовётся изнутри
    работающего цикла."""

    def __init__(self):
        self.pool = None
        self.loop = None
        self.door = None

    def получить(self):
        текущий = asyncio.get_running_loop()
        if self.pool is None or self.loop is not текущий:
            if self.pool is not None:
                # Цикл сменился: старый пул к нему привязан и работать уже не может. Его
                # воркеров снимаем СЕЙЧАС — иначе процессы остаются жить, а их транспорт
                # умер вместе с прежним циклом.
                _kill_orphans(self.pool)
            дверь = _host_mod.get_host()
            self.pool = AsyncWorkerPool(host=дверь)
            self.loop = текущий
            self.door = дверь
            _уборка_при_завершении(дверь)
        return self.pool

    def забрать(self):
        """Отвязать пул и вернуть пару (пул, дверь)."""
        пул, дверь = self.pool, self.door
        self.pool = self.loop = self.door = None
        return пул, дверь


_асинхронный = _Слот()            # асинхронный путь: цикл вызывающего
_синхронный = _Слот()             # синхронный путь: цикл блокирующих вызовов двери
_уборка_зарегистрирована = []     # двери, через которые зарегистрирована уборка при завершении


def _уборка_при_завершении(дверь):
    if not any(д is дверь for д in _уборка_зарегистрирована):
        _уборка_зарегистрирована.append(дверь)
        дверь.at_exit(_при_завершении)


def _при_завершении():
    """При завершении процесса: закрыть синхронный пул и снять простаивающих асинхронных
    исполнителей, если `aclose()` не позвали (цикла к этому моменту может уже не быть —
    поэтому синхронно)."""
    _shutdown()
    if _асинхронный.pool is not None:
        _kill_orphans(_асинхронный.pool)


def _get_async_pool():
    """Асинхронный пул, привязанный к текущему циклу событий."""
    return _асинхронный.получить()


def _kill_orphans(pool):
    """Снять воркеров пула, чей цикл уже закрыт, — синхронно, минуя протокол.

    Асинхронно их не снять: цикла, в котором они живут, больше нет. Зовётся необязательный
    метод `kill_now(handle)` той реализации запуска, которой исполнитель создан; у двери по
    умолчанию он есть. Нет метода — исполнитель остаётся на попечение сторожа на его стороне:
    он завершается вместе с хозяином."""
    for worker in list(getattr(pool, "_free", [])):
        handle = getattr(worker, "handle", None)
        снять = getattr(getattr(worker, "_io", None), "kill_now", None)
        if handle is not None and снять is not None:
            try:
                снять(handle)
            except Exception:                                  # noqa: BLE001
                pass
    pool._free = []


async def aclose():
    """Закрыть асинхронный пул. Звать ПЕРЕД выходом из цикла событий.

    ⚠ Зачем это публично. `asyncio.run()` закрывает цикл сразу после корутины, а воркеры
    живут дольше: их транспорт привязан к циклу, и сборщик мусора потом сыплет «Event loop
    is closed» из недр asyncio. Пользователь видит непонятную ошибку в чужом коде и не
    понимает, при чём тут он.

    Перехватить `loop.close` не выйдет: `asyncio.run` гасит транспорты раньше, чем зовёт
    закрытие, — проверено. Поэтому закрытие явное.

    Забыли позвать — не катастрофа: процессы всё равно умрут вместе с хозяином (воркер
    следит за номером родителя), и шум пойдёт только в конце программы."""
    p, _ = _асинхронный.забрать()
    if p is not None:
        await p.close()


def _guard_not_in_event_loop(имя_функции):
    """Синхронный вызов изнутри работающего цикла событий — внятная ошибка, НЕ зависание.

    ⚠ Это самая частая беда асинхронного кода, и проявляется она зависанием, если не
    позаботиться: в C# `.Wait()` внутри асинхронного метода даёт взаимоблокировку, в Python
    `asyncio.run` внутри работающего цикла бросает невнятное «asyncio.run() cannot be called
    from a running event loop».

    Ситуация нередкая: система вызывающего асинхронная, а кто-то по привычке зовёт
    синхронный `run`.

    **Не выкручиваемся.** Не заводим вложенный цикл, не уводим в поток тайком — просто
    говорим. Тихая попытка спасти здесь хуже громкого отказа: она даёт трудноуловимые
    зависания, которые проявятся у пользователя, а не в тестах."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return                    # цикла нет — обычный путь, всё работает
    raise RuntimeError(
        "%s() вызвана изнутри работающего цикла событий. Синхронный вызов здесь "
        "заблокировал бы цикл. Используйте %s_async() и дождитесь её через await."
        % (имя_функции, имя_функции))


def _выполнить_синхронно(имя_функции, source, serotonin, inputs, timeout, mode):
    """Синхронный путь: та же асинхронная работа, исполненная блокирующим вызовом двери.

    Двери без `run_blocking` синхронный путь недоступен — внятный отказ, а не обход двери."""
    from .host import HostMethods
    дверь = _host_mod.get_host()
    выполнить = getattr(дверь, "run_blocking", None)
    if выполнить is None or getattr(type(дверь), "run_blocking", None) is HostMethods.run_blocking:
        raise RuntimeError(
            "%s(): подставленная дверь хоста не умеет блокирующий вызов (run_blocking), "
            "синхронный путь недоступен. Используйте %s_async() или добавьте run_blocking "
            "в дверь." % (имя_функции, имя_функции))

    async def задача():
        пул = _синхронный.получить()
        return await пул.submit(source, serotonin, inputs, timeout=timeout, mode=mode)
    return выполнить(задача())


def set_host(methods):
    """Подставить свою дверь хоста. `None` — вернуть дверь по умолчанию.

    Контракт — `HostMethods` (`host.py`): шесть методов процессов, `worker_launch`,
    `monotonic`, `sleep`, `wait_for`, `start_background`, `make_condition`, `at_exit` и
    необязательный `run_blocking` (без него недоступен синхронный путь). Зовётся один раз, до
    первого запуска: уже созданный пул остаётся на прежней двери, пока жив его цикл событий."""
    _host_mod.set_host(methods)


def get_host():
    """Текущая дверь хоста."""
    return _host_mod.get_host()


def set_process_io(methods):
    """Подставить свою реализацию запуска процессов. `None` — вернуть поведение по умолчанию.

    Нужна тем, у кого всякое обращение к внешней среде идёт через собственный механизм —
    учёт, политика, журнал. Библиотека, зовущая `subprocess` мимо него, становится
    неуправляемой: процессы появляются вне учёта.

    Ожидается объект с методами (наследовать `ProcessIOMethods` не обязательно, зовётся по
    именам):

        async spawn(command, env) -> handle
        async write(handle, data)
        async read_stdout(handle, size) -> bytes     b"" означает «канал закрыт»
        async read_stderr(handle, size) -> bytes     диагностика, НЕ протокол
             is_alive(handle) -> bool                синхронный: ждать нечего
        async kill(handle)

    Зовётся один раз при настройке. На уже запущенные процессы не влияет: они продолжают
    работать через ту реализацию, которой были созданы, — иначе дескрипторы, выданные одной
    реализацией, попали бы в другую.

    ⚠ `read_stdout` обязан ЖДАТЬ, пока процесс жив и данных нет, и возвращать `b""` только
    когда канал действительно закрыт. Разница принципиальная: закрытый канал означает крах
    воркера, а молчание живого — зависание, и реакции на них разные.

    Подменяет только запуск процессов; остальная дверь хоста (`set_host`) остаётся прежней.
    """
    _process_io.set_process_io(methods)


def get_process_io():
    """Текущая реализация запуска процессов: подставленная или дверь хоста."""
    return _process_io.get_process_io()


def _shutdown():
    """Закрыть синхронный пул и отвязать асинхронный (вызывается при завершении процесса;
    тесты могут звать вручную)."""
    _асинхронный.забрать()
    p, дверь = _синхронный.забрать()
    if p is None:
        return

    async def закрыть():
        await дверь.wait_for(p.close(), 10)
    try:
        дверь.run_blocking(закрыть())
    except Exception:                                          # noqa: BLE001
        _kill_orphans(p)               # цикл недоступен — снять простаивающих синхронно


def _разобрать(source, serotonin, inputs, DANGER_run_in_current_process, timeout=None):
    """Принять ЛИБО объект параметров, ЛИБО россыпь аргументов.

    Оба вызова оставлены сознательно. У Light аргументов немного — четыре против четырнадцати
    у Heavy, — и `run("2 + 2", 1_000_000)` читается лучше, чем сборка объекта ради двух
    значений. Объект нужен там, где настройки постоянны и гоняется много скриптов.

    Убрать простой вызов значило бы сломать всех, кто уже пользуется библиотекой, ради
    удобства, которое при четырёх аргументах не нужно."""
    if isinstance(source, TyphonLightRunParameters):
        # Второй аргумент при объекте — почти наверняка недосмотр: человек собрал параметры
        # и по привычке дописал запас. Молча проигнорировать нельзя, он будет уверен, что
        # запас именно такой.
        if serotonin is not None or inputs is not None or DANGER_run_in_current_process:
            raise TypeError(
                "передан TyphonLightRunParameters и одновременно отдельные аргументы. "
                "Всё уже задано в объекте — уберите лишнее или соберите новый объект "
                "через with_source()/with_inputs()")
        p = source
        return (p.source, p.serotonin, p.inputs, p.DANGER_run_in_current_process, p.timeout)
    if serotonin is None:
        raise TypeError("run(): нужен запас серотонина — вторым аргументом или в "
                        "TyphonLightRunParameters")
    return (source, serotonin, inputs, DANGER_run_in_current_process, timeout)


def run(source, serotonin=None, inputs=None, DANGER_run_in_current_process=False):
    """Запустить исходник Typhon. По умолчанию — в ОТДЕЛЬНОМ процессе (рубеж изоляции).

    Два способа вызова, оба рабочие:

        run("2 + 2", 1_000_000)                         россыпью — когда параметров мало
        run(TyphonLightRunParameters(...))              объектом — когда их много и они
                                                        постоянны, а меняется скрипт

    serotonin — запас (целое, помещается в 32 бита); inputs — словарь входных данных или None;
    DANGER_run_in_current_process=True — гнать в текущем процессе, без изоляции.
    Возвращает RunResult.
    """
    source, serotonin, inputs, в_текущем, timeout = _разобрать(
        source, serotonin, inputs, DANGER_run_in_current_process)
    check_serotonin_transportable(serotonin)
    if в_текущем:
        return __run_internal(source, serotonin, inputs)     # цикл не нужен: работы в нём нет
    _guard_not_in_event_loop("run")
    return _выполнить_синхронно("run", source, serotonin, inputs, timeout, "run")


async def run_async(source, serotonin=None, inputs=None, on_output=None):
    """Асинхронный запуск в отдельном процессе. Принимает и объект параметров, и россыпь.

    `on_output(текст)` — обработчик печати скрипта. Зовётся ПО МЕРЕ ПОСТУПЛЕНИЯ, пока скрипт
    ещё работает: у скрипта нет консоли, и `print` для него — единственное отладочное
    средство. Показать его человеку в конце прогона значит не показать вовсе, если прогон
    идёт минуту.

    Накопленное всё равно приедет в `RunResult.output` — обработчик не заменяет его, а
    опережает. К возврату обработчик получил всю печать задачи: хозяин дочитывает stderr до
    рамки «конец вывода задачи» (письмо модулей 12.11 — раньше печать терялась, если
    результат приходил первым).

    Исключение обработчика не глотается: первое запоминается, обработчик больше не зовётся,
    а исключение поднимается отсюда, когда задача доведена. Так же — исключение `read_stderr`
    двери у живого процесса. Ошибка хоста — баг хоста, и её надо видеть.

    Запуск в текущем процессе асинхронно не поддерживаем — там нечего ждать."""
    source, serotonin, inputs, в_текущем, timeout = _разобрать(
        source, serotonin, inputs, False)
    if в_текущем:
        raise ValueError("run_async: DANGER_run_in_current_process не имеет смысла в "
                         "асинхронном вызове — в текущем процессе нечего ждать. "
                         "Используйте run() с этим флагом.")
    check_serotonin_transportable(serotonin)
    return await _get_async_pool().submit(source, serotonin, inputs, timeout=timeout,
                                          на_вывод=on_output)


def analyze(source, serotonin, DANGER_run_in_current_process=False):
    """Статический анализ имён ДО запуска (в ОТДЕЛЬНОМ процессе, как и выполнение).

    Возвращает AnalyzeResult: .reads / .assigns / .free (внешние имена для хоста) / .uses_dynamic
    (если поднят — free неполон, см. документацию). Парсит исходник, дерево после анализа выбрасывается.
    DANGER_run_in_current_process=True — анализ в текущем процессе, без рубежа изоляции.
    """
    check_serotonin_transportable(serotonin)
    if DANGER_run_in_current_process:
        return _analyze_internal(source, serotonin)
    _guard_not_in_event_loop("analyze")
    rr = _выполнить_синхронно("analyze", source, serotonin, None, None, "analyze")
    return _runresult_to_analyze(rr)


async def analyze_async(source, serotonin):
    """Асинхронный статический анализ в отдельном процессе."""
    check_serotonin_transportable(serotonin)
    rr = await _get_async_pool().submit(source, serotonin, None, mode="analyze")
    return _runresult_to_analyze(rr)
