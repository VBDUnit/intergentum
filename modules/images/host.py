# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста библиотеки `microimg` в процессе системы (контракт — `lib/microimg/host.py`, `HostMethods`).

В процессе системы либа касается мира замками и шрифтами ОС (решение владельца 03.11, письмо «дверь шрифтов»):
- замки — слоя примитивов `sync` (ожидание по Правилу 3, sanity — живость держателей);
- **шрифты ОС — только дверью шрифтов** (`lib/fontgate`): чтение, файл шрифта (`.ttf`, `.otf`, `.ttc`, `.otc`), одна
  папка системных шрифтов ОС (Linux — вглубь `/usr/share/fonts` со сверкой пути после разыменования ссылок; Windows и
  macOS — без подкаталогов). Дверь сначала проверяет, потом обращается к миру — **актами** `fs.*` (`ActsWorld`
  ниже); цель ссылки — актом `fs.link.read` модуля работы с файлами (у ядра акта нет: `fs.file.link_info` говорит
  только «это ссылка»); модуля нет — ссылку разыменовать нечем, она отвергается;
- **индекс шрифтов ОС в процессе системы пока выключен** (`MICROIMG_SYSTEM_FONTS=0`): либа строит индекс (обход папки и
  проба каждого файла) под своим замком «fonts», а акты ходят под замком ядра — внешним по иерархии; обход актами из-под
  замка либы — нарушение иерархии замков (стенд ловит `LockHierarchyError`). Явный файл шрифта (`Font.from_file`)
  читается вне замка либы — дверью шрифтов над актами. Ждёт решения (отчёт захода, вопрос 2; письмо автору либы);
- платформа — атомарным актом `sys.platform` (по ней либа выбирает запасные семейства шрифтов — как в воркере);
- нативного ядра нет (`native_core` не реализован): бинарь грузится только в процессах-воркерах пула, где работают
  кодеки и тяжёлые эффекторы (решение владельца 26.10) — процесс системы ctypes не трогает, результат тот же;
- процессов-воркеров либы нет (`start_workers` не реализован): параллелизм — пул менеджера мультимодальности.

В воркере пула та же дверь шрифтов с тем же фильтром обращается к ОС напрямую (`fontgate.os_gate`, код внешней
среды либы) поверх двери либы по умолчанию — её ставит общий предок пуловых сеансов (`effectors/common.prepare`).
Рисунок текста одинаков в процессе системы и в воркере, когда индекс включится и здесь (см. выше)."""
from kernel.acts import names as act_names
from kernel.acts.errors import ActNotRegisteredError
from kernel.acts.results import LINK_KIND_DIR, LINK_KIND_FILE, LINK_KIND_OTHER, LINK_KIND_SYMLINK
from modules.images.lib import fontgate
from sync.base import holders_alive_sanity
from sync.locks import Lock, RLock

# CANON-QUESTION: решение владельца 03.11 — шрифты ОС в процессе системы актами; индекс либы строится под её замком
# «fonts», а акты (их затенения модулем файлов, поиск акта) берут замок ядра — внешний по иерархии. Пока индекс здесь
# выключен; явный файл шрифта — дверью шрифтов (отчёт захода, вопрос 2).
SETTINGS = {'MICROIMG_SYSTEM_FONTS': '0', 'MICROIMG_BACKEND': 'python'}
#: Акт модуля работы с файлами «цель символической ссылки» (арх files §10 `fs.link.read`).
LINK_READ_ACT_NAME = 'fs.link.read'
#: Переменная окружения с папкой Windows (папка шрифтов — `%WINDIR%\Fonts`, решение владельца 03.11).
WINDIR_VARIABLE = 'WINDIR'
#: Вид имени у акта ядра → вид у двери шрифтов.
LINK_KINDS = {LINK_KIND_FILE: fontgate.FILE, LINK_KIND_DIR: fontgate.DIR, LINK_KIND_SYMLINK: fontgate.LINK,
              LINK_KIND_OTHER: fontgate.OTHER}
NANOSECONDS = 1_000_000_000


class _LibraryLock:
    """Замок слоя `sync` под контракт либы: `with`, `acquire(blocking=True) -> bool`, `release()`."""

    __slots__ = ('_lock',)

    def __init__(self, lock):
        self._lock = lock

    def acquire(self, blocking=True):
        if not blocking:
            return self._lock.try_acquire()
        self._lock.acquire(holders_alive_sanity(self._lock))
        return True

    def release(self):
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


#: Потолок файла шрифта при чтении целиком — со стороны модуля: самые большие системные шрифты (CJK-коллекции .ttc) —
#: десятки мегабайт. Действует меньшее из этого и потолка ядра `fs_read_protected_max_bytes` (умолчание 16 МиБ).
FONT_FILE_MAX_BYTES = 64 * 1024 * 1024


class ActsWorld:
    """Мир двери шрифтов в процессе системы — синхронными актами `fs.*` по имени (кто их завёл — ядро или модуль работы
    с файлами, затеняющий их, — двери знать не надо). Путь сюда приходит только после проверки двери."""

    def __init__(self, ctx):
        self._ctx = ctx

    def _run(self, name, *args):
        return self._ctx.kernel_get_act_atomic(name).run(*args).value

    def link_kind(self, path):
        found = self._run(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
        return None if found is None else LINK_KINDS.get(found.kind, fontgate.OTHER)

    def read_link(self, path):
        try:
            act = self._ctx.kernel_get_act_atomic(LINK_READ_ACT_NAME)
        except ActNotRegisteredError:
            return None                 # модуля работы с файлами нет: ссылку разыменовать нечем — дверь её отвергнет
        return act.run(path).value

    def list_names(self, path):
        return [entry.name for entry in self._run(act_names.FS_DIR_LIST_ACT_NAME, path)]

    def stat(self, path):
        info = self._run(act_names.FS_FILE_INFO_ACT_NAME, path)
        return info.size, int(info.modified.timestamp() * NANOSECONDS)

    def names(self, path):
        found = self._run(act_names.FS_FILE_LINK_INFO_ACT_NAME, path)
        if found is None:
            raise FileNotFoundError(2, 'No such file or directory', path)
        return found.links

    def dir_mtime(self, path):
        return int(self._run(act_names.FS_FILE_INFO_ACT_NAME, path).modified.timestamp() * NANOSECONDS)

    def read(self, path, offset=0, size=None):
        if offset == 0 and size is None:
            # Файл целиком — защищённым чтением ядра (решение владельца 04.11): проверка «обычный файл» и чтение по
            # одному дескриптору, окна для подмены файла на FIFO нет. Куски — обычным чтением окна.
            return bytes(self._run(act_names.FS_BINARY_READ_PROTECTED_ACT_NAME, path, FONT_FILE_MAX_BYTES)['data'])
        return bytes(self._run(act_names.FS_BINARY_READ_ACT_NAME, path, offset, size))


def platform_name(ctx):
    """Имя системы атомарным актом `sys.platform` (`Linux`, `Windows`, `Darwin`)."""
    return ctx.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system


def acts_gate(ctx):
    """Дверь шрифтов процесса системы над актами; `None` — папка шрифтов этой ОС неизвестна."""
    windir = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME).run(WINDIR_VARIABLE).value
    return fontgate.Gate.for_system(platform_name(ctx), windir, ActsWorld(ctx))


#: Семейство системы для либы (`platform()` контракта microimg).
LIBRARY_PLATFORMS = {fontgate.WINDOWS: 'win', fontgate.DARWIN: 'darwin', fontgate.LINUX: 'linux'}


class SystemHost:
    """Дверь либы в процессе системы без файлов: замки, настройки, платформа. Файлы — дверью шрифтов поверх неё
    (`door`)."""

    def __init__(self, system):
        self._platform = LIBRARY_PLATFORMS.get(system, 'linux')

    def new_lock(self, reentrant=False):
        lock = RLock('images.microimg', floor_check=False) if reentrant else Lock('images.microimg', floor_check=False)
        return _LibraryLock(lock)

    def setting(self, name):
        return SETTINGS.get(name)

    def platform(self):
        return self._platform


def door(ctx):
    """Дверь либы процесса системы: замки и настройки (`SystemHost`), файлы — только дверью шрифтов над актами."""
    return fontgate.MicroimgDoor(acts_gate(ctx), SystemHost(fontgate.system_of(platform_name(ctx))))
