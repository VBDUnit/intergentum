# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прямой внешний мир для тестов: время, pid, окружение, файлы, процессы, дескрипторы, случайность (ТЗ 1.15ж, пакет 6.20).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.** В `tests/` прямой
> внешний мир (файлы, время, pid, окружение, процессы, случайность, сеть) разрешён только в `tests/_support/` и в
> стендах `tests/stand/` (правило линтера `tests_outside_world`); остальные тесты зовут помощников отсюда либо
> акты ядра. В коде системы (`kernel/`, `modules/`) внешний мир — только актами (`general-coding` §0 п.6), и линтер
> областей отвергнет копию отсюда при сдаче.

Помощники тонкие и намеренно без своей логики: каждый — то же действие стандартной библиотеки под именем,
которое не рождает голого внешнего мира в тексте теста; семантика (в том числе время ожидания) не меняется. Модуль
не импортирует ядро и слой `sync/`: его зовут и тела, исполняемые в чужом процессе (воркеры пула, дочерние процессы
стенда), где ядра может не быть.
"""
import contextlib
import datetime
import os
import random
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

#: Корень репозитория: `tests/_support/world.py` -> `tests/_support/` -> `tests/` -> корень.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
#: Интерпретатор, которым идёт тест, — для дочерних процессов, запускаемых тестом напрямую.
PYTHON = sys.executable
#: Имя семейства ОС (`posix` / `nt`).
OS_NAME = os.name
#: Платформа интерпретатора (`linux` / `win32` / `darwin`).
PLATFORM = sys.platform

__all__ = (
    'ROOT', 'PYTHON', 'OS_NAME', 'PLATFORM',
    'monotonic', 'perf_counter', 'process_time', 'sleep', 'datetime_now',
    'getpid', 'getppid', 'kill', 'exit_now',
    'env_get', 'env_override', 'environ_with',
    'open_file', 'read_bytes', 'read_text', 'read_toml', 'write_bytes', 'write_text', 'append_bytes',
    'exists', 'isdir', 'isfile', 'getsize', 'abspath', 'listdir', 'stat', 'utime', 'makedirs', 'remove', 'walk',
    'make_temp_dir', 'temp_root', 'TemporaryDirectory', 'remove_tree', 'copy_tree',
    'pipe', 'fill_pipe', 'close_fd', 'write_fd', 'read_fd', 'flush_stdout', 'posix_fallocate_or_none', 'replace_posix_fallocate',
    'which', 'run_process', 'start_process', 'seeded_random', 'token_hex', 'evaluate',
)


# --- время ------------------------------------------------------------------------------------------------------

def monotonic():
    """Монотонные часы ОС (`time.monotonic`)."""
    return time.monotonic()


def perf_counter():
    """Счётчик высокого разрешения (`time.perf_counter`)."""
    return time.perf_counter()


def process_time():
    """Процессорное время процесса (`time.process_time`)."""
    return time.process_time()


def sleep(seconds):
    """Сон потока на `seconds` секунд (`time.sleep`) — там, где тест намеренно меряет или имитирует работу."""
    time.sleep(seconds)


def datetime_now():
    """Текущие дата и время (`datetime.datetime.now`), локальные, без пояса."""
    return datetime.datetime.now()


# --- процесс ----------------------------------------------------------------------------------------------------

def getpid():
    """Идентификатор процесса теста (`os.getpid`)."""
    return os.getpid()


def getppid():
    """Идентификатор родителя процесса теста (`os.getppid`)."""
    return os.getppid()


def kill(pid, signal_number):
    """Послать сигнал процессу (`os.kill`)."""
    os.kill(pid, signal_number)


def exit_now(code):
    """Смерть процесса без финализации (`os._exit`): имитация падения, хвостов и обработчиков выхода нет."""
    os._exit(code)


def env_get(name, default=None):
    """Переменная окружения процесса или `default` (`os.environ.get`)."""
    return os.environ.get(name, default)


@contextlib.contextmanager
def env_override(name, value):
    """На время блока выставить переменную окружения процесса в `value` (`None` — снять); на выходе — вернуть как было."""
    saved = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        if saved is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = saved


def environ_with(**extra):
    """Копия окружения процесса с добавками — для `env=` дочернего процесса (`dict(os.environ, **extra)`)."""
    return dict(os.environ, **extra)


def which(name):
    """Полный путь программы по `PATH` или `None` (`shutil.which`) — тест решает, есть ли чем запускать."""
    return shutil.which(name)


def run_process(argv, **kwargs):
    """Запустить дочерний процесс и дождаться его (`subprocess.run`)."""
    return subprocess.run(argv, **kwargs)


def start_process(argv, **kwargs):
    """Запустить дочерний процесс, не дожидаясь (`subprocess.Popen`)."""
    return subprocess.Popen(argv, **kwargs)


def flush_stdout():
    """Сбросить буфер стандартного вывода процесса (`sys.stdout.flush`)."""
    sys.stdout.flush()


# --- файлы ------------------------------------------------------------------------------------------------------

def open_file(path, mode='r', **kwargs):
    """Открыть файл (`open`): дверь для тестов, которым нужен сам файловый объект (позиция, усечение, чтение кусками)."""
    return open(path, mode, **kwargs)


def read_bytes(path):
    """Все байты файла."""
    with open(path, 'rb') as stream:
        return stream.read()


def read_text(path, encoding='utf-8'):
    """Весь текст файла."""
    with open(path, encoding=encoding) as stream:
        return stream.read()


def read_toml(path):
    """Разобранный TOML-файл (`tomllib.load`)."""
    with open(path, 'rb') as stream:
        return tomllib.load(stream)


def write_bytes(path, data):
    """Записать байты в файл, перезаписав его."""
    with open(path, 'wb') as stream:
        stream.write(data)


def write_text(path, text, encoding='utf-8'):
    """Записать текст в файл, перезаписав его."""
    with open(path, 'w', encoding=encoding) as stream:
        stream.write(text)


def append_bytes(path, data):
    """Дописать байты в конец файла — «файл изменили снаружи»."""
    with open(path, 'ab') as stream:
        stream.write(data)


def exists(path):
    """Есть ли путь (`os.path.exists`)."""
    return os.path.exists(path)


def isdir(path):
    """Каталог ли путь (`os.path.isdir`)."""
    return os.path.isdir(path)


def isfile(path):
    """Файл ли путь (`os.path.isfile`)."""
    return os.path.isfile(path)


def getsize(path):
    """Размер файла в байтах (`os.path.getsize`)."""
    return os.path.getsize(path)


def abspath(path):
    """Абсолютный путь (`os.path.abspath`)."""
    return os.path.abspath(path)


def listdir(path='.'):
    """Имена в каталоге (`os.listdir`)."""
    return os.listdir(path)


def stat(path):
    """Сведения о файле (`os.stat`)."""
    return os.stat(path)


def utime(path, *, ns):
    """Выставить времена доступа и изменения файла в наносекундах (`os.utime(path, ns=ns)`)."""
    os.utime(path, ns=ns)


def makedirs(path, exist_ok=False):
    """Создать каталог со всеми промежуточными (`os.makedirs`)."""
    os.makedirs(path, exist_ok=exist_ok)


def remove(path):
    """Удалить файл (`os.remove`)."""
    os.remove(path)


def rename(source, target):
    """Переименовать (`os.replace`): внешняя программа, меняющая файл мимо актов системы."""
    os.replace(source, target)


def symlink(target, link):
    """Символическая ссылка `link` → `target` (`os.symlink`)."""
    os.symlink(target, link)


def hard_link(source, link):
    """Второе имя файла — жёсткая ссылка (`os.link`)."""
    os.link(source, link)


def can_make_fifo():
    """Есть ли на этой ОС именованные каналы (`os.mkfifo`)."""
    return hasattr(os, 'mkfifo')


def make_fifo(path):
    """Именованный канал (`os.mkfifo`)."""
    os.mkfifo(path)


def process_nice(pid):
    """Значение `nice` процесса (`os.getpriority`, POSIX)."""
    return os.getpriority(os.PRIO_PROCESS, pid)


def process_affinity(pid):
    """Ядра, к которым привязан процесс (`os.sched_getaffinity`, Linux)."""
    return os.sched_getaffinity(pid)


def walk(top):
    """Обход дерева каталогов (`os.walk`)."""
    return os.walk(top)


def make_temp_dir(prefix='tests-'):
    """Новый временный каталог (`tempfile.mkdtemp`); уборка — на вызывающем."""
    return tempfile.mkdtemp(prefix=prefix)


def temp_root():
    """Каталог временных файлов ОС (`tempfile.gettempdir`)."""
    return tempfile.gettempdir()


def TemporaryDirectory(*args, **kwargs):  # noqa: N802 — имя класса stdlib сохранено: замена один в один
    """Временный каталог с контекстом (`tempfile.TemporaryDirectory`)."""
    return tempfile.TemporaryDirectory(*args, **kwargs)


def remove_tree(path, ignore_errors=False):
    """Удалить дерево каталогов (`shutil.rmtree`)."""
    shutil.rmtree(path, ignore_errors=ignore_errors)


def copy_tree(source, target, **kwargs):
    """Скопировать дерево каталогов (`shutil.copytree`)."""
    return shutil.copytree(source, target, **kwargs)


def ignore_patterns(*patterns):
    """Фильтр `ignore=` для `copy_tree` по шаблонам имён (`shutil.ignore_patterns`)."""
    return shutil.ignore_patterns(*patterns)


# --- дескрипторы ------------------------------------------------------------------------------------------------

def fill_pipe(fd):
    """Заполнить трубу до отказа ОС и восстановить исходный режим до проверяемой записи."""
    blocking = os.get_blocking(fd)
    os.set_blocking(fd, False)
    try:
        for block in (b'x' * 4096, b'x'):
            try:
                while os.write(fd, block):
                    pass
            except BlockingIOError:
                pass
    finally:
        os.set_blocking(fd, blocking)


def pipe():
    """Пара дескрипторов трубы (`os.pipe`)."""
    return os.pipe()


def close_fd(fd):
    """Закрыть дескриптор (`os.close`)."""
    os.close(fd)


def write_fd(fd, data):
    """Записать байты в дескриптор (`os.write`)."""
    return os.write(fd, data)


def read_fd(fd, size):
    """Прочитать до `size` байт из дескриптора (`os.read`)."""
    return os.read(fd, size)


def posix_fallocate_or_none():
    """`os.posix_fallocate` текущей ОС или `None`, если её нет (Windows, macOS)."""
    return getattr(os, 'posix_fallocate', None)


def replace_posix_fallocate(replacement):
    """Подменить `os.posix_fallocate` (имитация «нет места на диске») и вернуть прежнюю; возврат прежней — тем же
    вызовом: `replace_posix_fallocate(saved)`."""
    previous = os.posix_fallocate
    os.posix_fallocate = replacement
    return previous


# --- случайность и вычисление строк -------------------------------------------------------------------------------

def seeded_random(*args, **kwargs):
    """Независимый генератор случайных чисел (`random.Random`); в тестах — с зафиксированным seed."""
    return random.Random(*args, **kwargs)


def token_hex(nbytes=None):
    """Случайная hex-строка (`secrets.token_hex`)."""
    return secrets.token_hex(nbytes)


def evaluate(expression, *namespaces):
    """Вычислить выражение (`eval`): эталоны тестов, где выражение — данные теста."""
    return eval(expression, *namespaces)
