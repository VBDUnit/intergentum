# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель подсистемы снимков (заходы 1.15б–в; концепт 090; арх 078 §3; ТЗ 1.15 §1 п.1–20; записка
`design_snapshots_and_world_lock.md` §5–§8): виды кадров, политики тел, режимы процессов, имена фактов, причины
отложенности тел, режимы загрузки, шесть смысловых событий с нагрузками и ошибки подсистемы (снятия и загрузки).

События объявляются на уровне процесса (`declare_event_kind`): менеджер событий заводит их при старте раньше, чем
стартует подсистема снимков, — как у актов (арх 041 §7).
"""
import dataclasses

from kernel.entities.identifiers import Identifier
from kernel.events.declared import declare_event_kind
from kernel.events.model import SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, EventPayload

#: Вид кадра (концепт 090): I — полный, самодостаточный; P — разность к базе.
FRAME_I = 'I'
FRAME_P = 'P'
FRAME_KINDS = (FRAME_I, FRAME_P)

#: Политика тел бинарных чанков в кадре (ТЗ 1.15 §1 п.5): вложить все / не вкладывать (описание) / вложить не
#: больше N байт / вложить только горячие (в ОЗУ).
BODIES_EMBED = 'embed'
BODIES_SKIP = 'skip'
BODIES_LIMIT = 'limit'
BODIES_HOT_ONLY = 'hot_only'
BODIES_POLICIES = (BODIES_EMBED, BODIES_SKIP, BODIES_LIMIT, BODIES_HOT_ONLY)

#: Режим перечня процессов в кадре (ТЗ 1.15 §1 п.10): никакие / дочерние миры / дочерние процессы / все.
PROCESSES_NONE = 'none'
PROCESSES_CHILD_WORLDS = 'child_worlds'
PROCESSES_CHILD_PROCESSES = 'child_processes'
PROCESSES_ALL = 'all'
PROCESSES_MODES = (PROCESSES_NONE, PROCESSES_CHILD_WORLDS, PROCESSES_CHILD_PROCESSES, PROCESSES_ALL)

#: Внешние факты (ТЗ 1.15 §1 п.10): память машины, число процессоров.
FACT_MEMORY = 'memory'
FACT_CPU_COUNT = 'cpu_count'
FACT_NAMES = (FACT_MEMORY, FACT_CPU_COUNT)

#: Каскад сквозных контекстов (ТЗ 1.15 §1 п.21, §2.7; записка §9.2): действия команды родителя зеркалу и запрос кадра.
ACTION_CREATE = 'create'
ACTION_CAPTURE = 'capture'
ACTION_UPDATE = 'update'
ACTION_RELEASE = 'release'
ACTIONS = (ACTION_CREATE, ACTION_CAPTURE, ACTION_UPDATE, ACTION_RELEASE)
#: Запрос кадра: «какой хочешь» (контекст решает сам) / «полный».
REQUEST_ANY = 'any'
REQUEST_FULL = 'full'
REQUESTS = (REQUEST_ANY, REQUEST_FULL)
#: Пометка когерентности в заголовке кадра (записка §9.5; ТЗ §1 п.24, п.37): `None` — рутинный кадр;
#: `(frozen, строго ли, перечень миров без кадра)` — кадр замера под мировым локом (`strict=False`, если хоть один
#: прямой или дальний ребёнок не доставил кадр к дедлайну); `(after_timeout, False, ())` — I неответившего мира,
#: снятый рутинно после «отомри» по команде «полный» с этой подсказкой (канон 090 §5).
COHERENCE_FROZEN = 'frozen'
COHERENCE_AFTER_TIMEOUT = 'after_timeout'
#: Операция мирового лока «сними I зеркала контекста X» (реестр операций лока открыт подсистемам ядра): исполняет
#: поток-держатель каждого мира под своим замком, аргументы — `{context_id, wait}` (сколько секунд ждать кадров
#: прямых детей).
OPERATION_CAPTURE_I = 'snapshots.capture_i'

#: Причина, по которой тело не вложено в кадр (записка §5.4): политика контекста / уже отдано этому контексту с
#: последнего I / холодное при синхронной укладке.
DEFERRED_POLICY = 'policy'
DEFERRED_KNOWN = 'known'
DEFERRED_COLD = 'cold'
DEFERRED_REASONS = (DEFERRED_POLICY, DEFERRED_KNOWN, DEFERRED_COLD)

@dataclasses.dataclass(frozen=True, slots=True)
class CaptureInfo:
    """Описание захвата для функций состояния модулей (ТЗ 1.15е-0 §2): в каком контексте, чей он, какой кадр и с какими
    настройками снимается. Снимок полей на момент атомарной фазы — ни контекста, ни живых объектов внутри: модуль
    решает по нему, что отдавать (трансляционному контексту GUI — мало и часто, трассировке — полно), а не кому-то
    звонит. `selection` — тексты id комнат выборки либо `None` (весь мир процесса); `cascade_id` — id головного контекста
    дерева миров (у зеркала в дочернем мире — не свой id); `bodies_limit` — потолок байт тела при политике `limit`
    (иначе `None`): по нему модуль решает «влезает ли» своё тяжёлое (решение владельца 23.10)."""

    context_id: str
    owner: str
    kind: str
    number: int
    base: int | None
    through: bool
    selection: tuple | None
    bodies: str
    cascade_id: str
    bodies_limit: int | None = None


#: Режимы загрузки (концепт 090 «Загрузка снимка»): замещение — предочистка живого мира и вливание; добавление —
#: вливание без предочистки по правилам слияния.
LOAD_REPLACE = 'replace'
LOAD_ADD = 'add'
LOAD_MODES = (LOAD_REPLACE, LOAD_ADD)
#: Оси правил слияния для непустого мира (арх 090 §6): добавленные → добавить / пропустить; удалённые → удалить /
#: оставить; изменённые → версия снимка / живая.
#: Значения оси «добавленные».
MERGE_ADD = 'add'
MERGE_SKIP = 'skip'
MERGE_ADDED = (MERGE_ADD, MERGE_SKIP)
MERGE_REMOVED = ('delete', 'keep')
MERGE_CHANGED = ('new', 'old')
#: Режимы состояния модулей при загрузке (арх 060): грузить из снимка / не грузить.
MODULE_STATE_LOAD = 'load'
MODULE_STATE_SKIP = 'skip'
MODULE_STATE_MODES = (MODULE_STATE_LOAD, MODULE_STATE_SKIP)
#: Реакция на тело, которого нет в коллекции при материализации (ТЗ §1 п.3): отказ фазы 1 с перечнем / блок
#: «ошибочный» с текстом о проблеме вместо байт.
MISSING_BODY_REFUSE = 'refuse'
MISSING_BODY_CORRUPTED = 'corrupted'
MISSING_BODY_POLICIES = (MISSING_BODY_REFUSE, MISSING_BODY_CORRUPTED)
#: Доставка тел контейнерному ребёнку (ТЗ §1 п.36; записка §9.4): `refuse` — среди адресатов контейнер, операция не
#: начинается; `inline` — байты по каналу в пределах «чанк ≤ X, всего ≤ Y»; `mount` — каталог тел хоста примонтирован
#: в контейнер, пути переписываются; `stub` — контейнерные комнаты не поднимаются (оболочка с телом-обрывом).
CONTAINER_BODIES_REFUSE = 'refuse'
CONTAINER_BODIES_INLINE = 'inline'
CONTAINER_BODIES_MOUNT = 'mount'
CONTAINER_BODIES_STUB = 'stub'
CONTAINER_BODIES_POLICIES = (CONTAINER_BODIES_REFUSE, CONTAINER_BODIES_INLINE, CONTAINER_BODIES_MOUNT,
                             CONTAINER_BODIES_STUB)
#: Переполнение пределов (`inline`) или путь вне общего каталога (`mount`): отказ операции / тело выброшено с
#: предупреждением — у ребёнка чанк ошибочный (`missing_body = corrupted` в параметрах загрузки), остальное едет.
CONTAINER_OVERFLOW_REFUSE = 'refuse'
CONTAINER_OVERFLOW_CORRUPT = 'corrupt'
CONTAINER_OVERFLOW_POLICIES = (CONTAINER_OVERFLOW_REFUSE, CONTAINER_OVERFLOW_CORRUPT)

#: Смысловые события подсистемы (записка §5.6, §8.6; каталог событий, строки 28–30).
CAPTURE_CONTEXT_CREATING = declare_event_kind(
    'capture_context_creating_atomic', SCOPE_UNDER_LOCK,
    'создаётся контекст захвата снимков: владелец и настройки; вето — контекст не создан')
FRAME_COLLECTED = declare_event_kind(
    'frame_collected_atomic', SCOPE_UNDER_LOCK,
    'снимки мира для кадра собраны (конец атомарной фазы, укладка впереди): контекст, вид, номер, база, план кадра')
FRAME_CAPTURED = declare_event_kind(
    'frame_captured_atomic', SCOPE_UNDER_LOCK,
    'кадр снят (атомарная фаза, до укладки в байты): записи кадра подменяемы — цензура и дополнение')
FRAME_RELEASED = declare_event_kind(
    'frame_released_non_atomic', SCOPE_OUTSIDE_LOCK,
    'кадр уложен в байты и отдан владельцу контекста: вид, номер, размер')
SNAPSHOT_LOADING = declare_event_kind(
    'snapshot_loading_atomic', SCOPE_UNDER_LOCK,
    'загрузка снимка началась (начало фазы вливания, под замком, без вето): режим, мир и эпоха снимка, состав')
SNAPSHOT_LOADED = declare_event_kind(
    'snapshot_loaded_atomic', SCOPE_UNDER_LOCK,
    'загрузка снимка кончилась (конец фазы вливания, под замком): режим, эпоха мира, карта переименования, '
    'пропущенные глобальные с отличающимся значением — второй такт модулей')
TOOL_ACTIVITY_RESTORING = declare_event_kind(
    'tool_activity_restoring_atomic', SCOPE_UNDER_LOCK,
    'восстанавливается инструментальная активность: тело, которое дал владелец, подменяемо (`body`); запущенной с '
    'функцией-проверкой подмена `launch_check` возвращает проверку — не вернули — обрыв')


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class CaptureContextPayload(EventPayload):
    """Нагрузка «создаётся контекст захвата»: владелец (идентичность) и настройки (`CaptureSettings`)."""

    owner: str = ''
    settings: object = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FrameCollectedPayload(EventPayload):
    """Нагрузка «снимки собраны»: контекст, владелец, вид, номер, база (`None` у I) и план кадра — кортеж `Planned`
    (лёгкие снимки под замком: пары меты, неизменяемые чанки, готовые записи); только чтение, подмены нет."""

    context_id: str = ''
    owner: str = ''
    kind: str = ''
    number: int = 0
    base: int | None = None
    plan: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FramePayload(EventPayload):
    """Нагрузка «кадр снят»: контекст, владелец, вид, номер и записи кадра (подменяемы: кортеж записей кадра)."""

    context_id: str = ''
    owner: str = ''
    kind: str = ''
    number: int = 0
    records: tuple = ()

    SUBSTITUTABLE = frozenset(('records',))


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FrameReleasedPayload(EventPayload):
    """Нагрузка «кадр отдан»: контекст, владелец, вид, номер, размер в байтах."""

    context_id: str = ''
    owner: str = ''
    kind: str = ''
    number: int = 0
    size: int = 0


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotLoadingPayload(EventPayload):
    """Нагрузка «загрузка началась»: режим, идентичность и эпоха снятого мира, число активностей I-кадра и кадров
    хвоста."""

    mode: str = ''
    world: tuple = ()
    snapshot_epoch: str | None = None
    activities: int = 0
    tail_frames: int = 0


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotLoadedPayload(EventPayload):
    """Нагрузка «загрузка кончилась»: режим, эпоха мира после загрузки, идентичность этого мира, идентичность и
    эпоха снимка, число влитых активностей и воскрешённых тел, карта переименования `{старый текст: новый
    идентификатор}`, пропущенные глобальные `((имя, значение в снимке, живое значение), …)` — только те, где
    значения разошлись."""

    mode: str = ''
    epoch: str = ''
    world: tuple = ()
    snapshot_world: tuple = ()
    snapshot_epoch: str | None = None
    activities: int = 0
    bodies: int = 0
    renames: dict = dataclasses.field(default_factory=dict)
    skipped_globals: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ToolRestoringPayload(EventPayload):
    """Нагрузка «восстанавливается инструментальная активность»: идентификатор, имя тула, владелец, аргументы из записи
    (секретные — заглушкой), был ли запуск с функцией-проверкой (`launch_checked`). Подменяемые поля: `body` — тело
    воскрешения, которое дал владелец (функция-корутина без аргументов; подписчик вправе отдать обёртку над ним — Я2
    ТЗ `module_compress`, решение архитектора 28.10); `launch_check` — функция-корутина без аргументов, которую обвязка
    позовёт до тела (нужна, только если запуск был с проверкой)."""

    activity_id: Identifier | None = None
    tool_name: str = ''
    owner: str | None = None
    arguments: tuple = ()
    launch_checked: bool = False
    body: object = None
    launch_check: object = None

    SUBSTITUTABLE = frozenset(('launch_check', 'body'))


class SnapshotError(RuntimeError):
    """База ошибок подсистемы снимков."""


class CaptureSettingsError(SnapshotError, ValueError):
    """Настройки контекста захвата не по форме или меняется стартовая настройка."""


class CaptureContextDeadError(SnapshotError):
    """Контекст захвата освобождён: снимать им нельзя."""


class CaptureVetoedError(SnapshotError, PermissionError):
    """Создание контекста захвата отвергнуто вето подписчика события «создаётся контекст захвата»."""


class FrameSubstitutionError(SnapshotError, TypeError):
    """Подмена записей кадра обработчиком события «кадр снят» не по форме: кадр сорван, база контекста потеряна."""


class SnapshotLoadError(SnapshotError):
    """База ошибок загрузки (фазы 1 и 2): мир не тронут, если ошибка — фазы 1 или шага проверок фазы 2."""


class LoadParamsError(SnapshotLoadError, ValueError):
    """Параметры загрузки не по форме."""


class SnapshotVersionError(SnapshotLoadError):
    """Чужая версия формата кадра или раскладки записи."""


class SnapshotChainError(SnapshotLoadError):
    """Цепочка кадров порвана: первый не I, либо база P не равна номеру предыдущего кадра."""


class SnapshotReferenceError(SnapshotLoadError):
    """Внутренние ссылки снимка порваны (комната, эмиттер, корневая, адрес записи хвоста)."""


class SnapshotUnsupportedError(SnapshotLoadError):
    """Кадр несёт то, чего загрузка этого подэтапа не умеет (удалённые комнаты, вложенные кадры — 1.15д)."""


class SnapshotBodiesMissingError(SnapshotLoadError):
    """Тел нет ни в кадре, ни в коллекции (политика `refuse`): перечень знаков — в тексте."""


class SnapshotCollisionError(SnapshotLoadError):
    """Идентификатор снимка занят в мире, а в карте переименования его нет (коллизия между фазами)."""


class SnapshotMergeRulesError(SnapshotLoadError):
    """Добавление в непустой мир без правил слияния."""


class SnapshotRoomSelectionError(SnapshotLoadError):
    """Комната из снимка: в кадре не ровно одна корневая комната."""


class MaterializedConsumedError(SnapshotLoadError):
    """Материализованный мир уже влит: его живые объекты второй раз не уложить."""


class SnapshotApplyRefusedError(SnapshotLoadError):
    """Горячая загрузка: ребёнок ответил отказом (причина — его текст); его мир и зеркало у родителя не тронуты."""


class SnapshotApplyTimeoutError(SnapshotLoadError):
    """Горячая загрузка: ответа ребёнка нет к дедлайну (дедлайн вливания плюс `snapshot_apply_delivery_allowance`) —
    исход у ребёнка неизвестен, зеркало у родителя не тронуто."""


class ChunkNotFoundError(SnapshotError, LookupError):
    """Запрос окна тела (ТЗ 1.15е §2.8): чанка с таким идентификатором в этом мире нет — мир пожил, сообщение
    удалено; читатель делает своё тело ошибочным."""


class WindowTooLargeError(SnapshotError, ValueError):
    """Запрос окна тела больше настройки `request_body_window_bytes` отвечающего мира."""


class SnapshotContainerBodiesError(SnapshotLoadError):
    """Тела контейнерному ребёнку доставить нельзя по настройке `snapshot_container_bodies` (ТЗ §1 п.36): политика
    `refuse`, предел `inline` или чужой путь `mount` при подварианте «отказ», режим `mount` без каталога."""


__all__ = ['ACTION_CREATE', 'ACTION_CAPTURE', 'ACTION_UPDATE', 'ACTION_RELEASE', 'ACTIONS', 'REQUEST_ANY',
           'REQUEST_FULL', 'REQUESTS', 'COHERENCE_AFTER_TIMEOUT', 'COHERENCE_FROZEN', 'OPERATION_CAPTURE_I', 'FRAME_I', 'FRAME_P', 'FRAME_KINDS', 'BODIES_EMBED', 'BODIES_SKIP', 'BODIES_LIMIT', 'BODIES_HOT_ONLY',
           'BODIES_POLICIES', 'PROCESSES_NONE', 'PROCESSES_CHILD_WORLDS', 'PROCESSES_CHILD_PROCESSES', 'PROCESSES_ALL',
           'PROCESSES_MODES', 'FACT_MEMORY', 'FACT_CPU_COUNT', 'FACT_NAMES', 'DEFERRED_POLICY', 'DEFERRED_KNOWN',
           'DEFERRED_COLD', 'DEFERRED_REASONS', 'CaptureInfo', 'CAPTURE_CONTEXT_CREATING', 'FRAME_COLLECTED', 'FRAME_CAPTURED',
           'FRAME_RELEASED', 'CaptureContextPayload', 'FrameCollectedPayload', 'FramePayload', 'FrameReleasedPayload',
           'SnapshotError', 'CaptureSettingsError', 'CaptureContextDeadError', 'CaptureVetoedError',
           'FrameSubstitutionError',
           'LOAD_REPLACE', 'LOAD_ADD', 'LOAD_MODES', 'MERGE_ADDED', 'MERGE_REMOVED', 'MERGE_CHANGED',
           'MODULE_STATE_LOAD', 'MODULE_STATE_SKIP', 'MODULE_STATE_MODES', 'MISSING_BODY_REFUSE',
           'MISSING_BODY_CORRUPTED', 'MISSING_BODY_POLICIES', 'CONTAINER_BODIES_REFUSE', 'CONTAINER_BODIES_INLINE',
           'CONTAINER_BODIES_MOUNT', 'CONTAINER_BODIES_STUB', 'CONTAINER_BODIES_POLICIES', 'CONTAINER_OVERFLOW_REFUSE',
           'CONTAINER_OVERFLOW_CORRUPT', 'CONTAINER_OVERFLOW_POLICIES', 'SnapshotContainerBodiesError',
           'ChunkNotFoundError', 'WindowTooLargeError',
           'SNAPSHOT_LOADING', 'SNAPSHOT_LOADED',
           'TOOL_ACTIVITY_RESTORING', 'SnapshotLoadingPayload', 'SnapshotLoadedPayload', 'ToolRestoringPayload',
           'SnapshotLoadError', 'LoadParamsError', 'SnapshotVersionError', 'SnapshotChainError',
           'SnapshotReferenceError', 'SnapshotUnsupportedError', 'SnapshotBodiesMissingError',
           'SnapshotCollisionError', 'SnapshotMergeRulesError', 'SnapshotRoomSelectionError',
           'MaterializedConsumedError', 'SnapshotApplyRefusedError', 'SnapshotApplyTimeoutError']
