# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля инференса — только то, чего нет в сущностях ядра (арх §4: всё о беседе выводимо из лент):
контекст, настройки, провайдеры и таблица диалектов, замок генерации на активность и ручки идущих задач.

Замок — `ConcurrentDict` «активность → BUSY | RECHECK» (арх §6.1): одна генерация на ленту, пачка событий во время
генерации — одна догоняющая. Ручки задач — для отмены при удалении агента (ТЗ 2.2 И9). Открытые потоки (агент →
`StreamRecord`) — признак «генерация идёт» для прерывания снаружи и пища сторожа (§6.4). Эпоха — номер жизни мира в
глазах модуля: вливание снимка её сдвигает, и задача прошлой жизни в новую ленту не пишет (§8б). Банки метрик агентов
и счётчики провайдеров — оперативная память (арх §9: в снимок не входят); подписки публичных событий — `EVENTS`.
Политика конвертации (арх §7.3): правила оператора, разобранные в `init`; дополнения модулей по составу модулей;
подготовленные формы чанков — ограниченный кеш с очередью вытеснения (в снимок не входят)."""
import collections

from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue

BUSY = 'busy'
RECHECK = 'recheck'
#: Список моделей поставщика (`DISCOVERED`, вердикт 9 к отчёту 2.2): имена, момент опроса (монотонные секунды —
#: срок внешней среды), был ли опрос перезапросом по промаху селектора (такой — раз за срок), сведения о моделях —
#: имя → `ModelFacts` (живой слой карточки, ТЗ 2.2д §2).
ModelList = collections.namedtuple('ModelList', ('names', 'at', 'on_miss', 'facts'))


class StreamRecord:
    """Открытый поток агента: талон, секундомер молчания, пережил ли паузу мира, сообщение ответа. Пишет задача
    генерации (одна на агента), читает сторож — поля простые, замена значений атомарна по построению языка."""

    __slots__ = ('talon', 'stopwatch', 'saw_pause', 'message_id')

    def __init__(self, talon, stopwatch):
        self.talon = talon
        self.stopwatch = stopwatch
        self.saw_pause = False
        self.message_id = None


CTX = None
SETTINGS = None
PROVIDERS = None
DIALECTS = {}
LOCKS = ConcurrentDict('inference-generation-locks')
TASKS = ConcurrentDict('inference-generation-tasks')
SUBSCRIPTIONS = ()
ACTS = ()
TOOLS = ()
FUNCTIONS = ()
EVENTS = None
BANKS = ConcurrentDict('inference-metric-banks')
PROVIDER_STATS = ConcurrentDict('inference-provider-stats')
#: Уровень экономии для новорождённых по провайдеру (`inference_set_newborn_economy`; заявка бюджетов 02.11): читает
#: только рождение агента. Надстройка в памяти поверх настроек, в файл не пишется.
NEWBORN_ECONOMY = ConcurrentDict('inference-newborn-economy')
SAMPLING = ()
#: Карточки моделей (`providers/knowledge.py::Card`) по порядку сопоставления: пользовательские, затем встроенные.
CARDS = ()
DROPPED = ConcurrentDict('inference-sampling-dropped')
DISCOVERED = ConcurrentDict('inference-discovered-models')
DISCOVERY_FAILED = ConcurrentDict('inference-discovery-failed')
#: Идущие опросы списков: имя провайдера → событие «опрос кончился» (один опрос поставщика за раз; решение 03.11).
DISCOVERING = ConcurrentDict('inference-discovering')
#: Записи оператора `[models.<имя>]`, о промахе которых уже сказано (раз на запись за жизнь модуля).
OVERRIDES_WARNED = ConcurrentDict('inference-overrides-warned')
#: Пары «провайдер, модель», о молчании которых про входные токены уже сказано (раз за жизнь модуля).
USAGE_WARNED = ConcurrentDict('inference-usage-warned')
#: Пары «провайдер, модель», чей сервер поле `tools` отверг: тулы им — текстом до конца жизни модуля.
NATIVE_TOOLS_REFUSED = ConcurrentDict('inference-native-tools-refused')
STREAMS = ConcurrentDict('inference-open-streams')
#: Места у провайдеров: имя → `(предел, AsyncSemaphore)` (`pipeline/slots.py`).
SLOTS = ConcurrentDict('inference-provider-slots')
#: Открытие потока: агент → «открывается» / «остановить после открытия» (`pipeline/stop.py`).
CONNECTING = ConcurrentDict('inference-connecting')
#: Просьбы «доделай этот ответ» (`inference_continue_generation`): агент → id его полуответа; берёт следующая сборка.
CONTINUE = ConcurrentDict('inference-continue-requests')
GUI_TEMPLATE = {}
GUI_TEXTS = {}
EPOCH = Atomic(0)
WATCHDOG_HITS = ConcurrentDict('inference-watchdog-hits')
ORPHANS = ConcurrentDict('inference-orphan-streams')
PAUSED = ConcurrentDict('inference-paused-agents')
RESUME_WAITER = Atomic(0)
RESTORED = ConcurrentDict('inference-restored-agents')
WATCHDOG = None
#: Модуль выгружается (стадия подготовки, арх 060): новых генераций гейт не ставит.
CLOSING = Atomic(0)
#: Права не читаются (нет распознавателя или его разбора): предупреждено ли уже в этой жизни модуля.
RIGHTS_BLIND = Atomic(0)
POLICY_GLOBAL = ()
POLICY_PROVIDERS = {}
POLITICS_ADDITIONS = ConcurrentDict('inference-politics-additions')
POLITICS_WARNED = ConcurrentDict('inference-politics-warned')
POLITICS_FORMS = ConcurrentDict('inference-politics-forms')
POLITICS_ORDER = ConcurrentQueue('inference-politics-order')


def reset():
    global CTX, SETTINGS, PROVIDERS, DIALECTS, LOCKS, TASKS, SUBSCRIPTIONS, ACTS, TOOLS, FUNCTIONS, EVENTS, BANKS
    global PROVIDER_STATS, SAMPLING, CARDS, DROPPED, DISCOVERED, DISCOVERY_FAILED, DISCOVERING, OVERRIDES_WARNED, USAGE_WARNED, NATIVE_TOOLS_REFUSED, STREAMS, SLOTS, CONNECTING, CONTINUE, GUI_TEMPLATE, GUI_TEXTS, EPOCH, WATCHDOG_HITS
    global ORPHANS, PAUSED, RESUME_WAITER, RESTORED, WATCHDOG, CLOSING, RIGHTS_BLIND
    global POLICY_GLOBAL, POLICY_PROVIDERS, POLITICS_ADDITIONS, POLITICS_WARNED, POLITICS_FORMS, POLITICS_ORDER
    CTX = None
    SETTINGS = None
    PROVIDERS = None
    DIALECTS = {}
    LOCKS = ConcurrentDict('inference-generation-locks')
    TASKS = ConcurrentDict('inference-generation-tasks')
    SUBSCRIPTIONS = ()
    ACTS = ()
    TOOLS = ()
    FUNCTIONS = ()
    EVENTS = None
    BANKS = ConcurrentDict('inference-metric-banks')
    PROVIDER_STATS = ConcurrentDict('inference-provider-stats')
    SAMPLING = ()
    CARDS = ()
    DROPPED = ConcurrentDict('inference-sampling-dropped')
    DISCOVERED = ConcurrentDict('inference-discovered-models')
    DISCOVERY_FAILED = ConcurrentDict('inference-discovery-failed')
    DISCOVERING = ConcurrentDict('inference-discovering')
    OVERRIDES_WARNED = ConcurrentDict('inference-overrides-warned')
    USAGE_WARNED = ConcurrentDict('inference-usage-warned')
    NATIVE_TOOLS_REFUSED = ConcurrentDict('inference-native-tools-refused')
    STREAMS = ConcurrentDict('inference-open-streams')
    SLOTS = ConcurrentDict('inference-provider-slots')
    CONNECTING = ConcurrentDict('inference-connecting')
    CONTINUE = ConcurrentDict('inference-continue-requests')
    GUI_TEMPLATE = {}
    GUI_TEXTS = {}
    EPOCH = Atomic(EPOCH.get() + 1)              # новая жизнь модуля: задачи прежней ничего не пишут
    WATCHDOG_HITS = ConcurrentDict('inference-watchdog-hits')
    ORPHANS = ConcurrentDict('inference-orphan-streams')
    PAUSED = ConcurrentDict('inference-paused-agents')
    RESUME_WAITER = Atomic(0)
    RESTORED = ConcurrentDict('inference-restored-agents')
    WATCHDOG = None
    CLOSING = Atomic(0)
    RIGHTS_BLIND = Atomic(0)
    POLICY_GLOBAL = ()
    POLICY_PROVIDERS = {}
    POLITICS_ADDITIONS = ConcurrentDict('inference-politics-additions')
    POLITICS_WARNED = ConcurrentDict('inference-politics-warned')
    POLITICS_FORMS = ConcurrentDict('inference-politics-forms')
    POLITICS_ORDER = ConcurrentQueue('inference-politics-order')
