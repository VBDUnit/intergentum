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
путь недоступен. Прежнего пула на потоках (`pool/pool.py`, `pool/process.py`) больше нет — как
у TyphonLight 0.6.x.
"""

import asyncio

from .config import check_serotonin_transportable, SEROTONIN_CAP
from .evaluator import __run_internal, RunResult
from .analyze import _analyze_internal, _runresult_to_analyze, AnalyzeResult
from .pool.async_pool import AsyncWorkerPool
from .run_params import TyphonHeavyRunParameters, проверить_параметры
from .values import DANGER_facade as _facade
from . import host as _host_mod


class _Слот(object):
    """Пул, привязанный к циклу событий.

    Привязка обязательна: условие внутри пула принадлежит тому циклу, в котором создано, и
    попытка использовать его из другого цикла даёт трудноуловимые зависания. Цикл сменился —
    заводим новый пул, а воркеров старого снимаем сразу (см. `_kill_orphans`). Зовётся изнутри
    работающего цикла.

    Пул создаётся с ДЕЙСТВУЮЩЕЙ настройкой (`configure`) и на текущей двери."""

    def __init__(self):
        self.pool = None
        self.loop = None
        self.door = None
        self._закрытия = {}

    def сменить_настройки(self):
        """Старый пул перестаёт выдаваться сразу. В своём цикле он закрывается через
        прежнюю дверь, включая возврат занятых воркеров. Синхронно ждать здесь нельзя."""
        пул, дверь, цикл = self.забрать()
        if пул is None:
            return
        try:
            текущий = asyncio.get_running_loop()
        except RuntimeError:
            текущий = None
        if цикл is not текущий:
            _kill_orphans(пул)
            return

        async def закрыть():
            try:
                await пул.close()
            finally:
                self._закрытия.pop(пул, None)

        работа = закрыть()
        self._закрытия[пул] = (цикл, None)
        try:
            задача = дверь.start_background(работа, "typhon-heavy: закрытие прежнего пула")
        except BaseException:
            работа.close()
            self._закрытия.pop(пул, None)
            self.pool, self.door, self.loop = пул, дверь, цикл
            raise
        if пул in self._закрытия:
            self._закрытия[пул] = (цикл, задача)

    async def закрыть(self):
        пул, _, _ = self.забрать()
        if пул is not None:
            await пул.close()
        текущий = asyncio.get_running_loop()
        for старый, (цикл, задача) in list(self._закрытия.items()):
            if цикл is текущий:
                await задача
            elif цикл.is_closed():
                self._закрытия.pop(старый, None)
                _kill_orphans(старый)

    def получить(self):
        текущий = asyncio.get_running_loop()
        if self.pool is None or self.loop is not текущий:
            if self.pool is not None:
                # Цикл сменился: старый пул к нему привязан и работать уже не может. Его
                # воркеров снимаем СЕЙЧАС — иначе процессы остаются жить, а их транспорт
                # умер вместе с прежним циклом.
                _kill_orphans(self.pool)
            дверь = _host_mod.get_host()
            self.pool = AsyncWorkerPool(
                max_workers=_НАСТРОЙКА["max_workers"], task_timeout=_НАСТРОЙКА["task_timeout"],
                core_request_timeout=_НАСТРОЙКА["core_request_timeout"], host=дверь)
            self.loop = текущий
            self.door = дверь
            _уборка_при_завершении(дверь)
        return self.pool

    def забрать(self):
        """Отвязать пул и вернуть тройку (пул, дверь, цикл)."""
        пул, дверь, цикл = self.pool, self.door, self.loop
        self.pool = self.loop = self.door = None
        return пул, дверь, цикл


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
    """Снять воркеров пула, чей цикл событий уже мёртв, — синхронно, минуя протокол.

    Асинхронно их не снять: цикла, в котором они живут, больше нет. Зовётся необязательный
    метод `kill_now(handle)` той реализации запуска, которой воркер создан; у реализации по
    умолчанию он есть. Нет метода — воркер остаётся на попечение своего сторожа: он завершается
    вместе с хозяином.

    ⚠ Было: здесь звался `worker.kill_sync()`, которого у асинхронного воркера нет. Ошибка
    глоталась, и процессы оставались жить. Как у TyphonLight."""
    for worker in list(getattr(pool, "_free", ())):
        handle = getattr(worker, "handle", None)
        снять = getattr(getattr(worker, "_io", None), "kill_now", None)
        if handle is not None and снять is not None:
            try:
                снять(handle)
            except Exception:                                    # noqa: BLE001
                pass
    pool._free = []


# ─────────────────────── НАСТРОЙКА ПУЛА И ТАЙМАУТОВ ───────────────────────
#
# ⚠ Раньше три числа были зашиты намертво и дотянуться до них было неоткуда:
#
#     размер пула            16 воркеров
#     таймаут задачи         300 секунд
#     таймаут обработчика    30 секунд
#
# Хост, у которого своя нагрузка, не мог сказать об этом вовсе. А нагрузка разная: сервис на
# восьми ядрах и машина на тридцати двух хотят разного числа воркеров; интерактивный запрос
# хочет быстрый отказ, пакетная обработка — долгое ожидание.
_НАСТРОЙКА = {
    "max_workers": 16,
    # 15 минут (0.11.1; было 5): скрипт в среде идёт в сотни раз медленнее CPython, и при
    # 5 минутах сторож снимал задачу раньше, чем у неё кончался серотонин.
    "task_timeout": 900.0,
    "core_request_timeout": 30.0,
    # Пределы памяти воркера: мягкий монитор пика RSS и надбавка для жёсткой стены ядра.
    # Значения по умолчанию берутся из конфига, чтобы не разойтись с ним.
    "memory_cap_mb": None,
    "memory_hard_headroom_mb": None,
}


def _подхватить_память_из_конфига():
    from . import config as _config
    _НАСТРОЙКА["memory_cap_mb"] = _config.MEMORY_CAP_MB
    _НАСТРОЙКА["memory_hard_headroom_mb"] = _config.MEMORY_HARD_HEADROOM_MB


_подхватить_память_из_конфига()


def configure(max_workers=None, task_timeout=None, core_request_timeout=None,
              memory_cap_mb=None, memory_hard_headroom_mb=None):
    """Настроить пределы. Зовётся один раз при старте, до первой задачи.

        typhon_heavy.configure(max_workers=32, task_timeout=60.0)

    ⚠ **Пулы сбрасываются**: живые воркеры созданы со старыми пределами, и оставить их значило
    бы получить дерево, где часть задач идёт по новым правилам, а часть по старым — причём
    непредсказуемо, в зависимости от того, какой воркер свободен.

    Возвращает действующие значения — чтобы можно было проверить, что применилось, а не
    надеяться.
    """
    if max_workers is not None:
        if isinstance(max_workers, bool) or not isinstance(max_workers, int):
            raise ValueError("max_workers — целое число воркеров")
        if max_workers < 1:
            raise ValueError(
                "max_workers должен быть не меньше единицы, получено %d. Ноль означал бы "
                "пул, который никогда никого не запустит" % max_workers)
        _НАСТРОЙКА["max_workers"] = max_workers

    for имя, значение in (("task_timeout", task_timeout),
                          ("core_request_timeout", core_request_timeout)):
        if значение is None:
            continue
        if isinstance(значение, bool) or not isinstance(значение, (int, float)):
            raise ValueError("%s — число секунд" % имя)
        if значение <= 0:
            raise ValueError(
                "%s должен быть положительным, получено %r. Ноль означал бы «не ждать "
                "вовсе»" % (имя, значение))
        _НАСТРОЙКА[имя] = float(значение)

    # ⚠ ПАМЯТЬ. Обе меры — жёсткая стена (`RLIMIT_AS` на Linux, Job Object на
    # Windows) и мягкий монитор пика RSS — были зашиты в `config.py` и снаружи не задавались.
    #
    # Ставим в конфиг напрямую, потому что воркер читает именно его при старте:
    # `limits.install_in_worker()` зовёт `config.memory_cap_mb()`. Класть значение во второе
    # место означало бы два источника правды об одном пределе.
    #
    # `0` — законное значение и означает «памятный потолок выключен»: так уже устроен
    # `memory_cap_mb()`, и менять эту семантику ради единообразия с таймаутами нельзя —
    # выключить потолок должно быть можно.
    from . import config as _config
    for имя, значение, поле in (("memory_cap_mb", memory_cap_mb, "MEMORY_CAP_MB"),
                                ("memory_hard_headroom_mb", memory_hard_headroom_mb,
                                 "MEMORY_HARD_HEADROOM_MB")):
        if значение is None:
            continue
        if isinstance(значение, bool) or not isinstance(значение, int):
            raise ValueError("%s — целое число мегабайт" % имя)
        if значение < 0:
            raise ValueError(
                "%s не может быть отрицательным, получено %d. Ноль означает «потолок "
                "выключен»" % (имя, значение))
        setattr(_config, поле, значение)
        _НАСТРОЙКА[имя] = значение

    _сбросить_пулы()
    return dict(_НАСТРОЙКА)


def get_configuration():
    """Действующие пределы. Копия, а не сам словарь: правка мимо `configure` не сбросила бы
    пулы, и настройка разъехалась бы с живыми воркерами."""
    return dict(_НАСТРОЙКА)


def set_pool_limits(max_workers):
    """Только размер пула. Отдельным именем, потому что его меняют чаще прочего."""
    return configure(max_workers=max_workers)


def set_timeouts(task_timeout=None, core_request_timeout=None):
    """Только таймауты."""
    return configure(task_timeout=task_timeout, core_request_timeout=core_request_timeout)


def set_memory_limits(cap_mb=None, hard_headroom_mb=None):
    """Пределы памяти воркера: мягкий монитор пика RSS и надбавка для жёсткой стены.

        typhon_heavy.set_memory_limits(cap_mb=4096)        4 ГБ мягкий, 5 ГБ жёсткий
        typhon_heavy.set_memory_limits(cap_mb=0)           потолок выключен

    Обе меры законны для Typhon, потому что он всегда работает в отдельном процессе:
    жёсткая стена — `RLIMIT_AS` на Linux и Job Object на Windows, мягкий монитор —
    опрос пика RSS.
    """
    return configure(memory_cap_mb=cap_mb, memory_hard_headroom_mb=hard_headroom_mb)


def set_process_io(methods):
    """Подставить свою реализацию запуска процессов. `None` — вернуть поведение по умолчанию.

    Действует на ВСЕ входы, которые запускают исполнителей: `run`, `analyze`, `catalog` и их
    асинхронные пары. Было: синхронный пул запускал исполнителей через `subprocess.Popen`
    сам, и подставленная реализация (даже отказывающая в запуске) на синхронный `run` не
    действовала.

    Синхронный путь идёт через асинхронный пул на цикле `run_blocking` двери хоста: методы
    реализации асинхронные, и звать их больше неоткуда. Поэтому реализация не должна быть
    привязана к циклу событий вызывающего — её методы могут исполняться и на этом цикле.

    Подменяет только запуск процессов; остальная дверь хоста (`set_host`) остаётся прежней.

    Зовётся один раз при настройке. На уже запущенные процессы не влияет: они продолжают
    работать через ту реализацию, которой были созданы, — иначе дескрипторы, выданные одной
    реализацией, попали бы в другую. Синхронный пул при этом закрывается: простаивающие
    исполнители снимаются, занятые доделывают свою задачу, а следующая задача пойдёт через
    новую реализацию.
    """
    from .pool import process_io as _pio
    _pio.set_process_io(methods)
    _shutdown()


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
    await _асинхронный.закрыть()


def set_host(methods):
    """Подставить свою дверь хоста. `None` — вернуть дверь по умолчанию.

    Контракт — `HostMethods` (`host.py`): шесть методов процессов, `worker_launch`,
    `monotonic`, `sleep`, `wait_for`, `start_background`, `make_condition`, `at_exit` и
    необязательные `run_blocking` (без него недоступен синхронный путь), `call_blocking` и
    `kill_now`. Зовётся один раз, до первого запуска.

    ⚠ **Пулы сбрасываются**, как при `set_process_io`: живые исполнители запущены через
    прежнюю дверь, и её дескрипторы новой двери не понятны."""
    _сбросить_пулы()
    _host_mod.set_host(methods)


def get_host():
    """Текущая дверь хоста."""
    return _host_mod.get_host()


def _сбросить_пулы():
    """Снять воркеров ОБОИХ пулов: они не знают про новый белый список каталогов.

    ⚠ Белые списки едут воркеру в окружении при запуске (`worker_env`), а воркер — отдельный
    процесс: свой список у него пуст. Объявили каталог после того, как воркер поднялся, — он
    об этом не узнает никогда, и загрузка откажет с текстом «вне разрешённых каталогов». То
    есть причина будет выглядеть совсем иначе, чем есть.

    Раньше сбрасывался только синхронный пул. После разворота асинхронный стал настоящим — и
    оказался незакрытым: `run_async` продолжал брать воркеров со старым окружением. Поймано
    подставленным интерфейсом на первом же прогоне с фасадом.

    У живого цикла есть своя уборка. Дождаться её можно через `aclose()`.
    """
    _shutdown()
    _асинхронный.сменить_настройки()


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


def _выполнить_синхронно(имя_функции, фабрика):
    """Синхронный путь: та же асинхронная работа, исполненная блокирующим вызовом двери.

    `фабрика(пул)` — корутина, которую надо дождаться на пуле синхронного пути. Пул живёт на
    цикле `run_blocking` двери между вызовами и создаётся там с действующей настройкой.

    Двери без `run_blocking` синхронный путь недоступен — внятный отказ, а не обход двери."""
    дверь = _host_mod.get_host()
    if not _host_mod.has_method(дверь, "run_blocking"):
        raise RuntimeError(
            "%s(): подставленная дверь хоста не умеет блокирующий вызов (run_blocking), "
            "синхронный путь недоступен. Используйте %s_async() или добавьте run_blocking "
            "в дверь." % (имя_функции, имя_функции))

    async def задача():
        return await фабрика(_синхронный.получить())
    return дверь.run_blocking(задача())


class _СинхронныйПул(object):
    """Синхронный вход в пул синхронного пути: `submit` блокирует до результата.

    Заведён для того, чтобы у хостового кода и тестов был тот же вход, что у прежнего пула на
    потоках (`submit(...)`), но работа шла через дверь — `run_blocking`."""

    def submit(self, source, serotonin, inputs=None, timeout=None, mode="run",
               creates=None, options=None, on_core_request=None):
        """Прогнать задачу. Всегда возвращает RunResult, наружу не бросает."""
        def через(пул):
            return пул.submit(source, serotonin, inputs, timeout=timeout, mode=mode,
                              creates=creates, options=options,
                              on_core_request=on_core_request)
        return _выполнить_синхронно("run", через)

    def stats(self):
        return _выполнить_синхронно("run", lambda пул: пул.stats())


def _get_pool():
    """Синхронный вход в пул (см. `_СинхронныйПул`)."""
    return _СинхронныйПул()


def _shutdown():
    """Закрыть синхронный пул и отвязать асинхронный (вызывается при завершении процесса;
    тесты могут звать вручную)."""
    p, дверь, _цикл = _синхронный.забрать()
    if p is None:
        return

    async def закрыть():
        await дверь.wait_for(p.close(), 10)
    try:
        дверь.run_blocking(закрыть())
    except Exception:                                          # noqa: BLE001
        _kill_orphans(p)               # цикл недоступен — снять простаивающих синхронно


class Create:
    """Инструкция создать экземпляр фасада — **не объект, а указание его создать**.

    Живой объект в `run` не передаётся: Typhon исполняется в отдельном процессе, у которого
    своя память, и класс по каналу не проедет. Через шлюз едет пара `(имя_типа, псевдоним)`,
    и больше ничего; воркер подставит свой `Milieu` и создаст экземпляр у себя.

    Псевдоним задаётся ЗДЕСЬ, при передаче, а не в классе. Иначе несколько имён над одной
    реализацией невозможны, а `Image` и `PIL` над одним фасадом — норма.
    """

    __slots__ = ("type_name", "alias")

    def __init__(self, type_name, alias):
        if not isinstance(type_name, str) or not type_name:
            raise ValueError("имя типа должно быть непустой строкой")
        if not isinstance(alias, str) or not alias:
            raise ValueError("псевдоним должен быть непустой строкой")
        self.type_name = type_name
        self.alias = alias

    def __repr__(self):
        return "create(%r, as_=%r)" % (self.type_name, self.alias)


def create(type_name, as_=None, facade=None):
    """Инструкция создать экземпляр типа и отдать скрипту под именем `as_`.

        typhon_heavy.run(code, serotonin, values=[
            create("PillowFacade", as_="Image"),
            create("PillowFacade", as_="PIL"),     # несколько псевдонимов — норма
            create("Font", as_="f", facade="docs"),   # тип одного имени у двух фасадов
        ])

    Без `as_` именем становится само имя типа.

    `facade` (0.11.0) — имя фасада, чей это тип. Нужно, только когда тип с таким именем класса
    есть у нескольких фасадов, выданных прогону: без него это ошибка настройки (`host_setup`).
    Едет ключом «фасад/тип» — тем же, по которому тип записан в реестре.

    ⚠ «Не назвали» и «назвали мусором» — разные вещи. `as_=None` и `as_=""` означают первое
    и дают имя типа; любое другое не-строковое значение отвергается. Раньше здесь стояло
    `as_ or type_name`, и пустой список молча превращался в имя типа — то есть явная ошибка
    вызывающего проходила незамеченной.
    """
    if facade is not None and (not isinstance(facade, str) or not facade or "/" in facade):
        raise ValueError("facade — имя фасада, непустая строка без '/'")
    if not isinstance(type_name, str) or not type_name or "/" in type_name:
        raise ValueError("имя типа должно быть непустой строкой без '/'")
    if as_ is not None and not isinstance(as_, str):
        raise ValueError("псевдоним должен быть строкой")
    ключ = type_name if facade is None else "%s/%s" % (facade, type_name)
    return Create(ключ, as_ or type_name)


def _разобрать_значения(values, inputs):
    """Разделить `values` на простые входы и инструкции создать.

    Хозяин передаёт их одним списком, потому что для него это одно и то же — «что видно
    скрипту». Внутри же пути разные: простое значение едет через шлюз копией, инструкция
    создать превращается в объект уже в воркере.
    """
    входы = dict(inputs) if inputs else {}
    создания = []
    for элемент in (values or []):
        if isinstance(элемент, Create):
            создания.append((элемент.type_name, элемент.alias))
            continue
        if not (isinstance(элемент, (tuple, list)) and len(элемент) == 2):
            raise ValueError("элемент values — либо create(...), либо пара (имя, значение)")
        имя, значение = элемент
        if not isinstance(имя, str) or not имя:
            raise ValueError("имя входа должно быть непустой строкой")
        входы[имя] = значение
    # Псевдоним, совпавший с именем входа, — молчаливая подмена: скрипт написал бы `Image`,
    # а получил число. Ловим здесь, до отправки.
    for имя_типа, псевдоним in создания:
        if псевдоним in входы:
            raise ValueError(
                "псевдоним %r совпадает с именем входного значения: под одним именем не "
                "может быть и данных, и объекта" % псевдоним)
    return (входы or None), создания


def _нормализовать_фасады(facade_module):
    """Путь или список путей → список. Один и тот же разбор во всех входах."""
    if facade_module is None:
        return None
    return [facade_module] if isinstance(facade_module, str) else list(facade_module)


def _собрать_параметры(multiplier, cortisol_cap, пути, в_текущем_процессе):
    """Параметры прогона в словарь для кадра. Только известные ключи, только простые типы.

    Форма уже проверена (`проверить_параметры`); здесь — белые списки каталогов, которые
    зависят от настройки процесса на момент запуска.
    """
    параметры = {}
    if multiplier is not None:
        параметры["multiplier"] = float(multiplier)
    if cortisol_cap is not None:
        параметры["cortisol_cap"] = cortisol_cap
    # ⚠ ПУСТОЙ СПИСОК ЗАКОНЕН и означает «объявлено ничего» — не видно ни одного пакета.
    #
    #     facade_module=None    в текущем процессе — ограничения нет (видно всё, что хост
    #                           зарегистрировал у себя); в исполнителе — то же, что []
    #     facade_module=[]      объявлено ничего — НЕ ВИДНО НИЧЕГО
    #     facade_module=[A]     виден только пакет A
    #
    # ⚠ В исполнителе `None` превращается в `[]`. Было: `None` уезжал как есть, и задача
    # видела все типы, загруженные в исполнитель ПРЕДЫДУЩИМИ задачами (реестр типов
    # процессный и переживает задачу), а на свежем исполнителе — ни одного. Результат
    # вызова зависел от того, какой процесс достался задаче. Хост в исполнителе ничего не
    # регистрирует, поэтому «все типы процесса» для честного свежего исполнителя — это
    # пустой набор, и теперь так для любого.
    if пути is None and not в_текущем_процессе:
        пути = []
    if пути is not None:
        # Путь проверяется и ЗДЕСЬ, и в воркере — это перекрытие страховок, а не двойная
        # работа. Здесь отказ приходит сразу и с понятным текстом, не сделав круга через
        # границу процессов; там — потому что воркер не имеет права полагаться на то, что
        # за него уже проверили.
        from .values import DANGER_factory as _factory
        for путь in пути:
            _factory.ensure_path_allowed(путь)
        параметры["facade_module"] = list(пути)
    return параметры


def _собрать_параметры_фс(core_module, fs_rules, fs_base, link_mode, link_exceptions):
    """Параметры файлового доступа для кадра.

    ⚠ Смысла правил интерпретатор не разбирает: что значит `hide_and_deny` и кто кого
    перебивает, знает слой в файловом интерфейсе. Форма и согласованность (ядро и правила
    вместе, правила с рабочим каталогом) проверены `проверить_параметры`.
    """
    if core_module is None:
        return {}
    from .values import DANGER_factory as _factory
    # Путь проверяется и ЗДЕСЬ, до отправки, и в воркере при загрузке: перекрытие страховок.
    # Здесь отказ приходит сразу и с понятным текстом, не сделав круга через границу
    # процессов.
    _factory.ensure_core_allowed(core_module)
    параметры = {"core_module": core_module,
                 "fs_rules": [list(п) for п in fs_rules],
                 "fs_base": fs_base}
    # Режим ссылок едет только не умолчанием, список — только непустым: прогон по умолчанию
    # шлёт прежний кадр, а исполнитель собирает слой прежним вызовом.
    if link_mode != "deny":
        параметры["link_mode"] = link_mode
    if link_exceptions:
        параметры["link_exceptions"] = list(link_exceptions)
    return параметры


def allow_core_directory(path):
    """Разрешить воркеру загружать ядра ФС из этого каталога.

    Отдельный список от каталогов фасадов: ядро ФС и фасад — разные вещи по назначению и по
    тому, кто их пишет. Смешав, дали бы одному право подсунуть другое.
    """
    from .values import DANGER_factory as _factory
    полный = _factory.allow_core_directory(path)
    _сбросить_пулы()
    return полный


def set_provider_settings(block):
    """Объявить настройки модулей-поставщиков: байты 078 `{модуль: {секция: {ключ: значение}}}`.

    В исполнителе фасады читают их модулем `provider_settings`:
    `provider_settings.get("images")` → секции модуля (нет поставщика — `{}`),
    `provider_settings.SETTINGS` — всё, только для чтения. `None` снимает настройки.

    Блок проверяется здесь, при объявлении: читается как 078, вид — словари трёх уровней со
    строковыми ключами и простыми значениями. Ошибка приходит хозяину (`ValueError`), а не
    крахом исполнителя на подъёме.

    ⚠ **Закрывает пул**, как смена белых списков: блок едет исполнителю при запуске, и
    поднятый раньше о новых значениях не узнает. Исполнители, поднятые после, видят новый блок.
    """
    from . import provider_settings as _настройки
    if block is not None:
        _настройки.разобрать(block, _читатель_078())
    _настройки.объявить(block)
    _сбросить_пулы()


def get_provider_settings():
    """Объявленный блок настроек поставщиков (байты 078) или `None`."""
    from . import provider_settings as _настройки
    return _настройки.блок()


def _читатель_078():
    """Функция «байты 078 → значение»."""
    from . import serial078
    return serial078.loads


def _умножить_запас(serotonin, multiplier):
    """Запас серотонина с учётом множителя.

    Множитель поднимает ОБА гормона. Здесь — серотонин; потолок кортизола умножается на
    стороне прогона, где создаётся `Milieu`. Разносить их по разным местам пришлось потому,
    что серотонин обязан быть умножен ДО отправки: он едет в заголовке кадра и тратится уже
    на упаковку.

    ⚠ Потолок `SEROTONIN_CAP` (10⁹) ограничивает ПОДЪЁМ множителем, а не запас, который
    вызывающий задал сам. Было: `min(запас × множитель, 10⁹)`, и `run(..., 2·10⁹,
    multiplier=1)` получал 10⁹ — вдвое меньше, чем без множителя. Запас без множителя
    ограничен только транспортом (2³²−1); множитель не может поднять его выше 10⁹, но и
    срезать заданное не вправе.

        запас 5·10⁸,  множитель 10    → 10⁹       подъём упёрся в потолок
        запас 2·10⁹,  множитель 2     → 2·10⁹     поднимать некуда, срезать нельзя
        запас 2·10⁹,  множитель 0.25  → 5·10⁸     уменьшение не ограничено
    """
    if multiplier is None or serotonin == 0:
        return serotonin
    увеличенный = int(serotonin * multiplier)
    return max(1, min(увеличенный, max(serotonin, SEROTONIN_CAP)))


# Поля прогона и их значения по умолчанию — одни на `run` и `run_async`.
_УМОЛЧАНИЯ = {
    "serotonin": None, "inputs": None, "values": None, "multiplier": None,
    "cortisol_cap": None, "facade_module": None, "core_module": None, "fs_rules": None,
    "fs_base": None, "link_mode": "deny", "link_exceptions": None,
    "on_core_request": None, "timeout": None, "run_in_current_process": False,
    "script_files": False, "allow_del": True,
}


def _развернуть(source, явные):
    """Принять ЛИБО объект параметров, ЛИБО россыпь аргументов — и вернуть словарь полей.

    Объект вместе с отдельными аргументами — `TypeError`, как у TyphonLight: человек собрал
    параметры и по привычке дописал запас. Молча проигнорировать нельзя — он будет уверен,
    что запас именно такой.
    """
    if isinstance(source, TyphonHeavyRunParameters):
        лишние = sorted(имя for имя, значение in явные.items()
                        if значение is not _УМОЛЧАНИЯ[имя])
        if лишние:
            raise TypeError(
                "передан TyphonHeavyRunParameters и одновременно отдельные аргументы (%s). "
                "Всё уже задано в объекте — уберите лишнее или соберите новый объект через "
                "with_source()/replace()" % ", ".join(лишние))
        поля = {имя: getattr(source, имя) for имя in _УМОЛЧАНИЯ}
        поля["source"] = source.source
        return поля
    поля = dict(явные)
    поля["source"] = source
    return поля


def _подготовить(поля, on_output=None):
    """Проверить поля (той же функцией, что и объект) и собрать всё для отправки.

    Возвращает (запас, входы, создания, параметры прогона).
    """
    пути = проверить_параметры(
        source=поля["source"], serotonin=поля["serotonin"], inputs=поля["inputs"],
        values=поля["values"], multiplier=поля["multiplier"],
        cortisol_cap=поля["cortisol_cap"], facade_module=поля["facade_module"],
        core_module=поля["core_module"], fs_rules=поля["fs_rules"],
        fs_base=поля["fs_base"], on_core_request=поля["on_core_request"],
        run_in_current_process=поля["run_in_current_process"], timeout=поля["timeout"],
        on_output=on_output, script_files=поля["script_files"],
        allow_del=поля["allow_del"], link_mode=поля["link_mode"],
        link_exceptions=поля["link_exceptions"])
    входы, создания = _разобрать_значения(поля["values"], поля["inputs"])
    параметры = _собрать_параметры(поля["multiplier"], поля["cortisol_cap"], пути,
                                   поля["run_in_current_process"])
    параметры.update(_собрать_параметры_фс(поля["core_module"], поля["fs_rules"],
                                           поля["fs_base"], поля["link_mode"],
                                           поля["link_exceptions"]))
    if поля["script_files"]:
        # Едет в кадре только включённым: выключенный флаг — прежний кадр байт в байт.
        параметры["script_files"] = True
    if not поля["allow_del"]:
        # Едет только ВЫКЛЮЧЕННЫМ: по умолчанию `del` есть, и кадр по умолчанию — прежний.
        параметры["allow_del"] = False
    запас =_умножить_запас(поля["serotonin"], поля["multiplier"])
    check_serotonin_transportable(запас)
    return запас, входы, создания, параметры


def _прогнать_в_текущем(source, запас, входы, создания, параметры, on_core_request):
    """Прогон в текущем процессе, без рубежа изоляции.

    ⚠ Фасады здесь загружаются В ПРОЦЕССЕ ХОСТА — загрузчиком стороны воркера
    (`DANGER_loader`, `external-environment`), лениво. Так и должно быть: `DANGER_` в имени
    флага означает, что рубежа изоляции нет, и дверь хоста этот путь не покрывает."""
    if параметры.get("facade_module"):
        from .values import DANGER_loader as _loader
        from . import provider_settings as _настройки
        # Тот же модуль `provider_settings`, что в исполнителе, — из блока хозяина напрямую.
        _loader.поставить_настройки_поставщиков(_настройки.блок())
        for путь in параметры["facade_module"]:
            _loader.load_facade_module(путь)
    if on_core_request is not None:
        # ⚠ Канал к хосту — прямой вызов обработчика. Было: обработчик в текущем процессе
        # молча игнорировался, ядро получало отказ «канал не подключён», и фасад падал.
        # Канал привязывается к запасу прогона там, где создаётся `Milieu` (`bind`), и
        # платит за обмен так же, как в исполнителе.
        from .core_channel import DirectChannel
        параметры = dict(параметры)
        параметры["_core_channel"] = DirectChannel(
            on_core_request, timeout=_НАСТРОЙКА["core_request_timeout"])
    return __run_internal(source, запас, входы, creates=создания, options=параметры)


def run(source, serotonin=None, inputs=None, DANGER_run_in_current_process=False,
        values=None, multiplier=None, cortisol_cap=None, facade_module=None,
        core_module=None, fs_rules=None, fs_base=None,
        link_mode="deny", link_exceptions=None, on_core_request=None, timeout=None,
        script_files=False, allow_del=True):
    """Запустить исходник Typhon. По умолчанию — в ОТДЕЛЬНОМ процессе (рубеж изоляции).

    `serotonin` — запас (целое от 0 до 2³²−1); `inputs` — словарь входных данных;
    `values` — список пар `(имя, значение)` и инструкций `create(...)`;
    `multiplier` — рычаг вызывающего: поднимает И запас серотонина, И потолок кортизола;
    `cortisol_cap` — потолок памяти прогона в байтах;
    `facade_module` — путь к файлу с фасадами (воркер загрузит его сам);
    `script_files=True` — у скрипта есть `open` и модуль `os`, в пределах правил прогона;
    только вместе с `core_module`, `fs_rules`, `fs_base`;
    `allow_del=False` — убрать у скрипта инструкцию `del` (по умолчанию она есть);
    `link_mode` — ссылки в файлах прогона: `"deny"` (по умолчанию), `"deny_except"` (кроме
    папок `link_exceptions`, и там только на чтение) или `"allow"`;
    `DANGER_run_in_current_process=True` — гнать в текущем процессе, без изоляции.

    Вместо россыпи можно передать один `TyphonHeavyRunParameters`. Проверка у обоих путей
    одна (`run_params.проверить_параметры`).
    """
    поля = _развернуть(source, dict(
        serotonin=serotonin, inputs=inputs, values=values, multiplier=multiplier,
        cortisol_cap=cortisol_cap, facade_module=facade_module, core_module=core_module,
        fs_rules=fs_rules, fs_base=fs_base, link_mode=link_mode,
        link_exceptions=link_exceptions, on_core_request=on_core_request, timeout=timeout,
        run_in_current_process=DANGER_run_in_current_process, script_files=script_files,
        allow_del=allow_del))
    запас, входы, создания, параметры = _подготовить(поля)
    if поля["run_in_current_process"]:
        # Внутрипроцессный путь цикла не трогает — сторож здесь не нужен.
        return _прогнать_в_текущем(поля["source"], запас, входы, создания, параметры,
                                   поля["on_core_request"])
    _guard_not_in_event_loop("run")
    срок = поля["timeout"] if поля["timeout"] is not None else _НАСТРОЙКА["task_timeout"]
    return _get_pool().submit(поля["source"], запас, входы, timeout=срок, creates=создания,
                              options=параметры, on_core_request=поля["on_core_request"])


async def run_async(source, serotonin=None, inputs=None, values=None, multiplier=None,
                    cortisol_cap=None, facade_module=None, core_module=None,
                    fs_rules=None, fs_base=None, link_mode="deny", link_exceptions=None,
                    on_core_request=None, timeout=None, on_output=None, script_files=False,
                    allow_del=True):
    """Асинхронный запуск в отдельном процессе. Принимает те же параметры, что `run`, и
    объект `TyphonHeavyRunParameters`.

    `on_output(кусок)` — обработчик печати скрипта. Зовётся ПО МЕРЕ ПОСТУПЛЕНИЯ, пока скрипт
    ещё работает, в том числе если он потом упадёт: у скрипта нет консоли, и `print` для
    него — единственное отладочное средство. Накопленное всё равно приедет в
    `RunResult.output` — обработчик не заменяет его, а опережает. Передаётся и вместе с
    объектом параметров: `run_async(параметры, on_output=...)`.

    Было: асинхронный пул печать по ходу умел, а этот вход параметра не принимал, и хост
    получал вывод только в конце.

    ⚠ `run_async` принимает объект параметров так же, как `run`: асинхронный путь — не
    урезанный вариант синхронного. Разойдись они в приёме аргументов, канал работал бы
    только на одном из них — что и было: `on_core_request` сюда не передавался вовсе.

    ⚠ **Пул развёрнут.** Асинхронный путь настоящий: процессы и трубы асинхронны по
    природе, и если механизм вызывающего асинхронный, он ложится напрямую, без прослойки из
    потоков.
    """
    поля = _развернуть(source, dict(
        serotonin=serotonin, inputs=inputs, values=values, multiplier=multiplier,
        cortisol_cap=cortisol_cap, facade_module=facade_module, core_module=core_module,
        fs_rules=fs_rules, fs_base=fs_base, link_mode=link_mode,
        link_exceptions=link_exceptions, on_core_request=on_core_request, timeout=timeout,
        run_in_current_process=False, script_files=script_files, allow_del=allow_del))
    if поля["run_in_current_process"]:
        raise ValueError(
            "run_async: запуск в текущем процессе не имеет смысла в асинхронном вызове — "
            "там нечего ждать. Используйте run() с этим флагом")
    запас, входы, создания, параметры = _подготовить(поля, on_output=on_output)
    срок = поля["timeout"] if поля["timeout"] is not None else _НАСТРОЙКА["task_timeout"]
    return await _get_async_pool().submit(поля["source"], запас, входы, timeout=срок,
                                          creates=создания, options=параметры,
                                          on_core_request=поля["on_core_request"],
                                          on_output=on_output)


def analyze(source, serotonin, DANGER_run_in_current_process=False):
    """Статический анализ имён ДО запуска (в ОТДЕЛЬНОМ процессе, как и выполнение).

    Возвращает AnalyzeResult: .reads / .assigns / .free (внешние имена для хоста) / .uses_dynamic
    (если поднят — free неполон, см. документацию) / .functions ({имя: число параметров}) /
    .locals (параметры и локальные функций; в free не входят, как и имена функций).
    Парсит исходник, дерево после анализа выбрасывается.
    DANGER_run_in_current_process=True — анализ в текущем процессе, без рубежа изоляции.
    """
    check_serotonin_transportable(serotonin)
    if DANGER_run_in_current_process:
        # Внутрипроцессный путь цикла не трогает — сторож здесь не нужен.
        return _analyze_internal(source, serotonin)
    # ⚠ Сторож стоял только у `run`, а `analyze` уходил в пул без него: синхронный вызов
    # изнутри цикла дал бы зависание вместо внятной ошибки. Поймано тестом, перенесённым от
    # соседней сессии, — у неё сторож был на обоих входах, а я перенёс только один.
    _guard_not_in_event_loop("analyze")
    rr = _get_pool().submit(source, serotonin, None, mode="analyze")
    return _runresult_to_analyze(rr)


async def analyze_async(source, serotonin):
    """Асинхронный статический анализ в отдельном процессе."""
    check_serotonin_transportable(serotonin)
    rr = await _get_async_pool().submit(source, serotonin, None, mode="analyze")
    return _runresult_to_analyze(rr)


# ───────────────────────── регистрация кастомных типов (Typhon++) ─────────────────────────
#
# ⚠ Регистрация — операция ХОСТА, а не языка. Её зовут из питона, до запуска скрипта.
# Из самого языка сюда дотянуться нельзя: нет `import`, нет имени модуля, нет способа
# получить ссылку на эту функцию. Проверяется тестом.
#
# Реестр типов процессно-глобальный и переживает прогон — типы это КОНФИГУРАЦИЯ процесса.
# Реестр экземпляров, наоборот, живёт ровно прогон и умирает вместе с ним. Два разных
# времени жизни, и путать их нельзя.

_TYPE_REGISTRY = _facade.TypeRegistry()


def get_language_prompt(params=None):
    """Описание ЯЗЫКА для языковой модели: что вообще можно вызвать.

    `params` (0.9.0) — ТЕ ЖЕ параметры, что у запуска: `TyphonHeavyRunParameters` или словарь
    тех же полей. Из них берётся `script_files`: описание прогона с файлами говорит про
    `open`, `os` и раздел FILES, без них — «no open()». И `allow_del` (0.10.0): строка `del`
    в «WHAT IS THERE» есть, только если `del` у прогона есть. Одно поле одного объекта, поэтому
    описание и прогон разойтись не могут. Без параметров — как прогон без файлов.

    ⚠ **Списки собираются из тех же белых списков, по которым язык решает, что существует**
    (`builtins._REGISTRY`, `builtins._MODULES`, диспетчеры модулей). Поэтому промпт не может
    соврать и не может отстать: появится новый модуль — попадёт в текст сам.

    Отдавать его модели надо ВМЕСТЕ с описанием фасадов — см. `get_language_and_facades_prompt`.
    Без него модель судит о языке по описанию библиотеки и делает вывод «модулей нет»: живой
    прогон показал, что так теряется весь `math`, и потеря тихая — скрипт работает, просто
    получается вчетверо длиннее.
    """
    from . import language_prompt as _lang
    return _lang.build(params)


def get_language_and_facades_prompt(params=None, only=None, budget=None, groups=None,
                                    comparisons=False):
    """Язык, потом фасады — основной сценарий для хоста.

    `params` (0.9.0) — параметры запуска, как у `get_language_prompt`.

    ⚠ СОВМЕСТИМОСТЬ: до 0.9.0 первым позиционным был `only` (`..._prompt("Pillow")`). Строка
    или список первым аргументом по-прежнему значат `only`: параметры запуска — это
    `TyphonHeavyRunParameters` или словарь, перепутать их со списком имён нельзя.

    `only` — те же имена библиотек или типов, что у `get_facades_prompt`.

    Порядок именно такой: сначала среда, в которой пишут, потом библиотека, которой в этой
    среде пользуются. Обратный порядок повторил бы исходную ошибку — читатель успевает
    составить представление о языке по описанию библиотеки прежде, чем доберётся до правды.
    """
    if isinstance(params, (str, list, tuple)):
        if only is not None:
            raise ValueError("only передан дважды: первым аргументом и по имени")
        params, only = None, params
    язык = get_language_prompt(params)
    фасады = get_facades_prompt(only, budget=budget, groups=groups, comparisons=comparisons)
    # Фасадов нет — только язык, без разделителя, за которым ничего не стоит.
    if not фасады:
        return язык
    return язык + "\n\n---\n\n" + фасады


def get_facades_prompt(only=None, budget=None, groups=None, comparisons=False):
    """Описание зарегистрированных фасадов для языковой модели.

    `only` — какие библиотеки описывать: имя, список имён, либо `None` (все). Принимаются
    и имена библиотек, и имена отдельных типов — хост думает о задаче, а не о том, чем мы
    внутри считаем единицу.

    `budget` — сколько символов хост готов потратить сверх обязательного. При достаточном
    бюджете добавляется полный список ИМЁН всех членов (без описаний): он отвечает на
    вопрос «а что вообще бывает», на который группы не отвечают.

    `groups` — какие группы развернуть целиком, помимо основного блока.

    `comparisons` — включить сравнения с образцом («differs from PIL»). По умолчанию НЕТ:
    они занимали больше половины промпта, а читатель приучается пролистывать такие абзацы и
    пролистывает вместе с ними рабочие сведения.

        get_facades_prompt(only="Pillow")
        get_facades_prompt(only=["Pillow", "Docx"])

    ⚠ **Это не про безопасность, а про токены.** Доступ к незарегистрированным в промпте
    библиотекам у скрипта остаётся: реестр типов один, и промпт на него не влияет. Смысл в
    другом — если задача про одну библиотеку, описывать модели ещё три значит платить за
    них контекстом на каждом прогоне.

    Имя библиотеки задаётся при регистрации через `name=`, а по умолчанию берётся из
    описания до двоеточия («PillowSubset: a facade for...» → `PillowSubset`).

    Неизвестное имя — ошибка со списком известных, а не молчаливый пропуск: опечатка иначе
    дала бы промпт без нужной библиотеки, и заметить это можно было бы только по поведению
    модели.

    Собирается перебором белого списка — того же, который определяет, что разрешено.
    Поэтому пообещать метод, которого нет в языке, промпт не может: не потому что мы за этим
    следим, а потому что брать его неоткуда.

    Собирается ПОД ПРОГОН: хост зарегистрировал три фасада — модель получает описание ровно
    этих трёх, а не всего каталога. Когда фасадов станет десяток, это заметная экономия
    контекста.
    """
    return _TYPE_REGISTRY.get_facades_prompt(only, budget=budget, groups=groups,
                                             comparisons=comparisons)


def catalog(facade_paths, serotonin=None):
    """Узнать имена, описания и промпты пакетов, НЕ исполняя фасады в своём процессе.

        сведения = typhon_heavy.catalog(["/пакеты/img.py", "/пакеты/docx.py"])
        сведения["/пакеты/img.py"]["name"]         → "MicroImg"
        сведения["/пакеты/img.py"]["description"]  → "MicroImg: a subset of PIL..."
        сведения["/пакеты/img.py"]["types"]        → ["Image", "Draw"]
        сведения["/пакеты/img.py"]["prompt"]       → готовый промпт этого пакета

    ⚠ **Фасады исполняются в ВОРКЕРЕ, а не у вызывающего.** Имя и описание живут внутри файла
    фасада, и узнать их можно только выполнив его; за фасадом стоит настоящая библиотека,
    бывает и бинарь. Исполнять это в процессе агентной ОС — ровно то, от чего защищает вся
    конструкция с воркерами.

    Сломанный фасад не роняет каталог: по такому пути в ответе будет `error` с текстом.
    """
    пути = _нормализовать_фасады(facade_paths)
    if not пути:
        return {}
    from .values import DANGER_factory as _factory
    for путь in пути:
        _factory.ensure_path_allowed(путь)
    _guard_not_in_event_loop("catalog")
    r = _get_pool().submit("", serotonin or 50 * 10 ** 6, None, mode="catalog",
                           options={"facade_module": пути})
    if not r.ok:
        raise RuntimeError("не удалось собрать каталог: %s"
                           % (r.error.message if r.error else "неизвестно"))
    return r.value


async def catalog_async(facade_paths, serotonin=None):
    """Каталог пакетов из асинхронного кода. Асинхронная пара к `catalog`.

    ⚠ **Без неё `catalog` из цикла событий вызвать НЕЛЬЗЯ**, а каталог нужен именно при
    инициализации модуля, который в цикле и живёт. Сторож отбивал синхронный вызов и отсылал
    к `catalog_async()` — которой не существовало.

    Тот же класс дефекта, что был у `run_async` с объектом параметров: синхронная функция,
    которую вызывающему звать нельзя, и отсутствующая асинхронная пара. Гвард прав, пары не
    было.

    Отсюда правило, которое стоит держать в голове: **у каждого входа, защищённого гвардом,
    обязана быть асинхронная пара.** Иначе гвард запрещает единственный доступный путь.
    """
    пути = _нормализовать_фасады(facade_paths)
    if not пути:
        return {}
    from .values import DANGER_factory as _factory
    for путь in пути:
        _factory.ensure_path_allowed(путь)
    r = await _get_async_pool().submit("", serotonin or 50 * 10 ** 6, None, mode="catalog",
                                       options={"facade_module": пути})
    if not r.ok:
        raise RuntimeError("не удалось собрать каталог: %s"
                           % (r.error.message if r.error else "неизвестно"))
    return r.value


def registered_libraries():
    """Имена зарегистрированных фасадов — чтобы хост знал, чем фильтровать промпт."""
    return _TYPE_REGISTRY.libraries()


def register_facade(facade):
    """Зарегистрировать фасад: его типы становятся видны языку.

        ФАСАД = Facade(
            name="microimg",
            description="MicroImg: a subset of PIL for raster images.",
            objects=[Image, Draw, Font],
            groups=[Group("vector", "SVG, WMF and EMF: rendering and conversion")],
        )
        typhon_heavy.register_facade(ФАСАД)

    ⚠ **Заменил `register_custom_objects`, который удалён.** Набор аргументов можно было
    собрать наполовину; объект либо создался, либо нет. Все проверки — в конструкторе
    `Facade`, то есть срабатывают ДО регистрации.
    """
    итог = _TYPE_REGISTRY.register_facade(facade)
    # Связать имя пакета с файлом, из которого он объявлен: видимость считается по именам,
    # а хост передаёт пути.
    from .values import DANGER_factory as _factory
    _factory.запомнить_пакет(facade.name)
    return итог


def unregister_facade(facade_or_name):
    """Снять фасад: его типы перестают существовать для языка.

    Принимает объект `Facade` или его имя. Нужно потому, что модули агентной системы
    регистрируют и снимают фасады динамически: пользователь удалил библиотеку 3D — модуль
    снял фасад.
    """
    return _TYPE_REGISTRY.unregister_facade(facade_or_name)


def help_group(address):
    """Одна группа целиком: описания всех её членов.

    `address` — имя группы либо «имя из фасада», если две библиотеки назвали группу
    одинаково. Ручка для агентной системы: оборачивать её в инструмент для агента — её дело,
    наше — дать ручку.
    """
    return _TYPE_REGISTRY.get_group_prompt(address)


def help_members(names):
    """Точечно: описания названных членов, со сравнениями с образцом.

    Сравнения здесь включены намеренно: спрашивают про конкретный член обычно тогда, когда
    собираются его вызвать, — и разница с образцом как раз важна.
    """
    return _TYPE_REGISTRY.get_members_prompt(names)


# ⚠ Здесь был ВТОРОЙ ЭКЗЕМПЛЯР блока из пяти функций: get_language_prompt,
# get_language_and_facades_prompt, get_facades_prompt, help_*, catalog,
# registered_libraries. Копия перекрывала оригинал, то есть работала именно она.
#
# Как попало: правка вставлена дважды. Потребитель заметил дубль `catalog`; проверка на
# дубликаты определений нашла ещё четыре — то есть искать надо было не одну пару, а все.
#
# Проверка теперь в корпусе: `test_api` отвергает любое повторное определение в модуле.

def allow_facade_directory(path):
    """Разрешить воркеру загружать фасады из этого каталога.

    Белый список путей: строка пути приходит по каналу, а канал — периметр, поэтому
    загружать произвольную строку нельзя из принципа. Зовётся при настройке процесса, из
    питона; из языка недостижимо.

    ⚠ **Закрывает пул.** Белый список едет воркеру в окружении при запуске, а воркер,
    стартовавший ДО объявления каталога, о нём никогда не узнает: у него свой процессно-
    глобальный список, и он пуст. Молча оставить такие воркеры в обороте значило бы, что
    загрузка фасадов отказывает через раз — в зависимости от того, какой процесс достался
    задаче. Поэтому исполнители поднимаются заново, с обновлённой конфигурацией.

    Цена невелика: конфигурация безопасности объявляется один раз при настройке процесса,
    а не на каждую задачу.
    """
    from .values import DANGER_factory as _factory
    полный = _factory.allow_facade_directory(path)
    _сбросить_пулы()
    return полный


def registered_types():
    """Имена зарегистрированных типов. Для диагностики хоста; в язык не выходит."""
    return _TYPE_REGISTRY.type_names()
