# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля защиты от зацикливаний — оперативная память надзора (арх §4: в снимок не едет ничего).

Память детекторов агента (`MEMORY`) меняют только синхронные обработчики событий лент — они идут под замком ядра,
поэтому друг на друга не накладываются; задачи лечения её не читают (всё нужное им — в вердикте). Инцидент
(`INCIDENTS`) неизменяемый и меняется целиком «сравнить и заменить» словаря: его меняют и обработчики, и задачи."""
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: Имя → `guardkit.Policy` (загружены и проверены в `init`).
POLICIES = {}
#: Банк текстов: раздел → язык → кортеж строк (`banks/texts.toml`).
TEXTS = {}
#: Маркеры размышлений (`banks/markers.toml`, `markers.Markers`).
MARKERS = None
#: Банк котиков для пломбы-картинки: пары (путь, тип) из `banks/cats/`.
CATS = ()
#: Тот же банк с дополнением из `.workspace_seed/cats/`. Оба списка собраны при загрузке.
CATS_WITH_WORKSPACE_SEED = ()
#: Политика сжатия «против петель» (`rebuild/anti_loop.yaml`, структура).
ANTI_LOOP = None
SUBSCRIPTIONS = ()
#: Агент → `memory.Memory` (окна и кольца детекторов).
MEMORY = ConcurrentDict('loop-guard-memory')
#: Агент → `guardkit.Incident`.
INCIDENTS = ConcurrentDict('loop-guard-incidents')
#: Жизнь мира для модуля: сдвигается загрузкой снимка — задачи прошлой жизни в новые ленты не пишут.
EPOCH = Atomic(0)
#: Сквозной номер инцидента (номера с пропусками — не беда: номер выдаётся до решения лестницы).
SEQUENCE = Atomic(0)
#: Сколько задач лечения идёт сейчас (выгрузка их не рвёт: дорабатывают, канон §4; стенд ждёт их конца).
CURING = Atomic(0)
#: Агент → сколько раз подряд дорогой такт вышел за бюджет (предупреждение — раз на серию).
OVERBUDGET = ConcurrentDict('loop-guard-overbudget')


def reset():
    global CTX, SETTINGS, POLICIES, TEXTS, MARKERS, CATS, ANTI_LOOP, SUBSCRIPTIONS, MEMORY, INCIDENTS, EPOCH, OVERBUDGET, SEQUENCE, CURING
    global CATS_WITH_WORKSPACE_SEED
    CTX = None
    SETTINGS = None
    POLICIES = {}
    TEXTS = {}
    MARKERS = None
    CATS = ()
    CATS_WITH_WORKSPACE_SEED = ()
    ANTI_LOOP = None
    SUBSCRIPTIONS = ()
    MEMORY = ConcurrentDict('loop-guard-memory')
    INCIDENTS = ConcurrentDict('loop-guard-incidents')
    EPOCH = Atomic(EPOCH.get() + 1)
    OVERBUDGET = ConcurrentDict('loop-guard-overbudget')
    SEQUENCE = Atomic(0)
    CURING = Atomic(0)
