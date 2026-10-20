# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `sys.*` — системный пласт скрытого недетерминизма (041_builtin): время, случайность, идентичность, ресурсы.

Все акты — атомарные (ничего не ждут, спрашивают ОС/процесс из памяти), публичные, категории `system` +
`local`. Тела — обычные функции без замыканий; единственное место ядра, где `time`/`os`/`secrets` легальны.
"""
from kernel.acts.errors import ActRefusedValueError
import hashlib
import locale
import os
import platform
import secrets
import socket
import sys
import time

from kernel.acts import names as act_names
from kernel.acts.builtin._shared import step_sanity
from kernel.acts.model import ASYNC, ActArgument, KIND_ATOMIC, KIND_BARE, PUBLIC, SYNC
from kernel.acts.results import LocalTime, MachinePassport, MemoryInfo, PlatformInfo, ProcessInfo
from kernel.globals.values import PAUSE_CLOCK_KEY
from sync.processes import process_inspector
from sync.threads import run_blocking

CATEGORIES = ('system', 'local')


def time_now():
    """Секунды эпохи по стенным часам (float)."""
    return time.time()


def time_monotonic():
    """Монотонные секунды процесса — дедлайны, сторожа, длительности."""
    return time.monotonic()


def time_work(*, quarantine):
    """Рабочие секунды процесса: монотонные без времени, проведённого на паузе мира (ТЗ 1.15з §2.2). Часы ведёт
    менеджер глобальных (карантин ядра), переходы отмечает акт `global.var.pause_observe`, здесь — только арифметика;
    до старта менеджера и после завершения пауз не бывает — монотонные как есть."""
    now = time.monotonic()
    found, clock = quarantine.try_get(PAUSE_CLOCK_KEY)
    return clock.work(now) if found else now


def time_local():
    """Местное время кортежем `(год, месяц, день, час, минута, секунда, микросекунда, смещение UTC в секундах)`."""
    now = time.time()
    local = time.localtime(now)
    return LocalTime(local.tm_year, local.tm_mon, local.tm_mday, local.tm_hour, local.tm_min, local.tm_sec,
                     int((now - int(now)) * 1_000_000), local.tm_gmtoff)


def random_bytes(count):
    """`count` криптографически случайных байт."""
    if not isinstance(count, int) or count < 0:
        raise ActRefusedValueError(f'sys.random.bytes: число байт — целое ≥ 0, получено {count!r}')
    return secrets.token_bytes(count)


def pid():
    return os.getpid()


def process_alive(pid):
    """Существует ли процесс `pid` (зомби — мёртв); ответ платформы — `sync/processes.py`."""
    if not isinstance(pid, int) or isinstance(pid, bool):
        raise ActRefusedValueError(f'sys.process.alive: pid — целое, получено {pid!r}')
    return bool(process_inspector().is_alive(pid))


def process_start_token(pid):
    """Жетон старта процесса `pid` (целое в единицах ОС) или `None`: процесса нет или ОС жетона не отдаёт."""
    if not isinstance(pid, int) or isinstance(pid, bool):
        raise ActRefusedValueError(f'sys.process.start_token: pid — целое, получено {pid!r}')
    return process_inspector().start_token(pid) if pid > 0 else None


#: Необязательные поля перечня процессов (ТЗ 1.15 §2.6); pid, имя и жетон старта — всегда.
PROCESS_LIST_FIELDS = ('parent', 'path', 'command_line')


def process_list(fields=()):
    """Процессы машины: записи `ProcessInfo`; недоступное на платформе — `None`, не ошибка."""
    if isinstance(fields, str) or not isinstance(fields, (tuple, list)):
        raise ActRefusedValueError(f'sys.process.list: поля — кортеж имён из {PROCESS_LIST_FIELDS}, получено {fields!r}')
    unknown = [name for name in fields if name not in PROCESS_LIST_FIELDS]
    if unknown:
        raise ActRefusedValueError(f'sys.process.list: полей {unknown} не существует; допустимые: {PROCESS_LIST_FIELDS}')
    wanted = frozenset(fields)
    return tuple(ProcessInfo(*item) for item in process_inspector().list_processes('parent' in wanted, 'path' in wanted,
                                                                                   'command_line' in wanted))


def hostname():
    return socket.gethostname()


def env_get(name):
    """Значение переменной окружения или `None`."""
    return os.environ.get(name)




def locale_text():
    """Текст локали ОС для языка системы (`kernel_language = "auto"`) или `None`: POSIX — `LC_ALL`, `LC_MESSAGES`,
    `LANG`; Windows — язык интерфейса пользователя; иначе — то, что знает `locale`."""
    if sys.platform != 'win32':
        for name in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
            value = os.environ.get(name)
            if value:
                return value
    else:
        try:
            import ctypes
            langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            primary = langid & 0x3FF
            names = {0x19: 'ru_RU', 0x09: 'en_US'}
            if primary in names:
                return names[primary]
        except (OSError, AttributeError):
            pass
    try:
        language, _ = locale.getlocale()
    except ValueError:
        return None
    return language


def cpu_count():
    return os.cpu_count() or 1


def executable():
    """Путь интерпретатора текущего процесса (пустая строка — интерпретатор не знает своего пути)."""
    return sys.executable or ''


def platform_info():
    """`(система, релиз, машина, версия python)`."""
    return PlatformInfo(platform.system(), platform.release(), platform.machine(), platform.python_version())


def machine_passport():
    """Паспорт текущей машины — только то, что даёт стандартная библиотека и что важно системе: ОС, её релиз и
    версия, архитектура процессора, число ядер (память, экран, видеокарта — отпечатки пользователя, в паспорт не
    входят; концепт 090). Хеш — sha256 полей по порядку через нулевой символ: вход хеш-функции, не обмен данными."""
    fields = (platform.system(), platform.release(), platform.version(), platform.machine(), cpu_count())
    digest = hashlib.sha256('\x00'.join(str(value) for value in fields).encode('utf-8')).digest()
    return MachinePassport(*fields, digest)




def _memory_linux():
    total = available = None
    with open('/proc/meminfo', 'rb') as f:              # ядро ОС отдаёт показания из памяти: атомарный акт
        for line in f:
            if line.startswith(b'MemTotal:'):
                total = int(line.split()[1]) * 1024
            elif line.startswith(b'MemAvailable:'):
                available = int(line.split()[1]) * 1024
            if total is not None and available is not None:
                break
    return MemoryInfo(total, available)


def _memory_windows():
    import ctypes

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                    ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                    ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                    ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                    ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(MemoryStatusEx)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return MemoryInfo(None, None)
    return MemoryInfo(int(status.ullTotalPhys), int(status.ullAvailPhys))


def _memory_posix():
    try:
        pages = os.sysconf('SC_PHYS_PAGES')
        page = os.sysconf('SC_PAGE_SIZE')
    except (ValueError, OSError, AttributeError):
        return MemoryInfo(None, None)
    if pages <= 0 or page <= 0:
        return MemoryInfo(None, None)
    return MemoryInfo(pages * page, None)


def memory_info():
    """`(всего ОЗУ машины, доступно)` в байтах без файла подкачки; неизвестное — `None` (вердикт 1.6 п.3)."""
    if sys.platform.startswith('linux'):
        try:
            return _memory_linux()
        except OSError:
            return _memory_posix()
    if sys.platform == 'win32':
        return _memory_windows()
    return _memory_posix()


#: Потолок шага обхода процессов машины в пуле потоков: тысячи процессов читаются за доли секунды; минута —
#: страховка от зависшей файловой системы /proc, не ожидание.
PROCESS_LIST_STEP_DEADLINE = 60.0


async def process_list_async(fields=()):
    """Асинхронный близнец `process_list`: то же тело в пуле потоков слоя (ТЗ 1.15ж, пакет 6.10)."""
    return await run_blocking(process_list, fields, sanity=step_sanity(PROCESS_LIST_STEP_DEADLINE))


def _spec(name, body, description, arguments=(), kind=KIND_ATOMIC, sync=SYNC):
    from kernel.acts.builtin.providers import ActSpec
    return ActSpec(name, body, CATEGORIES, arguments, sync, description, kind, PUBLIC)


def _acts(kernel=None):
    return (
        _spec(act_names.WALL_CLOCK_ACT_NAME, time_now, 'секунды эпохи по стенным часам'),
        _spec(act_names.CLOCK_ACT_NAME, time_monotonic, 'монотонные секунды процесса'),
        _spec(act_names.WORK_CLOCK_ACT_NAME, time_work, 'рабочие секунды процесса: монотонные без времени на паузе мира'),
        _spec(act_names.LOCAL_TIME_ACT_NAME, time_local, 'местное время кортежем'),
        _spec(act_names.ENTROPY_ACT_NAME, random_bytes, 'случайные байты', (ActArgument('count', kind='int'),)),
        _spec(act_names.PID_ACT_NAME, pid, 'идентификатор процесса'),
        _spec(act_names.PROCESS_ALIVE_ACT_NAME, process_alive, 'жив ли процесс с таким pid',
              (ActArgument('pid', kind='int'),)),
        _spec(act_names.PROCESS_START_TOKEN_ACT_NAME, process_start_token, 'жетон старта процесса или None',
              (ActArgument('pid', kind='int'),)),
        _spec(act_names.PROCESS_LIST_ACT_NAME, process_list, 'процессы машины: pid, имя, старт; родитель, путь и командная строка — по запросу',
              (ActArgument('fields', kind='tuple', description='кортеж имён полей сверх обязательных; пустой — только pid, имя, старт'),),
              # Обход процессов машины — ввод-вывод, не ответ ОС из памяти: акт обычный, с асинхронным близнецом
              # (ТЗ 1.15ж, пакет 6.10; вердикт 7.5); атомарно перечень читают из слепка потребителя.
              kind=KIND_BARE),
        _spec(act_names.async_twin(act_names.PROCESS_LIST_ACT_NAME), process_list_async,
              'процессы машины (асинхронно)', (ActArgument('fields', kind='tuple'),), kind=KIND_BARE, sync=ASYNC),
        _spec(act_names.HOSTNAME_ACT_NAME, hostname, 'имя хоста'),
        _spec(act_names.ENV_GET_ACT_NAME, env_get, 'переменная окружения или None', (ActArgument('name', kind='str'),)),
        _spec(act_names.LOCALE_ACT_NAME, locale_text, 'текст локали ОС или None'),
        _spec(act_names.CPU_COUNT_ACT_NAME, cpu_count, 'число процессоров'),
        _spec(act_names.PLATFORM_ACT_NAME, platform_info, 'система, релиз, машина, версия python'),
        _spec(act_names.EXECUTABLE_ACT_NAME, executable, 'путь интерпретатора текущего процесса'),
        _spec(act_names.MACHINE_PASSPORT_ACT_NAME, machine_passport,
              'паспорт текущей машины (ОС и версия, архитектура, число ядер) и его хеш'),
        _spec(act_names.MEMORY_ACT_NAME, memory_info, 'ОЗУ машины без файла подкачки: (всего, доступно) байт или None'),
    )


#: Паспорта актов домена — функция, а не константа: `ActSpec` живёт в `providers`, который импортирует нас.
ACTS = _acts
