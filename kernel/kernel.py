# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Kernel` — тонкий владелец-композитор подсистем (арх 040 §1.1; навык `kernel` §2–§3).

Один живой экземпляр на процесс. Сборка двухфазная: фаза 1 — конструкторы (каждая подсистема делает только
своё; обращение к другой подсистеме через `Kernel` в этой фазе — ошибка фазы сборки, рантайм-гейт), фаза 2 —
`_start()` по списку зависимостей; `_shutdown()` — в обратном порядке. Заглушек будущих подсистем нет:
список пополняют заходы. Публичного синглтона нет: ссылку на ядро получают подсистемы при создании и
модули через `ModuleContext` (заход 1.13). Ядро — библиотека: не владеет лупом, не ставит сигналов.

Правило «один `Kernel` на процесс» выражено статическим полем класса (`Kernel._alive_kernel`) под
Interlocked-сторожем (`Kernel._alive_flag`, CompareExchange 0→1) — состояние самого класса-синглтона,
а не глобальный объект уровня модуля; снаружи поле не видно (арх 040 §1.1).
"""

from kernel.activities.manager import KernelActivityManager
from kernel.acts import names as act_names
from kernel.acts.manager import KernelExternalActsManager
from kernel.atomic import atomic_operation, pure_operation, silent_acts_scope
from kernel.blocks.manager import KernelBlockManager
from kernel.clock.manager import KernelClock
from kernel.file_watch.manager import KernelFileWatch
from kernel.boot_record import BootRecord, FileWrite
from kernel.action_context import action_context_snapshot
from kernel.events import KernelEventManager
from kernel.config import KernelConfig
from kernel.errors import ErrorPolicies, KernelErrorManager
from kernel.globals.manager import KernelGlobalVariablesManager
from kernel.launch_config import LaunchConfiguration, system_root
from kernel.channels.manager import KernelChannelManager
from kernel.channels.uplink import UplinkSpec
from kernel.rooms.manager import KernelRoomManager
from kernel.world_lock.manager import KernelWorldLockManager
from kernel import __version__, language as language_module
from kernel.rules.engine import KernelRulesEngine
from kernel.tools import printing
from kernel.tools.manager import KernelToolManager
from kernel.multimodal.manager import KernelMultimodalManager
from kernel.snapshots.manager import KernelSnapshotManager
from kernel.modules.manager import KernelModuleManager
from kernel.workers import events as _worker_events  # noqa: F401 — объявление событий пула до старта менеджера событий
from kernel.entities.random import process_random, process_random_bytes
from kernel.lib import base_codecs
from kernel.lib.encoding import detect_text_encoding
from kernel.lib import yaml
from kernel.lib.paths import is_absolute_path, sanitize_path
from kernel.lib.repetition import find_repetition
from kernel.lib import similarity, wildcards
from kernel.render.renderer import TextRenderer
from kernel.includes.driver import Includes
from kernel.integrity import IntegrityChecker, KernelIntegrityError, check_table_shape, listing_of_kernel, digest
from kernel.lib import module_hash
from kernel.lock import KernelLock
from kernel.bootlog import BootLogger
from kernel.notifications import KernelNotifications, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.settings import KernelSettings
from kernel.tasks import schedule_kernel_task
from sync.atomic import Atomic
from sync.async_floor import AsyncManualResetEvent
from sync.base import LEVEL_COLLECTION, LEVEL_KERNEL_LOCK, holders_alive_sanity, running_loop_or_none
from sync.collections_rw import ReadWriteQueue
from sync.errors import WaitExhaustedError
from sync.locks import Lock


class KernelAlreadyAliveError(RuntimeError):
    """Второй живой `Kernel` в процессе."""


class KernelBuildPhaseError(RuntimeError):
    """Подсистема обратилась к другой подсистеме в фазе конструкторов."""


class KernelNotAliveError(RuntimeError):
    """Обращение к ядру после `shutdown`."""


#: Уровень замка цикла: внутри `KernelLock`, снаружи коллекций слоя.
LEVEL_EVENT_LOOP = (LEVEL_KERNEL_LOCK + LEVEL_COLLECTION) // 2
#: Потолок одного обращения к генератору случайности за байтами: 65 536 байт — 8192 слова генератора по четыре
#: сложения и сдвига, порядка миллисекунды под замком ядра; больше — уже поток, которого никто не просил.
RANDOM_BYTES_MAX = 65536
#: Шаг сетки `[0, 1)` у `kernel_random_float_atomic`: 2⁻⁵³ — мантисса double.
_FLOAT_STEP = 1.0 / (1 << 53)


class Kernel:
    """Композитор: создаёт и держит подсистемы; порядок `_start` — список зависимостей (навык `kernel` §3)."""

    #: Порядок зависимостей (арх 040 §1.1 «Порядок загрузки подсистем ядра»): `KernelLock` — первым; менеджер
    #: актов — вторым (время и случайность ядро узнаёт только актами); затем оповещения и события; менеджер
    #: блоков — после событий (оповещает при старте, рождает задачи; ходит на диск актами `block.*`); менеджер
    #: активностей — после блоков (ленты держат сообщения с чанками, чанки — блоки; вердикт 1.6); менеджер глобальных —
    #: после актов и событий (регистрирует тип события, память трогает только актами; навык `globals-manager` §0);
    #: движок правил — после глобальных (живые параметры `{{global.*}}` читает актом глобальных; записка 1.9 §1);
    #: менеджер тулов — после движка (обвязка стоит на активностях, событиях, актах и языке; приложение к ТЗ 1.10);
    #: менеджер модулей — последним: загрузка модулей дёргает всё остальное (навык `kernel` §3; заход 1.13).
    #: Каналы миров — после глобальных (зеркалирование и заявки корню — их клиенты внутренними обработчиками волн) и до
    #: движка правил; процессные комнаты — после тулов (тело комнаты — исполнение тула-комнаты; заход 1.14).
    #: Изменение настроек извне (`config`) — после событий: ему нужны акты записи файла и событие с вето (ТЗ 1.15е-0 §3).
    #: Воронка ошибок (`errors`) — сразу за ними: ей нужны оповещения и события, а доклады идут от всех, кто стартует
    #: позже (заход 1.16). Грубые часы (`clock`) — сразу за актами: первый снимок — актами времени, всё, что стартует
    #: позже, уже может мерить сроки секундомером (заход К-2 ТЗ 2.6). Наблюдатель ФС (`file_watch`) — за блоками: ему
    #: нужны акты (приватный `watch.stamp`), часы и воронка ошибок; модулям он нужен до их загрузки (ТЗ
    #: `TZ_kernel_fs_watcher` §1.6).
    SUBSYSTEMS = (('lock', KernelLock), ('acts', KernelExternalActsManager), ('clock', KernelClock),
                  ('notifications', KernelNotifications),
                  ('events', KernelEventManager), ('config', KernelConfig), ('errors', KernelErrorManager),
                  ('blocks', KernelBlockManager), ('file_watch', KernelFileWatch),
                  ('activities', KernelActivityManager),
                  ('globals', KernelGlobalVariablesManager), ('channels', KernelChannelManager),
                  ('rooms', KernelRoomManager), ('world_lock', KernelWorldLockManager), ('rules', KernelRulesEngine),
                  ('tools', KernelToolManager),
                  ('multimodal', KernelMultimodalManager), ('snapshots', KernelSnapshotManager),
                  ('modules', KernelModuleManager))
    #: Статическое состояние класса: какое ядро собирается или живёт в процессе (один `Kernel` на процесс).
    _alive_kernel = None
    #: Сторож «второго ядра нет» — Interlocked-операция (арх 040 §1.1): 0 — процесс без ядра, 1 — ядро занято.
    _alive_flag = Atomic(0)

    def __init__(self, settings=None, bootlog_path=None, subsystems=None, uplink=None, launch=None, boot_reads=(),
                 kernel_table=None, error_policies=None):
        self._settings = settings if settings is not None else KernelSettings()
        if not isinstance(self._settings, KernelSettings):
            raise TypeError('settings — KernelSettings')
        #: Политики ошибок от хозяина (`error_processing.toml` после `tomllib`, 080 §4): форма — сразу, до сборки;
        #: `None` — умолчания (встроенное ядро).
        self._error_policies = ErrorPolicies.from_raw(error_policies)
        if uplink is not None and not isinstance(uplink, UplinkSpec):
            raise TypeError(f'uplink — UplinkSpec (канал процесса вверх от точки входа), получено {type(uplink).__name__}')
        if launch is not None and not isinstance(launch, LaunchConfiguration):
            raise TypeError(f'launch — LaunchConfiguration, получено {type(launch).__name__}')
        #: Канал процесса вверх (070 §2 п.1; ТЗ 1.14 §1 п.1): дескрипторы дала точка входа; нет — встраивание.
        self._uplink_spec = uplink
        #: Конфигурация запуска процесса: по ней тело процессной комнаты собирает argv ребёнка; нет — родить нечем.
        self._launch = launch
        #: Таблица хешей ядра (`kernel_table.toml` после `tomllib`) — дал до-ядерный `main`, как табель модулей;
        #: `None` — сверки нет. Форма проверяется сразу, до сборки.
        self._kernel_table = check_table_shape(kernel_table) if kernel_table is not None else None
        self._bootlog = BootLogger(bootlog_path)
        #: Запись сборки (070 §2 п.3): прочитанное точкой входа мимо актов; запечатывается на «boot complete».
        self._boot_reads = tuple(boot_reads)
        BootRecord(reads=self._boot_reads)                      # форма проверяется сразу, до сборки
        self._boot_writes = (FileWrite(bootlog_path, 'a'),) if bootlog_path is not None else ()
        self._boot_record = None
        self._subsystems = {}
        self._order = tuple(name for name, _ in (subsystems if subsystems is not None else self.SUBSYSTEMS))
        self._started = []
        self._stopped = []
        self._phase = 'constructing'
        self._constructing = None
        self._alive = False
        self._event_loop = None
        #: Задачи, поставленные через дверь `kernel/tasks.py` до сигнала «цикл запущен»: сигнал стравливает их первыми.
        self._deferred_tasks = ReadWriteQueue('kernel.deferred_tasks')
        #: Замок цикла: «цикл есть?» + постановка в отложенные и «поставить цикл» + стравливание — неделимы друг
        #: против друга (второе ревью, R-01): иначе задача из потока между проверкой и сигналом терялась навсегда.
        #: Берётся и под `KernelLock`, и из потоков; под ним — только очередь отложенных (коллекция слоя).
        self._loop_lock = Lock('kernel.event_loop', level=LEVEL_EVENT_LOOP, floor_check=False)
        self._loop_sanity = holders_alive_sanity(self._loop_lock)
        self._language = None
        self._cpu_count = None
        self._executable = None
        self._kernel_hash = None
        self._kernel_environment = None
        #: Рендерер текста ядра (арх 040 §6.4): объект без состояния, реестра и жизненного цикла — не подсистема;
        #: к подсистемам обращается только при рендере, после сборки.
        self._text_renderer = TextRenderer(self)
        #: Включения файлов (арх 040 §6.3): объект без состояния за тремя дверями `kernel_*_includes_*`.
        self._includes = Includes(self)
        #: Штатное завершение (070 §6; ТЗ 1.13 §2.3): первый вызывающий побеждает (CompareExchange 0→1), остальные
        #: ждут события завершения и получают тот же код выхода.
        self._shutdown_claimed = Atomic(0)
        self._shutdown_completed = AsyncManualResetEvent(name='kernel.shutdown_completed')
        self._exit_code = None
        # Флаг — сам факт «ядро собирается или живёт»: проверять `is_alive()` нельзя, окно между
        # регистрацией и стартом пустило бы второе ядро. CompareExchange 0→1 выигрывает ровно один конструктор.
        if Kernel._alive_flag.compare_exchange(0, 1) != 0:
            raise KernelAlreadyAliveError('в процессе уже живёт Kernel: один экземпляр на процесс (арх 040 §1.1)')
        Kernel._alive_kernel = self
        try:
            for name, factory in (subsystems if subsystems is not None else self.SUBSYSTEMS):
                self._constructing = name
                self._subsystems[name] = factory(self)
                self._bootlog.write('kernel', SEVERITY_INFO, 'kernel.boot', f'создан {name}')
            self._constructing = None
            self._phase = 'starting'
            self._alive = True
            for name in self._order:
                self._subsystems[name]._start()
                self._started.append(name)
                if name == 'acts':
                    # Явный шаг сборки (приложение §15 п. 6): язык системы известен с момента, когда есть акт `sys.locale`;
                    # с этого же момента boot-лог пишется только актом (вердикт по A-02 второго ревью).
                    self._resolve_language()
                    self._resolve_cpu_count()
                    self._resolve_executable()
                    self._resolve_integrity()
                    self._bootlog.rebind_to_acts(self.acts.kernel_get_act_atomic(act_names.FS_FILE_APPEND_ACT_NAME),
                                                 self._bootlog_failed)
                self.notifications.kernel_notify_atomic(SEVERITY_INFO, 'kernel.boot', f'_start {name}', source='kernel')
                self._bootlog.flush()                      # контрольная точка сборки — вне замка
            self._phase = 'running'
            self.notifications.kernel_notify_atomic(SEVERITY_INFO, 'kernel.boot', 'boot complete', source='kernel')
            self._seal_boot_record()
            self._bootlog.flush()                          # последняя веха сборки лежит в файле, когда сборка вернулась
            if not self._settings.bootlog_whole_run:
                self._bootlog.close()
        except BaseException as error:
            # Сборка не удалась: стартовавшие подсистемы гасятся в обратном порядке — тем же порядком, что `shutdown()`
            # (хвост boot-лога дописывается актом до гашения актов; ТЗ 1.15ж, пакет 1.14: П-1); вторичная ошибка
            # отката исходную не затирает — она в примечании к ней; место в процессе освобождается всегда.
            self._alive = False
            self._phase = 'failed'
            try:
                for name in reversed(self._started):
                    if name == 'acts':
                        self._bootlog.rebind_direct()
                    self._subsystems[name]._shutdown()
            except BaseException as secondary:
                error.add_note(f'при откате сборки упало ещё: {type(secondary).__name__}: {secondary}')
            finally:
                self._bootlog.close()
                Kernel._release_alive(self)
            raise

    def _bootlog_failed(self, error, path):
        """Доклад писаря boot-лога (из его потока): акт записи отказал, лог `path` погашен — одно WARNING."""
        if self._alive:
            self.notifications.kernel_notify_atomic(
                SEVERITY_WARNING, 'kernel.bootlog_failed',
                f'boot-лог {path!r} погашен: акт fs.file.append отказал: {type(error).__name__}: {error}',
                source='kernel')

    # --- доступ к подсистемам ---

    def _subsystem_for(self, name):
        if self._phase == 'constructing':
            raise KernelBuildPhaseError(
                f'подсистема «{self._constructing}» обращается к «{name}» в фазе конструкторов: связи через Kernel — '
                f'только в _start() (двухфазная сборка, арх 040 §1.1)')
        try:
            return self._subsystems[name]
        except KeyError:
            raise KeyError(f'подсистемы «{name}» в ядре нет; есть: {", ".join(self._order)}') from None

    @property
    def lock(self):
        return self._subsystem_for('lock')

    @property
    def clock(self):
        return self._subsystem_for('clock')

    @property
    def file_watch(self):
        return self._subsystem_for('file_watch')

    @property
    def notifications(self):
        return self._subsystem_for('notifications')

    @property
    def events(self):
        return self._subsystem_for('events')

    @property
    def config(self):
        return self._subsystem_for('config')

    @property
    def errors(self):
        return self._subsystem_for('errors')

    @property
    def errors_or_none(self):
        """Воронка ошибок или `None` — ядро, собранное без неё (тесты отдельных подсистем): точки перехвата тогда
        ведут себя строго — исключение летит вызывающему, как до воронки."""
        if self._phase == 'constructing':
            return None
        return self._subsystems.get('errors')

    @property
    def error_policies(self):
        """Разобранные политики ошибок, данные хозяином (воронка берёт их в конструкторе)."""
        return self._error_policies

    @property
    def acts(self):
        return self._subsystem_for('acts')

    @property
    def blocks(self):
        return self._subsystem_for('blocks')

    @property
    def activities(self):
        return self._subsystem_for('activities')

    @property
    def globals(self):
        return self._subsystem_for('globals')

    @property
    def channels(self):
        return self._subsystem_for('channels')

    @property
    def rooms(self):
        return self._subsystem_for('rooms')

    @property
    def world_lock(self):
        return self._subsystem_for('world_lock')

    @property
    def uplink_spec(self):
        """Что точка входа дала ядру для канала процесса вверх, или `None`."""
        return self._uplink_spec

    @property
    def launch_configuration(self):
        """Конфигурация запуска процесса (`LaunchConfiguration`) или `None` — ядро собрано без точки входа."""
        return self._launch

    @property
    def rules(self):
        return self._subsystem_for('rules')

    @property
    def tools(self):
        return self._subsystem_for('tools')

    @property
    def multimodal(self):
        return self._subsystem_for('multimodal')

    @property
    def snapshots(self):
        return self._subsystem_for('snapshots')

    @property
    def modules(self):
        return self._subsystem_for('modules')

    def subsystem(self, name):
        return self._subsystem_for(name)

    def subsystem_names(self):
        return self._order

    @property
    def settings(self):
        return self._settings

    @atomic_operation('kernel.replace_settings')
    def kernel_replace_settings_atomic(self, settings):
        """Подмена живого объекта настроек `live`-изменением (ТЗ 1.15е-0 §3; зовёт `KernelConfig`, модулю не отдаётся):
        объект неизменяем, меняется ссылка — читатели видят либо прежний, либо новый целиком."""
        if not isinstance(settings, KernelSettings):
            raise TypeError('settings — KernelSettings')
        self._settings = settings

    def _resolve_language(self):
        """Шаг сборки: язык системы по настройке `kernel_language`, при `auto` — язык ОС атомарным актом `sys.locale`
        (менеджер актов уже стартовал). Дальше значение неизменно; глобальную `kernel_language` пишет менеджер
        глобальных при своём старте (публичная точка правды для модулей, агентов и других процессов)."""
        setting = self._settings.kernel_language
        locale_text = None
        if setting == language_module.AUTO:
            with silent_acts_scope():
                locale_text = self.acts.kernel_get_act_atomic(act_names.LOCALE_ACT_NAME).run().value
        self._language = language_module.resolve_language(setting, locale_text)

    def _resolve_cpu_count(self):
        """Шаг сборки (по образцу языка системы): число логических ядер — один раз за жизнь процесса атомарным актом
        `sys.cpu_count` (менеджер актов уже стартовал). Дальше значение неизменно; глобальную `kernel_cpu_count` пишет
        менеджер глобальных при своём старте в корневом процессе (публичная точка правды для модулей и процессов)."""
        with silent_acts_scope():
            self._cpu_count = self.acts.kernel_get_act_atomic(act_names.CPU_COUNT_ACT_NAME).run().value

    def _resolve_executable(self):
        """Шаг сборки: путь интерпретатора текущего процесса — один раз атомарным актом `sys.executable` (арх
        041_builtin домен `sys`; арх 040: неизменное значение внешней среды узнаётся один раз и хранится)."""
        with silent_acts_scope():
            self._executable = self.acts.kernel_get_act_atomic(act_names.EXECUTABLE_ACT_NAME).run().value

    def _resolve_integrity(self):
        """Шаг сборки (ТЗ 1.15 §1 п.31): среда — кортеж из атомарного акта `sys.platform`; хеш ядра — дайджест перечня
        `kernel/` и `sync/` корня системы (один раз на процесс, `kernel.integrity`); при включённой настройке и данной
        таблице перечень сверяется с ней — расхождение есть отказ сборки (код ядра целиком критичен)."""
        with silent_acts_scope():
            self._kernel_environment = tuple(self.acts.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value)
            listing = listing_of_kernel(IntegrityChecker(self.acts), system_root())
        self._kernel_hash = digest(listing)
        if not self._settings.kernel_integrity_check:
            self.notifications.kernel_notify_atomic(SEVERITY_INFO, 'kernel.integrity_disabled',
                                                    'сверка кода ядра с таблицей выключена настройкой kernel_integrity_check',
                                                    source='kernel')
            return
        if self._kernel_table is None:
            self.notifications.kernel_notify_atomic(SEVERITY_INFO, 'kernel.integrity_unchecked',
                                                    'таблица хешей ядра не дана: код ядра не сверялся', source='kernel')
            return
        report = module_hash.compare(self._kernel_table, listing)
        if not report.ok:
            raise KernelIntegrityError(f'код ядра не сошёлся с таблицей хешей: {report.describe()}')

    @property
    def code_hash(self):
        """Хеш кода ядра (md5 перечня `kernel/` и `sync/`), только чтение: определён шагом сборки после старта менеджера
        актов; дубль — глобальная `kernel_hash`; снимок берёт отсюда, ни одного акта на кадр."""
        if self._kernel_hash is None:
            raise KernelBuildPhaseError('хеш ядра ещё не определён: шаг сборки идёт после старта менеджера актов')
        return self._kernel_hash

    @property
    def environment(self):
        """Среда процесса `(система, релиз, машина, версия python)` из акта `sys.platform`, только чтение; дубль —
        глобальная `kernel_local_environment`."""
        if self._kernel_environment is None:
            raise KernelBuildPhaseError('среда ещё не определена: шаг сборки идёт после старта менеджера актов')
        return self._kernel_environment

    @property
    def executable(self):
        """Путь интерпретатора текущего процесса, только чтение: определён шагом сборки после старта менеджера актов;
        им запускаются процессы-воркеры (`045`), акт заново не зовётся."""
        if self._executable is None:
            raise KernelBuildPhaseError('путь интерпретатора ещё не определён: шаг сборки идёт после старта менеджера актов')
        return self._executable

    @property
    def cpu_count(self):
        """Число логических ядер машины, только чтение: определено явным шагом сборки после старта менеджера актов;
        умолчания всех, кому оно нужно (потолок пула воркеров), берут его отсюда, а не зовут акт заново."""
        if self._cpu_count is None:
            raise KernelBuildPhaseError('число ядер ещё не определено: шаг сборки идёт после старта менеджера актов')
        return self._cpu_count

    @property
    def language(self):
        """Язык системы (`ru` / `en`), только чтение: определён явным шагом сборки после старта менеджера актов;
        умолчание всех функций с параметром языка."""
        if self._language is None:
            raise KernelBuildPhaseError('язык системы ещё не определён: шаг сборки идёт после старта менеджера актов')
        return self._language

    @property
    def bootlog_path(self):
        """Путь файла boot-лога, пока он открыт, или `None`."""
        return self._bootlog.path

    @property
    def bootlog_writer(self):
        return self._bootlog

    # --- жизнь ---

    def is_alive(self):
        return self._alive

    def start_order(self):
        return tuple(self._started)

    def is_started(self, name):
        """Прошла ли подсистема фазу `_start()` (для тех, кто стартует раньше и зависит от неё лениво)."""
        return name in self._started

    def shutdown_order(self):
        return tuple(self._stopped)

    def shutdown(self):
        """Финализация подсистем в обратном порядке; ядро становится мёртвым, место в процессе освобождается."""
        if not self._alive:
            raise KernelNotAliveError('Kernel уже завершён')
        self.notifications.kernel_notify_atomic(SEVERITY_INFO, 'kernel.boot', 'shutdown', source='kernel')
        try:
            for name in reversed(self._started):
                if name == 'acts':
                    self._bootlog.rebind_direct()      # актов не станет — остаток строк дописывается ими сейчас
                self._subsystems[name]._shutdown()
                self._stopped.append(name)
        finally:
            self._alive = False
            self._phase = 'stopped'
            self._bootlog.close()
            Kernel._release_alive(self)

    # --- штатное завершение (070 §6; ТЗ 1.13 §2.3) ---

    @property
    def exit_code(self):
        """Код выхода, заданный `kernel_shutdown_async`; `None` — завершение не начиналось."""
        return self._exit_code

    @property
    def shutdown_completed(self):
        """Событие «штатное завершение закончено» — на нём `main` ждёт выхода из цикла."""
        return self._shutdown_completed

    def is_shutting_down(self):
        return self._shutdown_claimed.get() != 0

    async def kernel_shutdown_async(self, exit_code=0):
        """Штатное завершение системы (070 §6): событие «система завершается» → выгрузка модулей в обратном
        порядке загрузки → асинхронная финализация подсистем в обратном порядке старта (пулы) → синхронный
        `shutdown()`. Первый вызывающий делает работу; параллельные ждут и получают тот же код выхода. Победитель
        упал посреди (ТЗ 1.15ж, пакет 1.13: S-01) — ядро всё равно финализируется `shutdown()` (ошибка финализации
        поднимается поверх исходной, та — в `__context__`), код выхода — переданный либо 1, исключение — победителю."""
        if not isinstance(exit_code, int) or isinstance(exit_code, bool):
            raise TypeError(f'код выхода — целое, получено {exit_code!r}')
        completed = self._shutdown_completed
        if self._shutdown_claimed.compare_exchange(0, 1) != 0:
            while not completed.try_wait():
                try:
                    await completed.wait(lambda: not completed.try_wait())
                except WaitExhaustedError:
                    continue                    # взведено между квантом и проверкой актуальности — перепроверить
            return self._exit_code
        if not self._alive:
            completed.set()
            raise KernelNotAliveError('Kernel уже завершён')
        self._exit_code = exit_code
        try:
            self.modules.announce_shutdown_atomic(exit_code)
            await self.modules.unload_all_async()
            for name in reversed(self._started):
                await self._subsystems[name]._shutdown_async()
            self.shutdown()
        except BaseException as error:
            self._exit_code = exit_code or 1
            if self._alive:                          # доклад — пока кольцо и stderr-дубль живы: после shutdown() тишина
                self.notifications.kernel_notify_atomic(
                    SEVERITY_ERROR, 'kernel.shutdown_failed',
                    f'штатное завершение упало: {type(error).__name__}: {error}; ядро финализируется, код выхода '
                    f'{self._exit_code}', source='kernel')
                self.shutdown()
            raise
        finally:
            completed.set()
        return exit_code

    @classmethod
    def _release_alive(cls, kernel):
        if cls._alive_kernel is kernel:
            cls._alive_kernel = None
            cls._alive_flag.set(0)      # поле очищено раньше флага: победитель следующего 0→1 видит пустое поле

    # --- цикл событий ---

    @property
    def event_loop(self):
        """Цикл, который ядру дал `main` сигналом «цикл запущен», или `None` до него."""
        return self._event_loop

    def try_defer_task(self, handle, fn, args, context):
        """Отложить задачу до сигнала «цикл запущен», если цикла ещё нет: `(True, None)`; цикл уже известен —
        `(False, цикл)`, и ставит задачу вызывающий. Проверка и постановка — под замком цикла, против сигнала
        неделимы. Зовёт дверь `kernel/tasks.py`."""
        with self._loop_lock.held(self._loop_sanity):
            loop = self._event_loop
            if loop is None:
                self._deferred_tasks.enqueue((handle, fn, args, context))
                return True, None
            return False, loop

    def deferred_tasks_count(self):
        """Сколько задач ждёт сигнала «цикл запущен»."""
        return self._deferred_tasks.size()

    def kernel_attach_event_loop_non_atomic(self):
        """Сигнал «цикл запущен» (070 §2 шаг 7): зовётся `main` изнутри работающего цикла, один раз.

        Ядро циклом не владеет и само его не ищет: до сигнала асинхронные обработчики событий копятся у
        менеджера событий, по сигналу стравливаются в порядке постановки. Возвращает число поставленных
        при стравливании задач; повтор с тем же циклом — 0; другой цикл — ошибка.
        """
        loop = running_loop_or_none()
        if loop is None:
            raise RuntimeError('kernel_attach_event_loop_non_atomic: работающего цикла нет — сигнал даётся изнутри цикла')
        return self._attach_event_loop(loop)

    def _attach_event_loop(self, loop):
        """Прицепить цикл (сигнал `main` или страховка менеджера событий); вернуть число стравленных задач."""
        if not self._alive:
            raise KernelNotAliveError('Kernel не жив: цикл прикреплять некуда')
        with self._loop_lock.held(self._loop_sanity):
            if self._event_loop is loop:
                return 0
            if self._event_loop is not None:
                raise RuntimeError('ядру уже дан другой цикл: один процесс — один цикл')
            self._event_loop = loop
            drained = 0
            # Стравливание под тем же замком: задача, поставленная после него, встаёт в цикл только позже отложенных.
            for handle, fn, args, context in self._deferred_tasks.drain():
                schedule_kernel_task(handle, fn, args, loop, context)
                drained += 1
        for name in self._started:
            drained += int(self._subsystems[name]._on_event_loop_attached(loop) or 0)
        self.notifications.kernel_notify_atomic(SEVERITY_INFO, 'kernel.boot', f'цикл запущен; стравлено задач: {drained}',
                                                source='kernel')
        return drained

    @atomic_operation('kernel.get_action_context')
    def kernel_get_action_context_atomic(self, include_self=False):
        """Снимок-кортеж кадров контекста действия (арх 040 §2.1) — чистая атомарная операция.

        `include_self=False` (по умолчанию): собственный кадр чтения в снимок не входит — стек смысла про
        того, кто действует, а не про то, что его прочитали; `True` — с кадром (вердикт архитектора, 1.3).
        """
        snapshot = action_context_snapshot()
        return snapshot if include_self else snapshot[:-1]

    @atomic_operation('kernel.find_repetition')
    def kernel_find_repetition_atomic(self, sequence, min_period=1, min_repeats=2):
        """Утилита ядра (концепт 040): повторяющийся блок в конце последовательности — `Repetition` или `None`.

        Чистая и быстрая (KMP, O(n)); внутри ядра зовётся либа `kernel.lib.repetition` напрямую, эта операция —
        дверь для модулей. Что считать зацикливанием — решает вызывающий.
        """
        return find_repetition(sequence, min_period=min_period, min_repeats=min_repeats)

    @atomic_operation('kernel.sanitize_path')
    def kernel_sanitize_path_atomic(self, path, anchor=None):
        """Утилита ядра (арх 040 §6.3): очищенный путь без обращений к миру; с якорем — гарантированно внутри
        якорного каталога. Опасный путь — `PathSanitizeError`, не исправление. Внутри ядра зовётся либа
        `kernel.lib.paths` напрямую, эта операция — дверь для модулей."""
        return sanitize_path(path, anchor)

    @atomic_operation('kernel.is_absolute_path')
    def kernel_is_absolute_path_atomic(self, path):
        """Утилита ядра (арх 040 §6.3; решение владельца 03.11): абсолютный ли путь — одно определение на ядро и модули
        (`kernel.lib.paths.is_absolute_path`: корень POSIX, UNC, корень диска Windows `C:/`, `c:\\`, голое `C:`;
        `C:папка` — нет). Чисто текстовая, к диску не ходит; не строка — `TypeError`. Внутри ядра зовётся либа
        напрямую, эта операция — дверь для модулей."""
        return is_absolute_path(path)

    def kernel_fence_markdown_non_atomic(self, text, *, start=0):
        """Оградить буквальный пример Markdown с начала указанной строки."""
        from kernel.atomic import GATE_RENDER, assert_allowed_here
        from kernel.lib.markdown import fenced
        assert_allowed_here(GATE_RENDER)
        return fenced(text, start)

    def kernel_try_render_text_non_atomic(self, template, data=None, options=None):
        """Шаблонный рендер текста (арх 040 §6.4; ТЗ 1.12 §1 п.3): попытка синхронно — текст или `None`, если
        ответ `{{#iif}}` упёрся в асинхронное утверждение без решения. Из-под замка — гейт З-10."""
        return self._text_renderer.try_render(template, data, options)

    async def kernel_render_text_async(self, template, data=None, options=None):
        """Шаблонный рендер текста асинхронно: асинхронные утверждения `{{#iif}}` проверяются честно."""
        return await self._text_renderer.render_async(template, data, options)

    def kernel_parse_text_template_non_atomic(self, template, options=None):
        """Разобрать шаблон один раз (`TextTemplate`) — для многих рендеров (ТЗ 1.12 §2.2 п.10)."""
        return self._text_renderer.parse(template, options)

    def kernel_get_template_data_names_non_atomic(self, template, options=None):
        """Имена мира данных, которые шаблон спросит у вызывающего (арх 040 §6.4; ТЗ 2.5 К-3): пути `{{…}}`
        подстановок, условий и их веток, перебираемый путь `each` — по месту в тексте, без повторов; тело `each`,
        `this`, `@index`, `../`, `global.*`, `now.*` — нет. Шаблон — текст (разбор с `options`) или `TextTemplate`.
        Чтобы собрать данные заранее одной пачкой (ключи описаний тулов → резолвер владельца)."""
        return self._text_renderer.data_names(template, options)

    def kernel_get_template_lod_branch_counts_non_atomic(self, template, options=None):
        """Число веток каждого блока `{{#lod}}` шаблона — и вложенного — по месту в тексте (арх 040 §6.4; решение
        архитектора 23.10): шаг спуска уровня детализации = 1 / наибольшее число. Блоков нет — пустой кортеж. Шаблон —
        текст (разбор с `options`) или `TextTemplate`."""
        return self._text_renderer.lod_branch_counts(template, options)

    async def kernel_collect_includes_async(self, text=None, *, path=None, base_path=None, options=None):
        """Включения файлов (арх 040 §6.3): построить граф всех включений текста (с `base_path`) или файла `path` и
        вернуть кеш `IncludeCache` (путь → текст + отпечаток). Читает актами `fs.file.*` от имени вызывающего."""
        return await self._includes.collect_async(text, path=path, base_path=base_path, options=options)

    async def kernel_expand_includes_async(self, text, base_path, options=None, cache=None):
        """Развернуть директивы включений: что есть в кеше — из него, чего нет — актом, с записью в кеш."""
        return await self._includes.expand_async(text, base_path, options, cache)

    def kernel_expand_includes_non_atomic(self, text, base_path, options, cache):
        """Развернуть директивы только из кеша; файла нет в кеше — `IncludeNotCachedError` (на диск — никогда)."""
        return self._includes.expand_sync(text, base_path, options, cache)

    @pure_operation('kernel.generate_tool_call_text')
    def kernel_generate_tool_call_text_atomic(self, tool_name, arguments, *, payload=None):
        """Утилита ядра (арх 040 §6.3; ТЗ `TZ_kernel_tool_call_text`): эталонный текст вызова тула — строгий YAML,
        `tool:` и аргументы, вложения видимыми именами, нагрузка тула высшего порядка вторым документом после `---`.
        Чистая: замка не берёт, лент и реестров не трогает, секреты не заглушает. Сообщение кладёт вызывающий
        обычной дверью добавления или правки; чанки вложений — тоже он (это его аргументы)."""
        arguments = printing.check_call(tool_name, arguments, payload)
        return printing.format_tool_call(tool_name, arguments, payload)

    @pure_operation('kernel.match_wildcard')
    def kernel_match_wildcard_atomic(self, pattern, text, *, case_sensitive=True, classes=False):
        """Утилита ядра (арх 040 §6.3; решение владельца 23.10): подходит ли `text` под маску `pattern` целиком — `*`,
        `?`, экранирование `\\`; с `classes` — ещё `[a-z]`, `[!a-z]`. Без регулярок (маска бывает от агента). Чистая:
        дверь для модулей к либе `kernel.lib.wildcards`."""
        return wildcards.matches(pattern, text, case_sensitive=case_sensitive, classes=classes)

    @pure_operation('kernel.edit_distance')
    def kernel_edit_distance_atomic(self, left, right, *, limit=None, transpositions=False):
        """Утилита ядра (арх 040 §6.3; решение владельца 23.10): расстояние правки (Левенштейн; с `transpositions`
        перестановка соседних — одна правка); `limit` — отсечение, больше — `limit + 1`. Чистая: дверь к либе
        `kernel.lib.similarity`."""
        return similarity.edit_distance(left, right, limit=limit, transpositions=transpositions)

    @pure_operation('kernel.string_similarity')
    def kernel_string_similarity_atomic(self, left, right, *, threshold=0.0, transpositions=False):
        """Утилита ядра (арх 040 §6.3; решение владельца 23.10): сходство `1 − расстояние / длина длинной` (0…1);
        ниже `threshold` точное значение не считается. Чистая: дверь к либе `kernel.lib.similarity`."""
        return similarity.similarity(left, right, threshold=threshold, transpositions=transpositions)

    def kernel_parse_strict_yaml_non_atomic(self, text):
        """Утилита ядра (040 §6.3; ТЗ `TZ_kernel_strict_yaml_door`): документы строгого YAML кортежем — тем же парсером,
        что разбирает эталонную печать вызова тула и первое сообщение инструментальной активности. Битый текст —
        `ValueError` со строкой и колонкой; не строка — `TypeError`. Внутри — YAML ядра со строгим профилем
        (`schema='strict'`, ТЗ «полный YAML в ядре» §5): кавычки и flow читаются, якоря, ссылки, теги — ошибка."""
        return yaml.load_all(text, schema='strict')

    def kernel_dump_strict_yaml_non_atomic(self, value, *, documents=False):
        """Утилита ядра (040 §6.3; ТЗ 2.5 §6 К-2): структура → текст строгого YAML — пара к
        `kernel_parse_strict_yaml_non_atomic`, тот же писатель, что у эталонной печати вызова тула; разбор текста
        возвращает ту же структуру. `documents=True` — список документов через `---`. Чистая: замка не берёт, лент не
        трогает. Внутри — YAML ядра со строгим профилем."""
        return yaml.dump_all(value, schema='strict') if documents else yaml.dump(value, schema='strict')

    def kernel_load_yaml_non_atomic(self, text, *, schema=None, documents=False, lenient=False):
        """Утилита ядра (040 §6.3; ТЗ «полный YAML в ядре» §3): текст YAML 1.2 (str или bytes) → значение; `documents`
        — все документы кортежем. Схема: `None` — по директиве `%YAML` (1.1 → `yaml11`), иначе ядерная 1.2; явно —
        `core`, `json`, `failsafe`, `yaml11`, `strict`. `lenient` — лояльный режим для текста, который пишет модель
        (решение владельца 10.11): поблажки только там, где стандарт отказал бы — двоеточие в значении на строке ключа,
        незакрытые кавычки и текст за закрывающей кавычкой (остаток строки — текстом); правильный YAML читается как в
        обычном; со `strict` — `ValueError`. Незнакомый тег — `Tagged`; битый текст — `YamlError` (`ValueError`:
        строка, позиция, ступень), потолок — `YamlLimitError`. Чистая."""
        if documents:
            return yaml.load_all(text, schema=schema, lenient=lenient)
        return yaml.load(text, schema=schema, lenient=lenient)

    def kernel_dump_yaml_non_atomic(self, value, *, schema=None, documents=False, indent=2, width=100,
                                    sort_keys=False):
        """Утилита ядра (040 §6.3): значение → текст YAML (с завершающим переводом строки); `documents` — список
        документов через `---`. Одна структура — всегда одни и те же байты (стабильный вывод). Чистая."""
        if documents:
            return yaml.dump_all(value, schema=schema, indent=indent, width=width, sort_keys=sort_keys)
        return yaml.dump(value, schema=schema, indent=indent, width=width, sort_keys=sort_keys)

    def kernel_load_yaml_document_non_atomic(self, text, *, schema=None):
        """Утилита ядра (040 §6.3): документ YAML для круговой правки — живой объект `Document` (`value`, `get`,
        `set`, `delete`, `insert` по пути; методы без ввода-вывода): нетронутое при записи — байт в байт."""
        return yaml.load_document(text, schema=schema)

    def kernel_dump_yaml_document_non_atomic(self, document):
        """Утилита ядра (040 §6.3): текст документа круговой правки с прежними комментариями и форматированием."""
        return yaml.dump_document(document)

    def kernel_detect_text_encoding_non_atomic(self, sample):
        """Утилита ядра (арх 040 §6.3): `(имя кодека, уверенность 0–1)` по образцу до 2 КБ; дверь для модулей
        к либе `kernel.lib.encoding`."""
        return detect_text_encoding(sample)

    # --- генератор случайности ядра для модулей (арх 040 §6.3) ---

    @atomic_operation('kernel.random_bytes')
    def kernel_random_bytes_atomic(self, count):
        """Утилита ядра: `count` случайных байт из процессного генератора ядра (тот же, что даёт id и талоны; засеян
        один раз актом `sys.random.bytes`, дальше актов нет). Не криптостойкий: ключи, токены, соли — актом."""
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(f'число байт — целое, получено {type(count).__name__}')
        if not 0 <= count <= RANDOM_BYTES_MAX:
            raise ValueError(f'число байт — 0…{RANDOM_BYTES_MAX}, получено {count}')
        return process_random().next_bytes(count)

    @atomic_operation('kernel.random_below')
    def kernel_random_below_atomic(self, bound):
        """Утилита ядра: равномерное целое в `[0, bound)` без смещения (отбрасывание хвоста, не остаток)."""
        if isinstance(bound, bool) or not isinstance(bound, int):
            raise TypeError(f'граница — целое, получено {type(bound).__name__}')
        return process_random().next_below(bound)

    @atomic_operation('kernel.random_float')
    def kernel_random_float_atomic(self):
        """Утилита ядра: равномерное `float` в `[0, 1)` — 53 старших бита слова генератора × 2⁻⁵³ (мантисса double:
        все значения сетки равновероятны, 1.0 недостижимо)."""
        return (process_random().next_u64() >> 11) * _FLOAT_STEP

    # --- кодеки base-N для модулей (арх 040 §6.3; либа `kernel.lib.base_codecs`) ---

    def kernel_encode_base_non_atomic(self, data, scheme, **options):
        """Утилита ядра: байты → текст схемы (`base16` / `base32` / `base32hex` / `base64` / `base64url` / `base85` /
        `ascii85`); параметры схемы — по `kernel.lib.base_codecs`. Неатомарная: данные бывают мегабайтами."""
        return base_codecs.encode(data, scheme, **options)

    def kernel_decode_base_non_atomic(self, text, scheme, **options):
        """Утилита ядра: текст схемы → байты; битый вход — `BaseDecodeError` (наследник `ValueError`) с позицией и
        видом ошибки; вход или результат сверх потолка — `BaseLimitError`."""
        return base_codecs.decode(text, scheme, **options)

    def kernel_create_base_encoder_non_atomic(self, scheme, **options):
        """Утилита ядра: потоковый кодировщик схемы — `feed(bytes) → str`, `finish() → str`."""
        return base_codecs.create_encoder(scheme, **options)

    def kernel_create_base_decoder_non_atomic(self, scheme, **options):
        """Утилита ядра: потоковый декодировщик схемы — `feed(str | bytes) → bytes`, `finish() → bytes`."""
        return base_codecs.create_decoder(scheme, **options)

    def _seal_boot_record(self):
        lines = self._bootlog.stop_remembering() if self._boot_writes else ()
        self._boot_record = BootRecord(self._boot_reads, self._boot_writes, tuple(lines))

    @atomic_operation('kernel.get_version')
    def kernel_get_version_atomic(self) -> str:
        """Версия программы, исполняемой в текущем процессе."""
        return __version__

    @atomic_operation('kernel.get_boot_record')
    def kernel_get_boot_record_atomic(self):
        """Запечатанная запись сборки (070 §2 п.3–4): файлы, прочитанные точкой входа мимо актов (путь и байты),
        записанные ядром мимо актов (boot-лог), строки boot-лога до «boot complete». Неизменяема."""
        return self._boot_record

    @atomic_operation('kernel.get_launch_configuration')
    def kernel_get_launch_configuration_atomic(self):
        """Конфигурация запуска процесса (070 §2 п.2; ТЗ 1.14 §1 п.9) — неизменяемый `LaunchConfiguration` или `None`
        (ядро встроено, точки входа не было). Читает модуль старта: источник корневой (`root_room`), протокол канала
        вверх, стартовое сообщение."""
        return self._launch

    def debug_snapshot(self):
        return {'alive': self._alive, 'phase': self._phase, 'started': tuple(self._started),
                'event_loop': self._event_loop is not None,
                'subsystems': {name: sub.debug_snapshot() for name, sub in self._subsystems.items()}}
