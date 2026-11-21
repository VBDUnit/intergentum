# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelBlockManager` — скрытая подсистема ядра: блоки чанков, температура, своп, целостность
(концепт 010 «Менеджер блоков»; арх 010 §4–§5; арх 040 §6.2; 041_builtin «block»; `design_block_manager.md`).

Догмы (навык `block-manager` §1): блок internal — наружу только чанк; байты неизменяемы, мутабельны
температура, статистика, флаг «ошибочный»; весь диск — приватными актами `block.*`; отпечаток файла сверяется
до И после каждого чтения; тысячи потоков — по построению.

Устройство. Чтение — атомарная операция под `KernelLock` (вердикт 5: когерентность температуры со снимками и
перемоткой времени); внутри неё ни замка блока, ни актов, ни ожиданий. Смена температуры — одна операция на
блок в каждый момент (single-flight в `Atomic`), долгая часть вне замка задачей ядра, переключение хранилища —
`CompareExchange` под `KernelLock` (`kernel_commit_block_temperature_atomic`); читатели старого массива
дочитывают его (сборщик освободит), нагревающийся блок работает как холодный до переключения. Фоновый такт —
`AsyncPeriodicTimer`: надгробия → пороги по `sys.memory.info` → план в пуле (старение статистики, кандидаты)
→ охлаждения и нагревы → наблюдение за файлами → своп ошибочных под `raise` → бюджет двойников. Частота
чтений измеряется тактами присутствия, не числом чтений (`policy.py`).

Многопоточность (шапка по концепту 006): реестры — `ReadWriteDict` (уровень 10); замок блока (15) — только
для мутаций полей блока; `_load` и счётчики — `Atomic`; слот пишет один писатель — такт; надгробия — голый
`deque` (обратный вызов слабой ссылки срабатывает в произвольном потоке в произвольной точке, любой замок там —
дедлок). Порядок захвата: `KernelLock` → реестр → замок блока; под замком блока реестры не трогаются.
"""
import collections
import os
import weakref

from kernel.acts import names as act_names
from kernel.atomic import atomic_operation
from kernel.blocks import policy
from kernel.blocks.block import ByteBlock, Slot
from kernel.blocks.hold import BodyHold
from kernel.blocks.errors import (BlockCategoryError, BlockCorruptedError, BlockFingerprintError, BlockLinkedFileError,
                                  BlockRangeError,
                                  BlockReadError, BlockSourceError, BlockStateError, BlockSwapFileError,
                                  BlockWatchLimitError)
from kernel.blocks.model import (ALWAYS_COLD, ALWAYS_HOT, CHANGING, COLD, FILE_LINK, FILE_READING, FILE_SWAP,
                                 PLACEMENT_FOREIGN_FILE, PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE, PLACEMENT_REMOTE,
                                 BodyLocation, HOT, OPERATION_COOL, OPERATION_WARM, TEMPERATURES, CycleReport,
                                 FileBacking, FileUse, FullBody, Header, RemoteSource, SwapState, TemperatureOutcome)
from kernel.entities.random import process_random_bytes
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.settings import REACTION_RAISE, REACTION_REFUSE, REACTION_WARN
from kernel.subsystem import KernelSubsystem
from kernel.tasks import schedule_or_defer_detached_kernel_task, spawn_detached_kernel_task, stop_kernel_timer_async
from sync.async_floor import AsyncLock
from sync.atomic import Atomic
from sync.collections_rw import ReadWriteDict
from sync.tasks import TaskHandle
from sync.threads import run_blocking
from sync.timers import AsyncPeriodicTimer

#: Имена приватных актов домена `block` (041_builtin; `design_block_manager.md` §3.10), которые менеджер берёт
#: в `_start()`. Имя акта ОЗУ — публичного атомарного (вердикт 3).
#: Байт случайности в имени своп-файла: 4 = 8 hex-знаков — коллизия имён при одном ключе невозможна на практике.
SWAP_NAME_RANDOM_BYTES = 4
SWAP_SUFFIX = '.swap'
TMP_SUFFIX = '.tmp'
#: Признак «пересканировать все наблюдаемые файлы» от наблюдателя (переполнение очереди событий ОС).
WATCH_RESCAN = '*'

#: Пустой диапазон — пустое readonly-представление, один объект на процесс (результат чтения всегда `memoryview`).
_EMPTY_VIEW = memoryview(b'')

_REFUSE = 'refuse'
_DONE = 'done'
_OPERATION = 'operation'


class _Operation:
    """Текущая операция смены температуры блока: одна на блок (single-flight), исполняется задачей ядра."""

    __slots__ = ('kind', 'block', 'handle', 'outcome')

    def __init__(self, kind, block):
        self.kind = kind
        self.block = block
        self.handle = None
        self.outcome = None


_Plan = collections.namedtuple('_Plan', 'aged load active forced cool warm drops twins twins_bytes')


def normalize_path(path, case_insensitive):
    """Чистая строковая нормализация абсолютного пути (без обращения к диску); относительный — ошибка.
    Регистр — по флагу платформы, который менеджер узнаёт актом `sys.platform` (вердикт по A-06 второго ревью),
    а не по ОС, под которой случайно исполняется код."""
    if not isinstance(path, str) or not path:
        raise ValueError('путь — непустая строка')
    if not os.path.isabs(path):
        raise ValueError(f'путь должен быть абсолютным: {path!r} (зрячая канонизация — у модуля файлов)')
    normalized = os.path.normpath(path)
    return normalized.casefold() if case_insensitive else normalized


def _under(directory, path):
    return path == directory or path.startswith(directory.rstrip(os.sep) + os.sep)


class KernelBlockManager(KernelSubsystem):
    """Подсистема блоков: реестры, чтение, смена температуры, фоновый своп, целостность, ответы `fs.*`."""

    def __init__(self, kernel):
        super().__init__(kernel, 'blocks')
        settings = kernel.settings
        self._settings = settings
        self._header_size = settings.block_header_size
        self._threshold = settings.block_always_cold_threshold
        self._chunk = settings.block_chunk_size
        self._reaction = settings.block_corrupted_reaction
        self._swap_dir_setting = settings.block_swap_dir
        self._swap_dir = None                      # нормализуется в `_start`, когда известен регистр путей
        self._case_insensitive_paths = False
        self._slots = ReadWriteDict('blocks.slots')
        self._links = ReadWriteDict('blocks.links')        # путь → кортеж ключей блоков-ссылок
        self._swaps = ReadWriteDict('blocks.swaps')        # путь своп-файла → ключ блока
        self._reading = ReadWriteDict('blocks.reading')    # путь → число идущих чтений при создании
        #: Наблюдаемые пути → вид (`FILE_SWAP`/`FILE_LINK`); пишется только из потока цикла событий (создание,
        #: охлаждение, такт), поэтому «посчитать и вытеснить» между двумя записями никто не вклинится.
        self._watched = ReadWriteDict('blocks.watched')
        self._watch_evictions = Atomic(0)
        self._watch_skipped = Atomic(0)
        #: Надгробия — голый `deque`: `append` из обратного вызова слабой ссылки не берёт ни одного замка.
        self._tombstones = collections.deque()
        #: Скоупы тел (концепт 010; `hold.py`): путь файла → число открытых скоупов; id скоупа → путь (`None` —
        #: тело было в памяти). Пишутся под `KernelLock`; решение «удалить файл или отложить» — там же.
        self._file_holds = {}
        self._hold_paths = {}
        self._hold_seq = Atomic(0)
        #: Скоупы, закрытые сборщиком мусора вместо владельца: обратный вызов — один `deque.append`; разбирает такт.
        self._leaked_holds = collections.deque()
        #: Файлы, удаление (своп) или снятие лока (ссылка) которых ждёт закрытия скоупов на путь: путь → {ключ блока →
        #: запись о файле}. Записей на путь несколько: два блока-ссылки на один файл, умершие под скоупом, ждут оба
        #: (ТЗ 1.15ж, пакет 1.16: второе откладывание не затирает первое).
        self._deferred = {}
        self._keys = Atomic(0)
        self._load = Atomic(0)
        self._cools = Atomic(0)
        self._warms = Atomic(0)
        self._flips = Atomic(0)
        self._refusals = Atomic(0)
        self._cold_reads = Atomic(0)
        self._hash_checks = Atomic(0)
        self._corrupted_count = Atomic(0)
        self._reclassified = Atomic(0)
        self._tick = 0
        self._ram = None
        self._start_at, self._target, self._hyst = policy.thresholds(None, settings)
        self._ram_unknown_reported = False
        self._statistics_active = False
        self._twins_bytes = 0
        self._acts = None
        self._memory_act = None
        self._timer = None
        self._cycle_lock = AsyncLock('blocks.cycle')
        self._watch_talon = None
        self._last_report = None

    # --- жизненный цикл ---

    @property
    def case_insensitive_paths(self):
        """Регистр путей платформы (по акту `sys.platform` при старте) — ключи файлов-ссылок и свопа."""
        return self._case_insensitive_paths

    def _normalize_path(self, path):
        return normalize_path(path, self._case_insensitive_paths)

    def _start(self):
        acts = self._kernel.acts
        self._acts = {name: acts.kernel_get_act_atomic(name) for name in act_names.BLOCK_ACT_NAMES + act_names.WATCH_ACT_NAMES}
        self._memory_act = acts.kernel_get_act_atomic(act_names.MEMORY_ACT_NAME)
        system = acts.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system
        self._case_insensitive_paths = system == 'Windows'
        if self._swap_dir_setting is not None:
            self._swap_dir = self._normalize_path(self._swap_dir_setting)
        if self._swap_dir is None:
            self._notify(SEVERITY_WARNING, 'blocks.swap_disabled',
                         'каталог свопа не задан (block_swap_dir): охлаждение выключено, блоки-ссылки работают')
        self._timer = AsyncPeriodicTimer(self._settings.block_swap_period, self._timer_tick, name='blocks.swap',
                                         sanity=self._kernel.is_alive, on_error=self._cycle_failed)
        self._watch_talon = self._acts[act_names.WATCH_BEGIN_ACT_NAME].run(()).value

    async def _shutdown_async(self):
        await stop_kernel_timer_async(self._kernel, self._timer)

    def _shutdown(self):
        timer = self._timer
        if timer is not None and timer.is_running():
            timer.stop()
        # Надгробия и отложенные — синхронными актами; своп-файлы живых блоков остаются (их судьба — у снимков,
        # заход 15); локи живых ссылок снимаются. Скоупы тел при завершении ядра никому не нужны — считаются
        # закрытыми (ТЗ 1.15ж, пакет 2.13: старые-19): иначе лок ОС на чужой файл под отложенной ссылкой держался бы
        # до выхода процесса.
        for slot in self._drain_tombstones():
            self._slots.try_remove(slot.key)
            backing = slot.file
            if backing is not None:
                self._unindex_file(backing, slot.key)
                self._dispose_file(backing, slot.key)
        for path, waiting in tuple(self._deferred.items()):
            del self._deferred[path]
            for key, backing in waiting.items():
                self._unindex_file(backing, key)
                self._dispose_file(backing, key)
        for slot in self._slots.values_snapshot():
            backing = slot.file
            if backing is not None and backing.talon is not None:
                self._acts[act_names.BLOCK_UNLINK_ACT_NAME].run(backing.talon)
                slot.file = backing._replace(talon=None)
        if self._watch_talon is not None:
            self._acts[act_names.WATCH_FINISH_ACT_NAME].run(self._watch_talon)
            self._watch_talon = None
        self._acts = None

    def _on_event_loop_attached(self, loop):
        self._timer.start(loop, spawn=spawn_detached_kernel_task)
        return 0

    # --- служебное ---

    def _cleanup_act(self, name):
        """Акт для `finally`-уборки: после завершения ядра актов нет, убирать нечем и нечего (карантин закрыт) —
        `None`, чтобы уборка не подменяла исходную причину (обычно отмену задачи) вторичной ошибкой."""
        return None if self._acts is None else self._act(name)

    def _act(self, name):
        acts = self._acts
        if acts is None:
            raise BlockStateError('менеджер блоков не стартовал или завершён: актов block.* у него нет')
        return acts[name]

    @staticmethod
    def _check_block(block):
        if not isinstance(block, ByteBlock):
            raise TypeError(f'ожидается ByteBlock, получено {type(block).__name__}')
        if block._slot is None:
            raise BlockStateError('блок не зарегистрирован в менеджере')

    def _fingerprint(self, path):
        """`(размер, mtime_ns)` актом `block.stat`; файла нет — `None`. Зовётся вне `KernelLock`."""
        try:
            size, mtime = self._act(act_names.BLOCK_STAT_ACT_NAME).run(path).value
        except FileNotFoundError:
            return None
        return (size, mtime)

    def _memory(self):
        """Объём ОЗУ машины атомарным актом; неизвестен — один раз WARNING, дальше только абсолютные пороги."""
        total, _available = self._memory_act.run().value
        if total is None and not self._ram_unknown_reported:
            self._ram_unknown_reported = True
            self._notify(SEVERITY_WARNING, 'blocks.ram_unknown',
                         'объём ОЗУ машины неизвестен (sys.memory.info): пороги свопа — только абсолютные')
        return total

    def _describe_mismatch(self, expected, actual):
        if actual is None:
            return 'файл отсутствует'
        parts = []
        if expected[0] != actual[0]:
            parts.append(f'размер {expected[0]} → {actual[0]}')
        if expected[1] != actual[1]:
            parts.append(f'время изменения {expected[1]} → {actual[1]}')
        return 'файл изменён снаружи: ' + ', '.join(parts) if parts else 'отпечаток файла изменился'

    def _warn_limited(self, block):
        """WARNING о чтении ошибочного блока — не чаще N раз на блок за такт (вердикт 8); под `KernelLock`."""
        slot = block._slot
        if slot.warn_tick != self._tick:
            slot.warn_tick = self._tick
            slot.warn_count = 0
        if slot.warn_count < self._settings.block_corrupted_warnings_per_tick:
            slot.warn_count += 1
            self._notify(SEVERITY_WARNING, 'blocks.read_of_corrupted',
                         f'чтение ошибочного блока {block._key}: {block._corruption_reason}')

    def _react_corrupted(self, block):
        """Реакция на взведённый флаг при чтении (арх 010 §5); под `KernelLock`."""
        if self._reaction == REACTION_RAISE or (block._file is not None and block._file.strict):
            raise BlockCorruptedError(block._key, block._corruption_reason)
        self._warn_limited(block)

    # --- создание ---

    @atomic_operation('blocks.create_from_bytes')
    def kernel_create_block_from_bytes_atomic(self, data, *, want_cold=False):
        """Создать блок из массива байт (опц. желаемая температура); категорию решает менеджер по размеру."""
        if isinstance(data, (bytearray, memoryview)):
            data = bytes(data)                              # публичная дверь: блок владеет своей копией
        elif not isinstance(data, bytes):
            raise TypeError(f'данные блока — bytes, получено {type(data).__name__}')
        return self._create_from_ram(data, bool(want_cold))

    def _create_from_ram(self, data, want_cold):
        size = len(data)
        header_len = min(size, self._header_size)
        if size <= self._header_size:
            category = ALWAYS_HOT
            header = Header(data)
            mutable = False
        else:
            category = CHANGING if size <= self._threshold else ALWAYS_COLD
            header = Header(bytes(data[:header_len]))
            mutable = True
        storage = FullBody(data, header)
        if category == ALWAYS_COLD and self._swap_dir is None:
            if self._settings.block_no_swap_policy == REACTION_REFUSE:
                raise BlockSourceError(f'блок из {size} байт вечно холодный (порог {self._threshold}), а своп выключен '
                                       f'(block_swap_dir не задан): создание отвергнуто (block_no_swap_policy=refuse)')
            mutable = False                                 # keep_hot: остаётся горячим навсегда
        block = self._register(category, size, header_len, storage, None, mutable)
        if category == ALWAYS_COLD:
            if mutable:
                self._launch(block, OPERATION_COOL)
            else:
                self._notify(SEVERITY_WARNING, 'blocks.no_swap_kept_hot',
                             f'блок {block._key} из {size} байт вечно холодный, но своп выключен: остаётся в ОЗУ '
                             f'(block_no_swap_policy=keep_hot)')
        elif want_cold and category == CHANGING and self._swap_dir is not None:
            self._launch(block, OPERATION_COOL)
        return block

    def _register(self, category, size, header_len, storage, backing, mutable, remote=None):
        """Родить блок и его слот; слот регистрируется последним шагом (исключение раньше — надгробия не будет)."""
        key = self._keys.increment() + 1
        block = ByteBlock(key, size, header_len, category, storage, file=backing, mutable=mutable, remote=remote)
        slot = Slot(block, self._tick, self._on_block_dead)
        block._slot = slot
        self._slots.set(key, slot)
        self._load.add(size if type(storage) is FullBody else header_len)
        if backing is not None:
            self._index_file(backing, key)
        if self._load.get() > self._target and self._timer is not None:
            self._timer.poke()
        return block

    def _index_file(self, backing, key):
        """Реестры путей (под `KernelLock`); подписка наблюдателя — вне замка, у вызывающего (`_watch_add`)."""
        if backing.kind == FILE_LINK:
            self._links.add_or_update(backing.path, (key,), lambda keys: keys + (key,))
        else:
            self._swaps.set(backing.path, key)

    def _on_block_dead(self, slot, _ref):
        # Произвольный поток, произвольная точка (в том числе под `KernelLock` или в секции коллекции): только
        # два присваивания без единого замка; всё остальное — такт.
        slot.dead = True
        self._tombstones.append(slot)

    async def kernel_create_block_from_file_async(self, path, *, want_cold=False, link=True, fingerprint=None):
        """Создать блок из содержимого файла: больше порога → блок-ссылка без копирования (`link=False` — копия в
        своп вечно холодным: файл чужого ядра под его удержанием ссылкой не берётся, 1.15е §2.9); иначе копия
        (горячая, либо холодная в своп по просьбе). `fingerprint` — ожидаемые `(размер, mtime_ns)` из записи
        отправителя: файл другой — `BlockSourceError` до чтения. Своп-файл ядра источником быть не может."""
        path = self._normalize_path(path)
        if self._is_swap_path(path):
            raise BlockSourceError(f'{path}: своп-файл ядра источником блока быть не может (концепт 010)')
        actual = self._fingerprint(path)
        if actual is None:
            raise FileNotFoundError(f'файл не найден: {path}')
        if fingerprint is not None and tuple(fingerprint) != actual:
            raise BlockFingerprintError(f'{path}: файл не тот, что в записи тела '
                                        f'({self._describe_mismatch(tuple(fingerprint), actual)})')
        fingerprint = actual
        size = fingerprint[0]
        if size > self._threshold:
            if link:
                return await self._create_link_async(path, fingerprint)
            if self._swap_dir is None:
                raise BlockSourceError(f'{path}: файл из {size} байт больше порога {self._threshold}, ссылка запрещена, '
                                       f'а своп выключен (block_swap_dir не задан) — копировать некуда')
            return await self._create_cold_copy_async(path, fingerprint, ALWAYS_COLD)
        if want_cold and self._swap_dir is not None and size > self._header_size:
            return await self._create_cold_copy_async(path, fingerprint)
        self._reading.add_or_update(path, 1, lambda count: count + 1)
        try:
            # Одно чтение на всё тело (минимум копий: клон на границе акта — единственная копия в ОЗУ; полученный
            # `bytes` и есть хранилище блока). Помещается в предел разового чтения по валидации настроек.
            body = (await self._act(act_names.BLOCK_WARM_ACT_NAME).run_async(path, 0, size)).value
            after = self._fingerprint(path)
            if after != fingerprint:
                raise BlockSourceError(f'{path}: файл изменился во время создания блока ({self._describe_mismatch(fingerprint, after)})')
            if len(body) != size:
                raise BlockSourceError(f'{path}: файл дал {len(body)} байт из {size} — усечён во время создания блока')
        finally:
            self._reading_done(path)
        return self.kernel_adopt_block_atomic(body)

    @atomic_operation('blocks.adopt')
    def kernel_adopt_block_atomic(self, data):
        """Внутренняя регистрация блока из уже прочитанного массива (файл ≤ порога)."""
        return self._create_from_ram(data, False)

    async def _create_cold_copy_async(self, path, fingerprint, category=CHANGING):
        """Блок, рождённый холодным (меняющий температуру либо вечно холодный — копия файла больше порога, когда
        ссылка запрещена): тело течёт файл → своп окнами, в ОЗУ — шапка и окно (восстановление снимка: тысяча холодных
        блоков не поднимается в ОЗУ, чтобы тут же остыть)."""
        size = fingerprint[0]
        header_len = min(size, self._header_size)
        hashing = self._settings.block_hash_check and size <= self._settings.block_hash_max_size
        swap_path = self._new_swap_path('cold')
        self._reading.add_or_update(path, 1, lambda count: count + 1)
        written = False
        try:
            header_parts = []
            table = []
            total = 0
            write_talon = (await self._act(act_names.BLOCK_WRITE_BEGIN_ACT_NAME).run_async(swap_path + TMP_SUFFIX)).value
            finished = False
            try:
                read_talon = (await self._act(act_names.BLOCK_READ_BEGIN_ACT_NAME).run_async(path, 0, size, self._chunk)).value
                try:
                    while True:
                        piece = (await self._act(act_names.BLOCK_READ_NEXT_ACT_NAME).run_async(read_talon)).value
                        if piece is None:
                            break
                        if len(piece) != min(self._chunk, size - total):
                            raise BlockSourceError(f'{path}: окно {total}+{min(self._chunk, size - total)} дало '
                                                   f'{len(piece)} байт — файл изменился во время создания блока')
                        if total < header_len:
                            header_parts.append(piece[:header_len - total])
                        if hashing:
                            table.append(policy.crc_of(piece))
                        await self._act(act_names.BLOCK_WRITE_NEXT_ACT_NAME).run_async(write_talon, piece)
                        total += len(piece)
                finally:
                    finish = self._cleanup_act(act_names.BLOCK_READ_FINISH_ACT_NAME)
                    if finish is not None:
                        finish.run(read_talon)
                if total != size:
                    raise BlockSourceError(f'{path}: файл дал {total} байт из {size} — усечён во время создания блока')
                finished = True
                await self._act(act_names.BLOCK_WRITE_FINISH_ACT_NAME).run_async(write_talon, swap_path)
                written = True
            finally:
                cancel = None if finished else self._cleanup_act(act_names.BLOCK_WRITE_FINISH_ACT_NAME)
                if cancel is not None:
                    await cancel.run_async(write_talon, None)
            after = self._fingerprint(path)
            if after != fingerprint:
                raise BlockSourceError(f'{path}: файл изменился во время создания блока ({self._describe_mismatch(fingerprint, after)})')
            swap_fingerprint = self._fingerprint(swap_path)
            if swap_fingerprint is None:
                raise BlockReadError(f'{swap_path}: своп-файл исчез сразу после записи')
        except BaseException:
            if written:
                try:
                    self._act(act_names.BLOCK_DELETE_ACT_NAME).run(swap_path)
                except OSError:
                    pass                    # источник уже сообщил об ошибке; осиротевший своп подберёт уборка старта
            raise
        finally:
            self._reading_done(path)
        backing = FileBacking(FILE_SWAP, swap_path, swap_fingerprint, tuple(table) if hashing else None, None)
        block = self.kernel_register_cold_block_atomic(size, b''.join(header_parts), backing, category)
        self._watch_add(swap_path, FILE_SWAP)
        return block

    async def kernel_create_block_from_remote_async(self, size, head, fetch, *, name):
        """Блок с удалённой подложкой (ТЗ 1.15е §2.8): тело живёт у другого мира и читается окнами через вызываемое
        `fetch(offset, size) → awaitable bytes`, которое даёт вызывающий (менеджер о мирах и каналах не знает).
        `head` — первые байты тела из записи (шапка) либо `None` — тогда шапка берётся у источника сразу. Категория —
        по размеру, как у блока из байт; рождается холодным: в ОЗУ только шапка. Тело не больше шапки — обычный
        вечно горячий блок, источник больше не нужен. Нагрев — копия тела окнами в свой своп (`_warm_async`)."""
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise BlockSourceError(f'размер удалённого тела «{name}» — целое ≥ 0, получено {size!r}')
        if not callable(fetch):
            raise BlockSourceError(f'удалённое тело «{name}»: источник окон — вызываемое, получено {type(fetch).__name__}')
        header_len = min(size, self._header_size)
        if head is not None and not isinstance(head, (bytes, bytearray, memoryview)):
            raise BlockSourceError(f'удалённое тело «{name}»: шапка — байты или None, получено {type(head).__name__}')
        if head is None or len(head) < header_len:
            # Шапка чужого мира может быть короче нашей (другая настройка размера шапки) — доспросить начало тела.
            head = await fetch(0, header_len)
            if not isinstance(head, (bytes, bytearray, memoryview)) or len(head) != header_len:
                got = len(head) if isinstance(head, (bytes, bytearray, memoryview)) else type(head).__name__
                raise BlockSourceError(f'удалённое тело «{name}»: окно шапки 0+{header_len} дало {got} вместо '
                                       f'{header_len} байт — источник не совпадает с записью тела')
        head = bytes(memoryview(head)[:header_len])
        return self.kernel_register_remote_block_atomic(size, head, RemoteSource(name, fetch))

    @atomic_operation('blocks.register_remote')
    def kernel_register_remote_block_atomic(self, size, head, source):
        """Внутренняя регистрация блока с удалённой подложкой (шапка уже в руках). Не больше шапки — вечно горячий
        без подложки; иначе холодный с подложкой вместо файла, категория по порогу вечной холодности."""
        if size <= self._header_size:
            return self._register(ALWAYS_HOT, size, len(head), Header(head), None, False)
        category = CHANGING if size <= self._threshold else ALWAYS_COLD
        return self._register(category, size, len(head), Header(head), None, category == CHANGING, remote=source)

    def _new_swap_path(self, label):
        return os.path.join(self._swap_dir,
                            f'{label}-{process_random_bytes(SWAP_NAME_RANDOM_BYTES).hex()}{SWAP_SUFFIX}')

    def _reading_done(self, path):
        found, count = self._reading.try_get(path)
        if found and count <= 1:
            self._reading.try_remove(path)
        elif found:
            self._reading.set(path, count - 1)

    async def open_file_version_async(self, path, size, *, recorded_path=None, recorded_stamp=None, hashes=None,
                                      hash_chunk_size=None, head=None):
        """Ссылка на определённую версию файла с готовой таблицей CRC при её наличии. Читается только шапка."""
        try:
            path = self._normalize_path(path)
        except ValueError as error:
            raise BlockSourceError(str(error)) from error
        if self._is_swap_path(path):
            raise BlockSourceError(f'{path}: своп-файл ядра источником блока быть не может')
        stamp = self._fingerprint(path)
        if stamp is None:
            raise FileNotFoundError(f'файл не найден: {path}')
        if stamp[0] != size:
            raise BlockFingerprintError(f'{path}: размер файла {stamp[0]} вместо {size}')
        if (recorded_stamp is not None and recorded_path is not None and os.path.isabs(recorded_path)
                and self._normalize_path(recorded_path) == path):
            if tuple(recorded_stamp) != stamp:
                raise BlockFingerprintError(f'{path}: {self._describe_mismatch(tuple(recorded_stamp), stamp)}')
        if hashes is None:
            if size and self._settings.block_hash_check and size <= self._settings.block_hash_max_size:
                raise BlockSourceError(f'{path}: нет записанных хешей для обязательной проверки тела')
        elif (not isinstance(hashes, tuple) or type(hash_chunk_size) is not int
              or not 0 < hash_chunk_size <= self._settings.block_max_read_bytes
              or len(hashes) != (size + hash_chunk_size - 1) // hash_chunk_size):
            raise BlockSourceError(f'{path}: таблица записанных хешей не подходит для чтения тела')
        return await self._create_link_async(path, stamp, strict=True, hashes=hashes,
                                             hash_chunk_size=hash_chunk_size, expected_head=head)

    async def _create_link_async(self, path, fingerprint, *, strict=False, hashes=None, hash_chunk_size=None,
                                 expected_head=None):
        size = fingerprint[0]
        if (self._settings.block_watch_exhausted_reaction == REACTION_RAISE and not self._watched.contains(path)
                and not self._watch_room(FILE_LINK)):
            raise BlockWatchLimitError(f'{path}: потолок наблюдений block_watch_limit='
                                       f'{self._settings.block_watch_limit} исчерпан, вытеснить нечего: блок-ссылка '
                                       f'не создан (block_watch_exhausted_reaction=raise)')
        talon = self._act(act_names.BLOCK_LINK_ACT_NAME).run(path, self._settings.block_link_shared_lock).value
        try:
            header_len = min(size, self._header_size)
            if strict:
                header = await self._read_file_version_async(path, fingerprint, hashes, hash_chunk_size, 0, header_len)
                if expected_head is not None:
                    length = min(len(expected_head), len(header))
                    if header[:length] != expected_head[:length]:
                        raise BlockFingerprintError(f'{path}: шапка файла отличается от записанной')
            else:
                pieces = []
                await self._read_range_async(path, 0, header_len, header_len, pieces.append)
                header = b''.join(pieces)
                if len(header) != header_len:
                    raise BlockReadError(f'{path}: шапка прочитана не полностью ({len(header)} из {header_len})')
                if self._settings.block_hash_check and size <= self._settings.block_hash_max_size:
                    table = []
                    await self._read_range_async(path, 0, size, self._chunk, lambda piece: table.append(policy.crc_of(piece)))
                    hashes = tuple(table)
            after = self._fingerprint(path)
            if after != fingerprint:
                raise BlockSourceError(f'{path}: файл изменился во время создания блока-ссылки '
                                       f'({self._describe_mismatch(fingerprint, after)})')
        except BaseException:
            if talon is not None:
                self._act(act_names.BLOCK_UNLINK_ACT_NAME).run(talon)
            raise
        backing = FileBacking(FILE_LINK, path, fingerprint, hashes, talon, hash_chunk_size, strict)
        block = self.kernel_register_link_block_atomic(size, header, backing)
        self._watch_add(path, FILE_LINK)
        return block

    @atomic_operation('blocks.index_file')
    def kernel_index_block_file_atomic(self, backing, key):
        """Внутренняя запись пути своп-файла в реестр (охлаждение идёт вне замка, реестр правится под ним)."""
        self._index_file(backing, key)

    @atomic_operation('blocks.register_link')
    def kernel_register_link_block_atomic(self, size, header, backing):
        """Внутренняя регистрация вечно холодного блока-ссылки (шапка прочитана, лок взят)."""
        return self._register(ALWAYS_COLD, size, len(header), Header(header), backing, False)

    @atomic_operation('blocks.register_cold')
    def kernel_register_cold_block_atomic(self, size, header, backing, category=CHANGING):
        """Внутренняя регистрация блока, рождённого холодным (тело уже в свопе): меняющий температуру либо вечно
        холодный (копия файла больше порога вместо ссылки) — хранилище у второго не меняется никогда."""
        if category not in (CHANGING, ALWAYS_COLD):
            raise BlockCategoryError(f'холодным рождается меняющий температуру или вечно холодный блок, не {category!r}')
        return self._register(category, size, len(header), Header(header), backing, category == CHANGING)

    # --- операции смены температуры ---

    def _launch(self, block, kind):
        """Запустить операцию (или присоединиться к идущей); под `KernelLock`."""
        op = _Operation(kind, block)
        previous = block._op.compare_exchange(None, op)
        if previous is not None:
            return previous
        op.handle = TaskHandle(f'blocks.{kind}:{block._key}')
        # Цикла ещё нет — дверь ядра копит до сигнала; работает без сигнала — прицепляет и шумит (070 §2 шаг 7).
        schedule_or_defer_detached_kernel_task(self._kernel, op.handle, self._operate_async, (op,), reason=f'операции {kind} блока {block._key}')
        return op

    async def _operate_async(self, op):
        block = op.block
        try:
            if op.kind == OPERATION_COOL:
                outcome = await self._cool_async(block)
            else:
                outcome = await self._warm_async(block)
            op.outcome = outcome
            return outcome
        finally:
            block._op.compare_exchange(op, None)
            op.block = None

    async def kernel_request_temperature_async(self, block, temperature):
        """Просьба сменить температуру: решает менеджер; принял — дождаться операции; отказ — честный ответ."""
        self._check_block(block)
        if temperature not in TEMPERATURES:
            raise BlockCategoryError(f'температура — одна из {TEMPERATURES}, получено {temperature!r}')
        verdict, payload = self.kernel_decide_temperature_atomic(block, temperature)
        if verdict == _REFUSE:
            self._refusals.increment()
            return TemperatureOutcome(False, False, payload)
        if verdict == _DONE:
            return TemperatureOutcome(True, False, payload)
        return await payload.handle.result_async(self._kernel.is_alive)

    @atomic_operation('blocks.decide_temperature')
    def kernel_decide_temperature_atomic(self, block, temperature):
        """Внутреннее решение по просьбе: `(refuse, причина)` / `(done, причина)` / `(operation, операция)`."""
        category = block._category
        op = block._op.get()
        if temperature == COLD:
            if category == ALWAYS_HOT:
                return _REFUSE, f'блок {block._key} вечно горячий (≤ шапки): не охлаждается'
            if op is not None:
                if op.kind == OPERATION_COOL:
                    return _OPERATION, op
                return _REFUSE, f'блок {block._key}: идёт нагрев, охлаждение позже'
            if not block.is_hot:
                return _DONE, 'уже холодный'
            backing = block._file
            if self._swap_dir is None and (backing is None or backing.kind != FILE_SWAP):
                return _REFUSE, f'блок {block._key}: своп выключен (block_swap_dir не задан)'
            return _OPERATION, self._launch(block, OPERATION_COOL)
        if category == ALWAYS_COLD:
            return _REFUSE, f'блок {block._key} вечно холодный: не греется никогда'
        if category == ALWAYS_HOT:
            return _DONE, 'вечно горячий'
        if op is not None:
            if op.kind == OPERATION_WARM:
                return _OPERATION, op
            return _REFUSE, f'блок {block._key}: идёт охлаждение, нагрев позже'
        if block.is_hot:
            return _DONE, 'уже горячий'
        if block._corrupted and self._reaction == REACTION_RAISE:
            return _REFUSE, f'блок {block._key} ошибочный ({block._corruption_reason}): при реакции raise не греется'
        if block._file is None:
            if block._remote is None:
                return _REFUSE, f'блок {block._key}: холодный без файла (своп выброшен) — греть нечем'
            if self._swap_dir is None:
                return _REFUSE, (f'блок {block._key}: тело у другого мира, а своп выключен (block_swap_dir не задан) — '
                                 f'копировать некуда')
        return _OPERATION, self._launch(block, OPERATION_WARM)

    @atomic_operation('blocks.commit_temperature')
    def kernel_commit_block_temperature_atomic(self, block, expected, new, kind):
        """Единственная точка смены температуры: CompareExchange хранилища под `KernelLock` + учёт."""
        previous = block._storage.compare_exchange(expected, new)
        if previous is not expected:
            return False
        cost = block._size - block._header_len
        slot = block._slot
        slot.last_flip_tick = self._tick
        if kind == OPERATION_COOL:
            self._load.add(-cost)
            self._cools.increment()
            slot.last_cool_tick = self._tick
        else:
            self._load.add(cost)
            self._warms.increment()
        self._flips.increment()
        return True

    def _defer_slot(self, block):
        block._slot.failed_until_tick = self._tick + policy.FAIL_BACKOFF_TICKS

    async def _cool_async(self, block):
        storage = block._storage.get()
        if type(storage) is not FullBody:
            return TemperatureOutcome(True, False, 'уже холодный')
        backing = block._file
        stale = None
        try:
            if backing is not None and backing.kind == FILE_SWAP:
                if self._fingerprint(backing.path) != backing.fingerprint:
                    # Новый файл, не перезапись на месте: на старый может быть открыт скоуп, а под скоупом
                    # представление тела не меняется; старый файл уйдёт, когда скоупов на него не останется.
                    self._notify(SEVERITY_WARNING, 'blocks.swap_twin_changed',
                                 f'своп-двойник блока {block._key} изменён снаружи ({backing.path}): тело записано '
                                 f'заново из ОЗУ в новый файл')
                    stale = backing
                    backing = await self._write_swap_async(block, storage, None)
            else:
                if self._swap_dir is None:
                    return TemperatureOutcome(False, False, 'своп выключен (block_swap_dir не задан)')
                backing = await self._write_swap_async(block, storage, None)
        except OSError as error:
            self._notify(SEVERITY_ERROR, 'blocks.swap_failed',
                         f'охлаждение блока {block._key} не удалось: {type(error).__name__}: {error}')
            self._defer_slot(block)
            return TemperatureOutcome(True, False, f'запись свопа не удалась: {error}')
        if block._file is not backing:
            block._set_file(backing)
            self.kernel_index_block_file_atomic(backing, block._key)
            self._watch_add(backing.path, FILE_SWAP)
        if stale is not None:
            retired = self.kernel_retire_file_atomic(stale, block._key)
            if retired is not None:
                self._dispose_file(retired, block._key)
        if self.kernel_commit_block_temperature_atomic(block, storage, storage.header, OPERATION_COOL):
            return TemperatureOutcome(True, True, 'охлаждён')
        self._notify(SEVERITY_ERROR, 'blocks.invariant',
                     f'блок {block._key}: хранилище подменено не менеджером во время охлаждения')
        return TemperatureOutcome(True, False, 'хранилище подменено во время охлаждения')

    async def _write_swap_async(self, block, storage, path):
        """Записать тело в своп-файл окнами через `block.write.*` (временный файл → атомарная замена)."""
        if path is None:
            path = self._new_swap_path(str(block._key))
        tmp_path = path + TMP_SUFFIX
        data = storage.data
        view = memoryview(data)
        size = len(view)
        talon = (await self._act(act_names.BLOCK_WRITE_BEGIN_ACT_NAME).run_async(tmp_path)).value
        finished = False
        try:
            for start in range(0, size, self._chunk):
                await self._act(act_names.BLOCK_WRITE_NEXT_ACT_NAME).run_async(talon, bytes(view[start:start + self._chunk]))
            finished = True
            await self._act(act_names.BLOCK_WRITE_FINISH_ACT_NAME).run_async(talon, path)
        finally:
            cancel = None if finished else self._cleanup_act(act_names.BLOCK_WRITE_FINISH_ACT_NAME)
            if cancel is not None:
                await cancel.run_async(talon, None)
        fingerprint = self._fingerprint(path)
        if fingerprint is None:
            raise BlockReadError(f'{path}: своп-файл исчез сразу после записи')
        hashes = None
        if self._settings.block_hash_check and size <= self._settings.block_hash_max_size:
            hashes = await run_blocking(policy.crc_table, data, self._chunk, sanity=self._kernel.is_alive)
        return FileBacking(FILE_SWAP, path, fingerprint, hashes, None)

    async def _warm_async(self, block):
        if block._corrupted:
            if self._reaction == REACTION_RAISE:
                return TemperatureOutcome(False, False, f'блок {block._key} ошибочный: при реакции raise не греется')
            backing = block._file
            if backing is not None:
                actual = self._fingerprint(backing.path)
                if actual is not None and actual[0] > self._threshold:
                    self.kernel_reclassify_block_atomic(block, actual[0])
                    return TemperatureOutcome(False, False, f'файл блока {block._key} вырос до {actual[0]} байт (порог '
                                                            f'{self._threshold}): блок переклассифицирован в вечно холодный')
        backing = block._file
        if backing is None and block._remote is not None:
            try:
                backing = await self._copy_remote_to_swap_async(block, block._remote)
            except BlockReadError as error:
                return TemperatureOutcome(True, False, f'тело у другого мира не скопировано: {error}')
            except OSError as error:
                self._notify(SEVERITY_ERROR, 'blocks.swap_failed',
                             f'копия удалённого тела блока {block._key} в своп не удалась: {type(error).__name__}: {error}')
                self._defer_slot(block)
                return TemperatureOutcome(True, False, f'запись свопа не удалась: {error}')
        if backing is None:
            return TemperatureOutcome(False, False, f'блок {block._key}: холодный без файла — греть нечем')
        header = block._storage.get()
        if type(header) is FullBody:
            return TemperatureOutcome(True, False, 'уже горячий')
        size = block._size
        path = backing.path
        try:
            before = self._fingerprint(path)
            if before is None:
                self.kernel_mark_block_corrupted_atomic(block, f'файл отсутствует: {path}')
                return TemperatureOutcome(False, False, 'файл блока отсутствует')
            if before != backing.fingerprint:
                self.kernel_mark_block_corrupted_atomic(block, self._describe_mismatch(backing.fingerprint, before))
                if self._reaction == REACTION_RAISE:
                    return TemperatureOutcome(False, False, 'файл блока изменён снаружи')
            # Одно чтение на всё тело: клон на границе акта — единственная копия, `bytes` становится хранилищем.
            body = (await self._act(act_names.BLOCK_WARM_ACT_NAME).run_async(path, 0, size)).value
            if len(body) != size:
                self.kernel_mark_block_corrupted_atomic(block, f'файл усечён: прочитано {len(body)} байт из {size}')
                return TemperatureOutcome(False, False, 'файл блока усечён')
            hashes = backing.hashes
            if hashes is not None:
                view = memoryview(body)
                for index, start in enumerate(range(0, size, self._chunk)):
                    self._hash_checks.increment()
                    if policy.crc_of(view[start:start + self._chunk]) != hashes[index]:
                        self.kernel_mark_block_corrupted_atomic(block, f'хеш куска {index} не совпал')
                        return TemperatureOutcome(False, False, 'хеш куска не совпал: рваное тело в ОЗУ не ставится')
            after = self._fingerprint(path)
            if after != before:
                self.kernel_mark_block_corrupted_atomic(block, self._describe_mismatch(before, after))
                return TemperatureOutcome(False, False, 'файл блока изменился во время нагрева')
        except OSError as error:
            self._notify(SEVERITY_ERROR, 'blocks.warm_failed',
                         f'нагрев блока {block._key} не удался: {type(error).__name__}: {error}')
            self._defer_slot(block)
            return TemperatureOutcome(True, False, f'чтение свопа не удалось: {error}')
        new = FullBody(body, header)
        if self.kernel_commit_block_temperature_atomic(block, header, new, OPERATION_WARM):
            return TemperatureOutcome(True, True, 'нагрет')
        self._notify(SEVERITY_ERROR, 'blocks.invariant',
                     f'блок {block._key}: хранилище подменено не менеджером во время нагрева')
        return TemperatureOutcome(True, False, 'хранилище подменено во время нагрева')

    # --- флаг «ошибочный» и переклассификация ---

    @atomic_operation('blocks.mark_corrupted')
    def kernel_mark_block_corrupted_atomic(self, block, reason):
        """Взвести флаг «ошибочный» (снять нельзя никому — функции не существует); WARNING `blocks.corrupted`."""
        self._check_block(block)
        if not isinstance(reason, str) or not reason:
            raise ValueError('причина пометки — непустая строка')
        if block._mark_corrupted(reason):
            self._corrupted_count.increment()
            self._notify(SEVERITY_WARNING, 'blocks.corrupted',
                         f'блок {block._key} ({block._category}, {block._size} байт) помечен ошибочным: {reason}')
            return True
        return False

    @atomic_operation('blocks.reclassify')
    def kernel_reclassify_block_atomic(self, block, actual_size):
        """Внутренняя переклассификация ошибочного блока в вечно холодный (арх 010 §4)."""
        if block._reclassify_always_cold():
            self._reclassified.increment()
            self._notify(SEVERITY_INFO, 'blocks.reclassified',
                         f'блок {block._key}: файл вырос до {actual_size} байт (порог {self._threshold}) — '
                         f'переклассифицирован в вечно холодный, нагрев запрещён')

    # --- чтение ---

    @atomic_operation('blocks.try_read')
    def kernel_try_read_block_atomic(self, block, offset, size):
        """Синхронная попытка: readonly `memoryview` (шапка у любого, тело у горячего) либо `None` — байтов в ОЗУ нет."""
        return self._try_read(block, offset, size, block._storage.get())

    @atomic_operation('blocks.begin_read')
    def kernel_begin_block_read_atomic(self, block, offset, size):
        """Начать чтение одной операцией (ТЗ 1.15ж, пакет 1.16): `(байты, None, None)` — диапазон в ОЗУ (та же
        попытка, что `kernel_try_read_block_atomic`), иначе `(None, id скоупа, запись о файле или None)` — файл блока
        закреплён за внутренним скоупом чтения по тому же хранилищу, что видела попытка. Нагрев между попыткой и
        закреплением невозможен по построению: смена температуры — атомарная операция под тем же замком."""
        storage = block._storage.get()
        view = self._try_read(block, offset, size, storage, verify_file=True)
        if view is not None:
            return view, None, None
        hold_id, backing = self._pin(block, storage)
        return None, hold_id, backing

    def _try_read(self, block, offset, size, storage, *, verify_file=False):
        """Под `KernelLock`, по данному хранилищу: проверки, попытка из ОЗУ, статистика, флаг «ошибочный» дважды."""
        self._check_block(block)
        self._check_range(block, offset, size)
        if size == 0:
            return _EMPTY_VIEW
        warned = False
        if block._corrupted:
            self._react_corrupted(block)
            warned = True
        if verify_file and block._file is not None and block._file.strict:
            return None                        # даже шапка асинхронно читается с проверкой версии файла
        if type(storage) is FullBody:
            result = memoryview(storage.data)[offset:offset + size]
        elif offset + size <= block._header_len:
            result = memoryview(storage.data)[offset:offset + size]
        else:
            result = None
        reads = block._reads
        if reads is not None:
            reads.increment()
        if block._corrupted and not warned:
            self._react_corrupted(block)
        return result

    def _check_range(self, block, offset, size):
        if not isinstance(offset, int) or not isinstance(size, int) or isinstance(offset, bool) or isinstance(size, bool):
            raise BlockRangeError(f'смещение и размер — целые, получено {offset!r}, {size!r}')
        if offset < 0 or size < 0 or offset + size > block._size:
            raise BlockRangeError(f'диапазон {offset}+{size} вне блока {block._key} размером {block._size}')
        if size > self._settings.block_max_read_bytes:
            raise BlockRangeError(f'разовое чтение {size} байт больше предела block_max_read_bytes='
                                  f'{self._settings.block_max_read_bytes}')

    async def kernel_read_block_async(self, block, offset, size):
        """Асинхронное чтение: одна атомарная «начать чтение» — байты из ОЗУ либо закреплённый файл (своп или
        ссылка), который читается актами; файл держится на время чтения (концепт 010: внутри системы —
        автоматически): между окнами такт мог бы нагреть блок и удалить двойник по бюджету."""
        result, hold_id, backing = self.kernel_begin_block_read_atomic(block, offset, size)
        if result is not None:
            return result
        try:
            if backing is None:
                remote = block._remote
                if remote is not None:
                    # Гонка с нагревом безобидна: подложка снимается одной записью вместе с установкой файла, и
                    # читатель видит либо её, либо файл; взятая до снятия ссылка годна — владелец отвечает, пока жив.
                    return await self._read_remote_async(block, remote, offset, size)
                raise BlockStateError(f'блок {block._key} холодный без файла: читать неоткуда')
            return await self._read_from_file_async(block, backing, offset, size)
        finally:
            if self._acts is not None:                  # ядро завершилось — учёт скоупов уже никому не нужен
                self.kernel_release_block_file_atomic(hold_id)

    async def _read_from_file_async(self, block, backing, offset, size):
        if backing.strict:
            try:
                data = await self._read_file_version_async(backing.path, backing.fingerprint, backing.hashes,
                                                          backing.hash_chunk_size, offset, size)
            except (BlockReadError, BlockFingerprintError, FileNotFoundError) as error:
                self.kernel_mark_block_corrupted_atomic(block, str(error))
                raise
            self.kernel_account_cold_read_atomic(block)
            return memoryview(data)
        path = backing.path
        before = self._fingerprint(path)
        if before is None:
            self.kernel_mark_block_corrupted_atomic(block, f'файл отсутствует: {path}')
            self.kernel_account_cold_read_atomic(block)
            raise BlockReadError(f'файл блока {block._key} отсутствует: {path}')
        if before != backing.fingerprint:
            self.kernel_mark_block_corrupted_atomic(block, self._describe_mismatch(backing.fingerprint, before))
            self.kernel_account_cold_read_atomic(block)         # при raise — исключение здесь
        hashes = backing.hashes
        if hashes is not None:
            start, length, first = policy.chunk_span(offset, size, self._chunk, block._size)
        else:
            start, length, first = offset, size, 0
        pieces = []

        def receive(piece):
            if hashes is not None:
                index = first + len(pieces)
                self._hash_checks.increment()
                if index >= len(hashes) or policy.crc_of(piece) != hashes[index]:
                    self.kernel_mark_block_corrupted_atomic(block, f'хеш куска {index} не совпал')
                    self.kernel_account_cold_read_atomic(block)
            pieces.append(piece)

        total = await self._read_range_async(path, start, length, self._chunk, receive)
        after = self._fingerprint(path)
        if after != before:
            self.kernel_mark_block_corrupted_atomic(block, self._describe_mismatch(before, after))
        if total < length:
            if not block._corrupted:
                self.kernel_mark_block_corrupted_atomic(block, f'файл усечён: прочитано {total} из {length} байт')
            self.kernel_account_cold_read_atomic(block)
            raise BlockReadError(f'блок {block._key}: файл {path} дал {total} байт из {length} — усечён')
        self.kernel_account_cold_read_atomic(block)
        data = pieces[0] if len(pieces) == 1 else b''.join(pieces)
        skip = offset - start
        return memoryview(data)[skip:skip + size]

    async def _read_file_version_async(self, path, fingerprint, hashes, hash_chunk_size, offset, size):
        if self._fingerprint(path) != fingerprint:
            raise BlockFingerprintError(f'{path}: версия файла изменилась')
        if size == 0:
            return b''
        window = self._chunk
        start, length, first = offset, size, 0
        if hashes is not None:
            window = hash_chunk_size
            start, length, first = policy.chunk_span(offset, size, window, fingerprint[0])
        pieces = []

        def receive(piece):
            if hashes is not None:
                index = first + len(pieces)
                self._hash_checks.increment()
                if index >= len(hashes) or policy.crc_of(piece) != hashes[index]:
                    raise BlockReadError(f'{path}: хеш части файла {index} не совпал')
            pieces.append(piece)

        total = await self._read_range_async(path, start, length, window, receive)
        if total != length:
            raise BlockReadError(f'{path}: прочитано {total} из {length} байт файла')
        if self._fingerprint(path) != fingerprint:
            raise BlockFingerprintError(f'{path}: версия файла изменилась во время чтения')
        skip = offset - start
        return b''.join(pieces)[skip:skip + size]

    def _remote_window(self):
        """Окно чтения у другого мира: не больше настройки `request_body_window_bytes` (ТЗ 1.15е §2.12)."""
        return self._settings.request_body_window_bytes

    async def _fetch_window_async(self, block, remote, offset, size):
        """Одно окно у источника: ровно `size` байт, иначе блок ошибочный (вместо отпечатка файла — размер из записи:
        расхождение размера в ответе — порча, ТЗ 1.15е §2.8). Падение источника (владелец ушёл, маршрута нет,
        ошибка в ответе) — та же порча с текстом причины: тело недостижимо, и это свойство блока, не вызова."""
        try:
            piece = await remote.fetch(offset, size)
        except Exception as error:          # источник чужой: любая его ошибка — «тела у владельца больше нет»
            self.kernel_mark_block_corrupted_atomic(block, f'тело у другого мира «{remote.name}» недоступно: '
                                                           f'{type(error).__name__}: {error}')
            self.kernel_account_cold_read_atomic(block)
            raise BlockReadError(f'блок {block._key}: окно {offset}+{size} тела «{remote.name}» у другого мира не '
                                 f'прочитано: {type(error).__name__}: {error}') from error
        if not isinstance(piece, (bytes, bytearray, memoryview)) or len(piece) != size:
            got = len(piece) if isinstance(piece, (bytes, bytearray, memoryview)) else type(piece).__name__
            self.kernel_mark_block_corrupted_atomic(block, f'окно {offset}+{size} тела «{remote.name}» у другого мира '
                                                           f'дало {got} вместо {size} байт')
            self.kernel_account_cold_read_atomic(block)
            raise BlockReadError(f'блок {block._key}: окно {offset}+{size} тела «{remote.name}» дало {got} '
                                 f'вместо {size} байт — размер не сошёлся с записью тела')
        return piece

    async def _read_remote_async(self, block, remote, offset, size):
        """Диапазон тела у другого мира окнами не больше настройки; результат — readonly `memoryview` над байтами."""
        window = self._remote_window()
        pieces = []
        for start in range(offset, offset + size, window):
            pieces.append(await self._fetch_window_async(block, remote, start, min(window, offset + size - start)))
        self.kernel_account_cold_read_atomic(block)
        data = pieces[0] if len(pieces) == 1 else b''.join(bytes(piece) for piece in pieces)
        return memoryview(data).toreadonly() if isinstance(data, (bytearray, memoryview)) else memoryview(data)

    async def _copy_remote_to_swap_async(self, block, remote):
        """Нагрев блока с удалённой подложкой, шаг первый: тело окнами у источника → своп-файл (как рождение холодной
        копии из файла), запись о файле — на блок, подложка снята; дальше — обычный нагрев из свопа. Таблица хешей —
        если кусок таблицы умещается в окно (кусок режется только по границам окон)."""
        size = block._size
        window = self._remote_window()
        step = self._chunk if self._chunk <= window else window
        hashing = (self._settings.block_hash_check and size <= self._settings.block_hash_max_size
                   and step == self._chunk)
        swap_path = self._new_swap_path(f'remote-{block._key}')
        table = []
        written = False
        try:
            write_talon = (await self._act(act_names.BLOCK_WRITE_BEGIN_ACT_NAME).run_async(swap_path + TMP_SUFFIX)).value
            finished = False
            try:
                for start in range(0, size, step):
                    piece = await self._fetch_window_async(block, remote, start, min(step, size - start))
                    if hashing:
                        table.append(policy.crc_of(piece))
                    await self._act(act_names.BLOCK_WRITE_NEXT_ACT_NAME).run_async(write_talon, bytes(piece))
                finished = True
                await self._act(act_names.BLOCK_WRITE_FINISH_ACT_NAME).run_async(write_talon, swap_path)
                written = True
            finally:
                cancel = None if finished else self._cleanup_act(act_names.BLOCK_WRITE_FINISH_ACT_NAME)
                if cancel is not None:
                    await cancel.run_async(write_talon, None)
            fingerprint = self._fingerprint(swap_path)
            if fingerprint is None:
                raise BlockReadError(f'{swap_path}: своп-файл исчез сразу после записи')
        except BaseException:
            if written:
                try:
                    self._act(act_names.BLOCK_DELETE_ACT_NAME).run(swap_path)
                except OSError:
                    pass                    # источник уже сообщил об ошибке; осиротевший своп подберёт уборка старта
            raise
        backing = FileBacking(FILE_SWAP, swap_path, fingerprint, tuple(table) if hashing else None, None)
        block._set_file(backing, drop_remote=True)
        self.kernel_index_block_file_atomic(backing, block._key)
        self._watch_add(swap_path, FILE_SWAP)
        return backing

    @atomic_operation('blocks.account_cold_read')
    def kernel_account_cold_read_atomic(self, block):
        """Завершение чтения из файла: флаг «после» с реакцией, статистика, побудка такта при нужде."""
        if block._corrupted:
            self._react_corrupted(block)
        reads = block._reads
        if reads is not None:
            reads.increment()
        self._cold_reads.increment()
        slot = block._slot
        if (slot.category == CHANGING and policy.is_proven(slot) and self._timer is not None
                and self._load.get() + slot.size - slot.header_len <= self._target - self._hyst):
            self._timer.poke()

    async def _read_range_async(self, path, start, length, window, consume):
        """Прочитать диапазон файла окнами через тройку `block.read.*`; каждое окно — в `consume(piece)`."""
        if length <= 0:
            return 0
        talon = (await self._act(act_names.BLOCK_READ_BEGIN_ACT_NAME).run_async(path, start, length, window)).value
        total = 0
        try:
            while True:
                piece = (await self._act(act_names.BLOCK_READ_NEXT_ACT_NAME).run_async(talon)).value
                if piece is None:
                    return total
                consume(piece)
                total += len(piece)
        finally:
            finish = self._cleanup_act(act_names.BLOCK_READ_FINISH_ACT_NAME)
            if finish is not None:
                finish.run(talon)

    # --- файлы и `fs.*` ---

    def _is_swap_path(self, path):
        return (self._swap_dir is not None and _under(self._swap_dir, path)) or self._swaps.contains(path)

    def _file_use(self, path):
        if self._is_swap_path(path):
            found, key = self._swaps.try_get(path)
            return FileUse(True, FILE_SWAP, (key,) if found else ())
        found, keys = self._links.try_get(path)
        if found and keys:
            return FileUse(True, FILE_LINK, tuple(keys))
        found, count = self._reading.try_get(path)
        if found and count > 0:
            return FileUse(True, FILE_READING, ())
        return FileUse(False, None, ())

    @atomic_operation('blocks.is_file_used')
    def kernel_is_file_used_by_block_atomic(self, path):
        """Используется ли файл блоком сейчас: своп ядра / блок-ссылка / читается при создании (арх 040 §6.2)."""
        return self._file_use(self._normalize_path(path))

    @atomic_operation('blocks.check_file_access')
    def kernel_check_file_access_atomic(self, act_name, path, mutating):
        """Ответ обёртке публичного файлового акта: своп — отказ всегда; файл защищённых настроек модуля — отказ
        всегда (вопрос — менеджеру модулей, ТЗ `TZ_kernel_protected_settings` §2.4: одна дверь на все обёртки, и
        ядерные, и затеняющие модуля файлов); файл под ссылкой при изменении — предупреждение или отказ по настройке
        `block_linked_file_write`. Относительный путь не проверяется."""
        if not isinstance(path, str) or not os.path.isabs(path):
            return None
        if self._kernel.is_started('modules'):
            self._kernel.modules.kernel_check_protected_file_atomic(act_name, path)
        use = self._file_use(self._normalize_path(path))
        if use.kind == FILE_SWAP:
            raise BlockSwapFileError(f'{act_name}: {path} — своп-файл ядра, для fs.* закрыт (концепт 010)')
        if use.used and mutating:
            if self._settings.block_linked_file_write == REACTION_REFUSE:
                raise BlockLinkedFileError(f'{act_name}: файл {path} используется блоком ({use.kind}); изменение '
                                           f'отвергнуто (block_linked_file_write=refuse)')
            self._notify(SEVERITY_WARNING, 'blocks.linked_file_write',
                         f'{act_name} изменяет файл {path}, который используется блоком ({use.kind}, ключи {use.keys})')
        return None

    def _watch_room(self, kind):
        """Найдётся ли место под ещё одно наблюдение вида `kind` (свободный слот или своп-наблюдение под вытеснение)."""
        if self._watched.size() < self._settings.block_watch_limit:
            return True
        return kind == FILE_LINK and self._evictable_swap_watch() is not None

    def _evictable_swap_watch(self):
        for path, kind in self._watched.snapshot():
            if kind == FILE_SWAP:
                return path
        return None

    def _watch_add(self, path, kind):
        """Подписать путь на наблюдение ОС с учётом потолка `block_watch_limit`: ссылка вытесняет своп-наблюдение;
        ссылке без места — реакция по `block_watch_exhausted_reaction`, свопу без места — молча. Вне `KernelLock`."""
        talon = self._watch_talon
        if talon is None or self._watched.contains(path):
            return
        if self._watched.size() >= self._settings.block_watch_limit:
            victim = self._evictable_swap_watch() if kind == FILE_LINK else None
            if victim is None:
                self._watch_skipped.increment()
                if kind == FILE_LINK and self._settings.block_watch_exhausted_reaction == REACTION_WARN:
                    self._notify(SEVERITY_WARNING, 'blocks.watch_limit',
                                 f'потолок наблюдений block_watch_limit={self._settings.block_watch_limit} исчерпан: '
                                 f'файл-ссылка {path} без наблюдения (сверка отпечатков остаётся)')
                return
            self._watch_remove(victim)
            self._watch_evictions.increment()
        try:
            self._act(act_names.WATCH_ADD_ACT_NAME).run(talon, path)
        except OSError as error:
            # Наблюдение — ранний сигнал, не защита: сверка отпечатков до и после чтения работает и без него.
            self._notify(SEVERITY_WARNING, 'blocks.watch_failed', f'наблюдение за {path} не установлено: {error}')
            return
        self._watched.set(path, kind)

    def _watch_remove(self, path):
        talon = self._watch_talon
        if talon is not None and self._watched.try_remove(path)[0]:
            self._act(act_names.WATCH_REMOVE_ACT_NAME).run(talon, path)

    # --- расположение тела наружу и снятие файла с блока (заход 1.11а) ---

    @atomic_operation('blocks.body_location')
    def kernel_get_block_body_location_atomic(self, block):
        """Где лежит тело — в чанковых словах (`BodyLocation`): горячий → в памяти (ссылка на двойник не выдаётся:
        истина в ОЗУ, файл перепишется при охлаждении); холодный со своп-файлом → собственный файл системы;
        блок-ссылка → чужой файл; тело у другого мира (ТЗ 1.15е §2.8) → `remote` без пути; холодный без файла
        (своп выброшен) — читать неоткуда, ошибка состояния."""
        self._check_block(block)
        return self._location(block, block._storage.get())

    def _location(self, block, storage):
        """Под `KernelLock`, по данному хранилищу (попытка, скоуп и расположение одной операции смотрят на одно)."""
        size = block._size
        if type(storage) is FullBody:
            return BodyLocation(PLACEMENT_IN_MEMORY, size, None, None, None, None)
        backing = block._file
        if backing is None:
            if block._remote is not None:
                return BodyLocation(PLACEMENT_REMOTE, size, None, None, None, None)
            raise BlockStateError(f'блок {block._key} холодный без файла: тела нет ни в памяти, ни в файле')
        placement = PLACEMENT_OWN_FILE if backing.kind == FILE_SWAP else PLACEMENT_FOREIGN_FILE
        hash_chunk = (backing.hash_chunk_size or self._chunk) if backing.hashes is not None else None
        return BodyLocation(placement, size, backing.path, backing.fingerprint, backing.hashes, hash_chunk)

    @atomic_operation('blocks.detach_file')
    def kernel_detach_block_file_atomic(self, block):
        """Снять собственный файл с блока (двойник сверх бюджета, своп ошибочного под `raise`): под `KernelLock`
        проверяется, что на файл нет скоупов, и файл снимается с блока и реестра; вернуть запись о файле для
        удаления вне замка либо `None` — скоуп открыт или файла нет. Одна операция с проверкой скоупа: «открыть
        скоуп → спросить расположение» и «решить снять → удалить» линеаризуются одним замком."""
        backing = block._file
        if backing is None or backing.kind != FILE_SWAP or self._held(backing.path):
            return None
        block._set_file(None)
        self._swaps.try_remove(backing.path)
        return backing

    # --- скоупы тел (концепт 010; `hold.py`): закрепление файла тела, пока им пользуются там, где менеджер не видит ---

    def _held(self, path):
        return self._file_holds.get(path, 0) > 0

    def _pin(self, block, storage):
        """Под `KernelLock`, по данному хранилищу: закрепить за новым скоупом файл блока (у горячего тело в памяти —
        закреплять нечего); вернуть `(id скоупа, запись о файле или None)`."""
        backing = None if type(storage) is FullBody else block._file
        path = backing.path if backing is not None else None
        hold_id = self._hold_seq.increment() + 1
        self._hold_paths[hold_id] = path
        if path is not None:
            self._file_holds[path] = self._file_holds.get(path, 0) + 1
        return hold_id, backing

    def _unpin(self, hold_id):
        path = self._hold_paths.pop(hold_id)
        if path is None:
            return
        count = self._file_holds[path] - 1
        if count:
            self._file_holds[path] = count
            return
        del self._file_holds[path]
        if path in self._deferred and self._timer is not None:
            self._timer.poke()

    @atomic_operation('blocks.hold_file')
    def kernel_hold_block_file_atomic(self, block):
        """Открыть скоуп тела (зовёт чанк — `hold_body`): файл, который есть у блока сейчас, не удаляется и
        не переписывается, пока скоуп не закрыт; тело в памяти — скоуп без файла (память держит сборщик). Скоуп
        несёт расположение тела (`location`), вычисленное этой же операцией по тому же хранилищу: путь скоупа и
        путь расположения разойтись не могут (ТЗ 1.15ж, пакет 1.16); холодный без файла — ошибка состояния.
        Закрывает владелец; закрытый сборщиком мусора — закроет такт с WARNING `blocks.hold_leaked`."""
        self._check_block(block)
        storage = block._storage.get()
        location = self._location(block, storage)
        hold_id, backing = self._pin(block, storage)
        hold = BodyHold(self, hold_id, backing.path if backing is not None else None, location)
        finalizer = weakref.finalize(hold, self._leaked_holds.append, hold_id)   # обратный вызов — один append
        finalizer.atexit = False
        hold._arm(finalizer)
        return hold

    @atomic_operation('blocks.release_file')
    def kernel_release_block_file_atomic(self, hold_id):
        """Закрыть скоуп (зовёт `BodyHold.release`); отложенное удаление файла догонит такт."""
        if hold_id not in self._hold_paths:
            raise BlockStateError(f'скоуп тела {hold_id} не существует или уже закрыт')
        self._unpin(hold_id)

    @atomic_operation('blocks.collect_leaked_holds')
    def kernel_collect_leaked_holds_atomic(self):
        """Скоупы, закрытые сборщиком мусора вместо владельца: закрыть и назвать — утечка не молчит."""
        leaked = []
        while True:
            try:
                hold_id = self._leaked_holds.popleft()
            except IndexError:
                break
            if hold_id in self._hold_paths:
                leaked.append(self._hold_paths[hold_id])
                self._unpin(hold_id)
        for path in leaked:
            self._notify(SEVERITY_WARNING, 'blocks.hold_leaked',
                         f'скоуп тела закрыт сборщиком мусора, а не владельцем (файл {path}): утечка скоупа')
        return len(leaked)

    @atomic_operation('blocks.retire_file')
    def kernel_retire_file_atomic(self, backing, key, slot=None):
        """Решить судьбу файла, который блоку больше не нужен (блок умер — `slot`; двойник переписан в новый файл):
        на путь открыт скоуп — отложить (путь остаётся в реестре: для `fs.*` он всё ещё своп ядра), иначе снять
        с реестров и вернуть запись для удаления вне замка. Решение и регистрация скоупов — под одним замком."""
        if slot is not None:
            self._slots.try_remove(slot.key)
        if backing is None:
            return None
        if self._held(backing.path):
            self._deferred.setdefault(backing.path, {})[key] = backing
            return None
        self._unindex_file(backing, key)
        return backing

    @atomic_operation('blocks.take_deferred_files')
    def kernel_take_deferred_files_atomic(self):
        """Отложенные файлы, на которые скоупов больше нет: снять с реестров и отдать на удаление вне замка."""
        ready = []
        for path, waiting in tuple(self._deferred.items()):
            if self._held(path):
                continue
            del self._deferred[path]
            for key, backing in waiting.items():
                self._unindex_file(backing, key)
                ready.append((backing, key))
        return ready

    def _unindex_file(self, backing, key):
        """Снять путь с реестров (под `KernelLock`): своп — запись пути; ссылка — ключ блока из списка пути."""
        if backing.kind == FILE_SWAP:
            self._swaps.try_remove(backing.path)
            return
        self._links.add_or_update(backing.path, (), lambda keys: tuple(k for k in keys if k != key))
        found, keys = self._links.try_get(backing.path)
        if found and not keys:
            self._links.try_remove(backing.path)

    def _dispose_file(self, backing, key):
        """Вне замка: удалить своп-файл или снять лок файла-ссылки, снять наблюдение — синхронными актами."""
        if backing.kind == FILE_SWAP:
            self._watch_remove(backing.path)
            try:
                self._act(act_names.BLOCK_DELETE_ACT_NAME).run(backing.path)
            except OSError as error:
                self._notify(SEVERITY_WARNING, 'blocks.cleanup_failed',
                             f'своп-файл {backing.path} блока {key} не удалён: {error}')
            return
        if not self._links.contains(backing.path):
            self._watch_remove(backing.path)
        if backing.talon is not None:
            self._act(act_names.BLOCK_UNLINK_ACT_NAME).run(backing.talon)

    # --- такт ---

    async def _timer_tick(self, woken):
        if self._acts is None:
            return                          # ядро завершается: такт, разбуженный до остановки таймера, не работает
        await self._run_cycle_async()

    def _cycle_failed(self, error):
        if isinstance(error, BlockStateError) and self._acts is None:
            return                          # такт застал завершение ядра посреди работы — не ошибка
        if self._kernel.is_alive():
            self._notify(SEVERITY_ERROR, 'blocks.cycle_failed', f'такт свопа упал: {type(error).__name__}: {error}')

    async def kernel_run_swap_cycle_async(self):
        """Явный такт фоновой задачи (тесты, панель): тот же код, что у таймера; такты не накладываются."""
        return await self._run_cycle_async()

    async def _run_cycle_async(self):
        async with self._cycle_lock.held(self._kernel.is_alive):
            if self._acts is None:
                raise BlockStateError('менеджер блоков завершён: такт не выполняется')
            self._tick += 1
            tick = self._tick
            self.kernel_collect_leaked_holds_atomic()
            cleared = await self._clear_tombstones_async()
            self._ram = self._memory()
            self._start_at, self._target, self._hyst = policy.thresholds(self._ram, self._settings)
            load_before = self._load.get()
            plan = await run_blocking(self._plan, tick, sanity=self._kernel.is_alive)
            self._load.add(plan.load - load_before)          # самокоррекция дрейфа по живым слотам
            self._statistics_active = plan.active
            cooled = []
            for key in plan.forced:                          # вечно холодные, не доехавшие до свопа: без оглядки на цель
                if await self._cycle_operation(key, COLD):
                    cooled.append(key)
            for key in plan.cool:
                if self._load.get() <= self._target:
                    break
                if await self._cycle_operation(key, COLD):
                    cooled.append(key)
            warmed = []
            limit = self._target - self._hyst
            for key in plan.warm:
                found, slot = self._slots.try_get(key)
                if not found or self._load.get() + slot.size - slot.header_len > limit:
                    continue
                if await self._cycle_operation(key, HOT):
                    warmed.append(key)
            changes = await self._check_watched_async()
            dropped = await self._drop_corrupted_swaps_async(plan.drops)
            twins_deleted = await self._enforce_twin_budget_async(plan.twins, plan.twins_bytes)
            report = CycleReport(tick, plan.aged, tuple(cooled), tuple(warmed), cleared, dropped, twins_deleted,
                                 changes, self._load.get())
            self._last_report = report
            return report

    async def _cycle_operation(self, key, temperature):
        found, slot = self._slots.try_get(key)
        if not found:
            return False
        block = slot.ref()
        if block is None:
            return False
        verdict, payload = self.kernel_decide_temperature_atomic(block, temperature)
        if verdict != _OPERATION:
            return False
        outcome = await payload.handle.result_async(self._kernel.is_alive)
        return bool(outcome.changed)

    def _plan(self, tick):
        """План такта — в пуле потоков, без ввода-вывода: старение, нагрузка, кандидаты (единственный писатель слотов)."""
        entries = []
        load = 0
        cold_changing = 0
        for slot in self._slots.values_snapshot():
            block = slot.ref()
            if block is None or slot.dead:
                continue
            hot = block.is_hot
            load += slot.size if hot else slot.header_len
            if slot.category == CHANGING and not hot:
                cold_changing += 1
            entries.append((slot, block, hot))
        active = load > self._start_at or cold_changing > 0
        aged = 0
        if active:
            for slot, block, hot in entries:
                if slot.category == CHANGING:
                    policy.age(slot, slot.reads.get())
                    aged += 1
        forced, cool, warm, drops, twins = [], [], [], [], []
        twins_bytes = 0
        raise_mode = self._reaction == REACTION_RAISE
        for slot, block, hot in entries:
            idle_op = block._op.get() is None and slot.failed_until_tick <= tick
            if slot.category == CHANGING and idle_op:
                if hot:
                    cool.append(slot)
                elif not (block._corrupted and raise_mode):
                    warm.append(slot)
            elif slot.category == ALWAYS_COLD and hot and idle_op and self._swap_dir is not None:
                forced.append(slot.key)
            backing = block._file
            if backing is not None and backing.kind == FILE_SWAP:
                if hot:
                    twins.append(slot)
                    twins_bytes += slot.size
                elif block._corrupted and raise_mode:
                    drops.append(slot.key)
        twins.sort(key=lambda s: (s.last_cool_tick if s.last_cool_tick is not None else -1, s.key))
        self._twins_bytes = twins_bytes
        return _Plan(aged, load, active, tuple(forced), tuple(policy.plan_cooling(cool, load, self._target)),
                     tuple(policy.plan_warming(warm, load, self._target - self._hyst)), tuple(drops),
                     tuple(s.key for s in twins), twins_bytes)

    # --- надгробия ---

    def _drain_tombstones(self):
        out = []
        while True:
            try:
                out.append(self._tombstones.popleft())
            except IndexError:
                return out

    async def _clear_tombstones_async(self):
        """Похоронить умершие блоки: файл без скоупов — убрать; под скоупом — отложить до его закрытия (надгробие
        остаётся в счётчике); отложенные ранее, чьи скоупы закрылись, — убрать теперь."""
        cleared = 0
        for slot in self._drain_tombstones():
            backing = self.kernel_retire_file_atomic(slot.file, slot.key, slot)
            if backing is not None:
                self._dispose_file(backing, slot.key)
            cleared += 1
        for backing, key in self.kernel_take_deferred_files_atomic():
            self._dispose_file(backing, key)
        return cleared

    async def _drop_corrupted_swaps_async(self, keys):
        dropped = 0
        for key in keys:
            found, slot = self._slots.try_get(key)
            if not found:
                continue
            block = slot.ref()
            if block is None or block.is_hot:
                continue
            backing = self.kernel_detach_block_file_atomic(block)      # под удержанием — None: файл живёт
            if backing is None:
                continue
            self._watch_remove(backing.path)
            self._act(act_names.BLOCK_DELETE_ACT_NAME).run(backing.path)
            dropped += 1
            self._notify(SEVERITY_INFO, 'blocks.corrupted_swap_dropped',
                         f'своп-файл ошибочного блока {key} удалён ({backing.path}): читать его нельзя (реакция raise)')
        return dropped

    async def _enforce_twin_budget_async(self, twin_keys, twins_bytes):
        budget = self._settings.block_swap_twin_budget
        deleted = 0
        for key in twin_keys:
            if twins_bytes <= budget:
                break
            found, slot = self._slots.try_get(key)
            if not found:
                continue
            block = slot.ref()
            if block is None or not block.is_hot or block._op.get() is not None:
                continue
            backing = self.kernel_detach_block_file_atomic(block)      # под удержанием — None: двойник живёт
            if backing is None:
                continue
            self._watch_remove(backing.path)
            self._act(act_names.BLOCK_DELETE_ACT_NAME).run(backing.path)
            twins_bytes -= slot.size
            deleted += 1
        self._twins_bytes = twins_bytes
        return deleted

    async def _check_watched_async(self):
        """События наблюдателя файлов: сверить отпечатки изменившихся, предупредить, по настройке — пометить."""
        talon = self._watch_talon
        if talon is None:
            return 0
        changed = self._act(act_names.WATCH_NEXT_ACT_NAME).run(talon).value
        if not changed:
            return 0
        paths = set(changed)
        rescan = WATCH_RESCAN in paths
        count = 0
        for slot in self._slots.values_snapshot():
            backing = slot.file
            if backing is None or not (rescan or backing.path in paths):
                continue
            block = slot.ref()
            if block is None:
                continue
            actual = self._fingerprint(backing.path)
            if actual == backing.fingerprint:
                continue
            if backing.kind == FILE_SWAP and block.is_hot:
                continue                                    # двойник: истина в ОЗУ, перепишется при охлаждении
            count += 1
            self._notify(SEVERITY_WARNING, 'blocks.file_changed',
                         f'файл под блоком {slot.key} изменён снаружи ({backing.path}): '
                         f'{self._describe_mismatch(backing.fingerprint, actual)}')
            if self._settings.block_watch_marks_corrupted:
                self.kernel_mark_block_corrupted_atomic(block, self._describe_mismatch(backing.fingerprint, actual))
        return count

    # --- диагностика ---

    @atomic_operation('blocks.get_swap_state')
    def kernel_get_swap_state_atomic(self):
        """Неизменяемый снимок состояния менеджера (тесты, панель)."""
        counts = {ALWAYS_HOT: 0, CHANGING: 0, ALWAYS_COLD: 0}
        hot = cold = 0
        for slot in self._slots.values_snapshot():
            block = slot.ref()
            if block is None or slot.dead:
                continue
            counts[slot.category] += 1
            if block.is_hot:
                hot += 1
            else:
                cold += 1
        return SwapState(
            tick=self._tick, load=self._load.get(), ram=self._ram, start=self._start_at, target=self._target,
            hysteresis=self._hyst, swap_enabled=self._swap_dir is not None, statistics_active=self._statistics_active,
            blocks_total=hot + cold, hot=hot, cold=cold, always_hot=counts[ALWAYS_HOT], changing=counts[CHANGING],
            always_cold=counts[ALWAYS_COLD], links=self._links.size(), swaps=self._swaps.size(),
            cools=self._cools.get(), warms=self._warms.get(), flips=self._flips.get(), refusals=self._refusals.get(),
            cold_reads=self._cold_reads.get(), hash_checks=self._hash_checks.get(),
            corrupted=self._corrupted_count.get(), reclassified=self._reclassified.get(),
            tombstones=len(self._tombstones) + sum(len(waiting) for waiting in self._deferred.values()),
            held=len(self._hold_paths),
            twins_bytes=self._twins_bytes, watched=self._watched.size(), watch_evictions=self._watch_evictions.get(),
            watch_skipped=self._watch_skipped.get())

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(self.kernel_get_swap_state_atomic()._asdict())
        snapshot['slots'] = [slot.debug_snapshot() for slot in self._slots.values_snapshot()]
        snapshot['timer'] = self._timer.debug_snapshot() if self._timer is not None else None
        snapshot['last_report'] = self._last_report._asdict() if self._last_report is not None else None
        return snapshot

