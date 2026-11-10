# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста: всё, чем сторона хозяина касается внешнего мира, времени и фона.

Хостовая часть либы — публичный вызов (`host.Host`), ответчик канала, запуск
рабочих процессов — исполняется в процессе вызывающего. У вызывающего могут
быть свои правила: процессы и окружение — только через его механизм, время и
ожидание — только его примитивами, фоновые задачи и замки — с его учётом.
Поэтому хостовый код не обращается ко всему этому сам, а зовёт методы двери.

По умолчанию дверь — `host_default.DefaultHost` на стандартной библиотеке: без
подстановки либа работает как обычно. Весь прямой доступ стороны хозяина к
процессам, окружению, часам, сну, ожиданию с пределом, фону и замкам живёт в
одном файле — `host_default.py`.

Устройство — то же, что у двери хоста TyphonLight 0.6.x: одна дверь, методы по
именам, описание запуска рабочего процесса — чистыми данными.

Сторона рабочего процесса (`worker.py`, `registry.py`) к двери не относится:
там чужого механизма нет по построению.

## Подстановка

    set_host(methods)    подставить свою дверь; None — вернуть дверь по умолчанию
    get_host()           текущая дверь

Подставлять — до создания `Host`: уже созданный хост живёт на той двери, с
которой создан. Можно и иначе — передать дверь одному хосту: `Host(..., door=)`.
Наследовать `HostMethods` не обязательно: методы зовутся по именам. Класс —
описание контракта и основа для заглушек.
"""

import os

#: Каталог пакета. `__file__` у импортированного модуля уже абсолютный:
#: `abspath` здесь не нужен — он читал бы текущий каталог процесса, то есть
#: окружение мимо двери.
_КАТАЛОГ_ПАКЕТА = os.path.dirname(__file__)


def describe_worker() -> dict:
    """Описание запуска рабочего процесса — чистые данные, без окружения.

    Команду и окружение по нему собирает дверь (`worker_launch`): какой
    интерпретатор и какая база окружения — знает она, а не либа.

    ⚠ Имя модуля — по имени КАТАЛОГА пакета, а не строкой. В процессе хозяина
    пакет может называться как угодно (в системе — `modules.safe_shell.lib.
    safeshell`); рабочий процесс импортирует его пакетом верхнего уровня по
    имени каталога, поэтому в нём загружается только либа, без пакетов
    хозяина, а все импорты внутри либы — относительные.
    """
    return {
        # запускать как `python -m <module>`
        "module": os.path.basename(_КАТАЛОГ_ПАКЕТА) + ".worker",
        # каталог, который должен стоять в начале PYTHONPATH
        "package_root": os.path.dirname(_КАТАЛОГ_ПАКЕТА),
        # дополнительные переменные окружения
        #
        # ⚠ PYTHONIOENCODING: поток ошибок рабочего процесса - UTF-8 на ЛЮБОЙ
        # ОС. Иначе на Windows Python пишет его в кодировке ANSI, а системные
        # сообщения приходят кракозябрами («[WinError 6] ��������»). Дверь,
        # собирающая окружение сама, обязана эти переменные сохранить.
        "env": {"PYTHONIOENCODING": "utf-8"},
    }


class HostMethods:
    """Контракт двери хоста.

    Процессы:

        async spawn(command, env) -> handle
        async write(handle, data)
        async read_stdout(handle, size) -> bytes   ждёт, пока процесс жив и данных
                                                   нет; b"" — только закрытый канал
        async read_stderr(handle, size) -> bytes   диагностика, не протокол
              is_alive(handle) -> bool             синхронный
        async kill(handle)
              worker_launch(launch) -> (command, env)

    Файлы команд:

              load_command_file(path) -> module     файл команды по пути - модулем

    Время, ожидание, фон, синхронизация:

              monotonic() -> float
        async sleep(seconds)
        async wait_for(awaitable, seconds)          предел — встроенный TimeoutError
              start_background(coroutine, name) -> handle   .cancel(), await
              make_condition()                      как asyncio.Condition
              make_lock()                           как asyncio.Lock

    ⚠ `make_future` и `at_exit` у этой двери НЕТ: либе они не понадобились.
    Ожидание результата устроено на условии (`make_condition`), а завершение
    процессов — явным `Host.close()`.
    """

    # ── процессы ──

    async def spawn(self, command, env):
        """Запустить процесс с трубами на stdin/stdout/stderr. Вернуть хендл."""
        raise NotImplementedError

    async def write(self, handle, data):
        """Записать байты в stdin процесса целиком."""
        raise NotImplementedError

    async def read_stdout(self, handle, size):
        """От одного до `size` байт из stdout; `b""` — только закрытый канал."""
        raise NotImplementedError

    async def read_stderr(self, handle, size):
        """До `size` байт из stderr — диагностика упавшего процесса."""
        raise NotImplementedError

    def is_alive(self, handle):
        """Жив ли процесс. Синхронный."""
        raise NotImplementedError

    async def kill(self, handle):
        """Снять процесс. Уже умерший — не ошибка.

        Либа ждёт снятия ограниченно (`wait_for`) и о неудаче докладывает
        хозяину (`Host.faults`), а не глотает её."""
        raise NotImplementedError

    def worker_launch(self, launch):
        """Собрать `(command, env)` запуска рабочего процесса по описанию
        `describe_worker()`.

        Обязательно: запуск модуля `launch["module"]` интерпретатором Python
        как `__main__` так, чтобы ПЕРВЫМ в пути поиска стоял
        `launch["package_root"]`, переменные из `launch["env"]`. Аргументы
        рабочего процесса либа допишет в конец `command` сама.

        ⚠ Не `python -m`: он ставит первым текущий каталог процесса, и пакет с
        тем же именем, подложенный туда, исполнится вместо либы. Образец —
        `host_default.build_worker_launch` (`-c` и `runpy.run_module`)."""
        raise NotImplementedError

    # ── файлы команд ──

    def load_command_file(self, path):
        """Загрузить файл команды по пути и вернуть его модуль.

        Зовётся реестром для любого файла, кроме встроенных команд самого
        пакета (те берутся статическим импортом). Нет такого файла - поднять
        `FileNotFoundError`; файл упал при загрузке - пропустить его исключение
        как есть: реестр сам превратит его в отказ регистрации с причиной.

        Имя модуля выбирает дверь. Реестр по нему лишь отличает классы самого
        файла от импортированных в него (`cls.__module__ == module.__name__`),
        поэтому имя обязано быть своим у каждого файла."""
        raise NotImplementedError

    # ── время, ожидание, фон ──

    def monotonic(self):
        """Монотонное время в секундах (float)."""
        raise NotImplementedError

    async def sleep(self, seconds):
        """Подождать `seconds` секунд."""
        raise NotImplementedError

    async def wait_for(self, awaitable, seconds):
        """Дождаться `awaitable` не дольше `seconds` секунд и вернуть результат.

        По истечении — отменить ожидаемое и поднять встроенный `TimeoutError`.
        Реализация вправе ждать квантами: либа полагается только на этот
        контракт.

        ⚠ Ожидаемое ОТМЕНЯЕТСЯ. Поэтому либа никогда не отдаёт сюда то, что
        должно пережить предел (результат прогона): она ждёт условия, и на
        пределе отменяется только ожидание, а не сам результат."""
        raise NotImplementedError

    def start_background(self, coroutine, name):
        """Запустить корутину в фоне. Вернуть хендл: `handle.cancel()` отменяет
        задачу, `await handle` дожидается её конца. `name` — имя для учёта.

        ⚠ Ничего сверх `cancel()` и `await` либа от хендла не ждёт: уборка после
        задачи живёт внутри самой корутины, а не в обратных вызовах хендла."""
        raise NotImplementedError

    def make_condition(self):
        """Новое условие: `async with`, `await wait()`, `notify()`,
        `notify_all()` — как у `asyncio.Condition`."""
        raise NotImplementedError

    def make_lock(self):
        """Новый асинхронный замок: `async with` — как у `asyncio.Lock`."""
        raise NotImplementedError

    # ── машина: всё, что узнаётся о ней, — здесь, а не в либе ──

    def path_style(self):
        """True — пути Windows (`C:/…`, `//сервер/ресурс/…`), False — POSIX.

        Нужен, только если `Host(windows=)` не задан. Не реализован и не задан —
        громкий отказ при создании хоста, а не догадка.
        """
        raise NotImplementedError(
            "дверь не знает стиля путей: передайте Host(windows=True/False) или "
            "реализуйте HostMethods.path_style"
        )

    def os_text_encodings(self):
        """Кодировки текста ОС — для потока ошибок упавшего процесса.

        Либа сначала пробует строгий UTF-8, потом эти — по порядку, потом UTF-8
        с заменой нечитаемого. На Windows дверь отдаёт кодировки ANSI и консоли
        (`mbcs`, `oem`). Не реализован — пусто: остаётся UTF-8.
        """
        return ()


# ───────────────────────── выбор двери ─────────────────────────

_host = None


def set_host(methods):
    """Подставить свою дверь хоста. `None` — вернуть дверь по умолчанию.

    Подставлять до создания `Host`: уже созданный хост остаётся на прежней."""
    global _host
    _host = methods


def get_host():
    """Текущая дверь. Ленивая: дверь по умолчанию создаётся при первом
    обращении, и `host_default` не загружается вовсе, если дверь подставлена."""
    global _host
    if _host is None:
        from .host_default import DefaultHost
        _host = DefaultHost()
    return _host
