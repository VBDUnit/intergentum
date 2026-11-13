# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""База детекторов (П1 канона; ТЗ §2). Детектор только смотрит и отдаёт вердикт (`guardkit.Verdict`) — что нашёл и где;
что с этим делать, решает политика. Два вида по входу:

- потоковый — порция генерации: текст поля ответа целиком (`text`) и откуда начинается новое (`start`); точный
  (повтор подряд — лечится) или неточный (статистика — только журнал, после порога анализа);
- ленточный — законченное сообщение или ответ тула: кольца памяти агента (`memory.Memory`).

Детекторы вызываются из синхронных обработчиков под замком ядра: только быстрые вычисления и атомарные двери ядра
(детектор повторений — `kernel_find_repetition_atomic`)."""
import dataclasses

STREAM = 'stream'
FEED = 'feed'
FIELD_CONTENT = 'content'
FIELD_THINKING = 'thinking'
#: Ветка лестницы для петель размышлений (политика может описать ей свою лестницу, П5).
BRANCH_THINK = 'think'
#: Символов на токен — перевод порога `[budget].analysis_after_tokens` в длину поля. Под замком ядра токенизатора
#: нет (подсчёт токенов ядра — неатомарный), а точность здесь не нужна: середина между латиницей (~4 символа на токен
#: у BPE-токенизаторов) и кириллицей (~2–2,5).
CHARS_PER_TOKEN = 3


@dataclasses.dataclass(frozen=True, slots=True)
class StreamTarget:
    """Прицел лечению в потоке: какой ответ, какое поле и длина повторённого блока (сверло найдёт повтор заново по
    окончательному тексту — поток за время обрыва успевает дописать ещё копий)."""
    message_id: object
    field: str
    period: int


@dataclasses.dataclass(frozen=True, slots=True)
class FeedTarget:
    """Прицел лечению в ленте: `message_ids` — свои сообщения-копии (первое вхождение не входит); `covered` — все свои
    сообщения повтора, первое вхождение тоже (сверлу посильнее: затравка — тоже зараза)."""
    message_ids: tuple = ()
    covered: tuple = ()


def positive(params, key, default):
    """Целое больше нуля из параметров политики (нет — умолчание)."""
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f'{key}: целое больше нуля, получено {value!r}')
    return value


def only(params, keys):
    extra = sorted(set(params) - set(keys))
    if extra:
        raise ValueError(f'неизвестные параметры {", ".join(extra)} (есть: {", ".join(keys)})')


class Detector:
    name = ''
    scope = STREAM
    #: Дорогой такт: зовётся по накоплению символов или по триггеру, не на каждой порции (П4).
    expensive = False
    #: Точный детектор (повтор подряд, решение владельца 12.11) работает с первого символа; неточный — только когда
    #: поле набрало `[budget].analysis_after_tokens`, и его вердикт — только журнал (`advisory`).
    exact = True
    #: Какие поля потока смотрит потоковый детектор.
    fields = (FIELD_CONTENT, FIELD_THINKING)

    def check(self, params):
        """Проверить и дополнить умолчаниями параметры политики → словарь; негодное — `ValueError`."""
        raise NotImplementedError


class StreamDetector(Detector):
    scope = STREAM

    def portion(self, ctx, text, start, params, message_id, field, window, notes):
        """Новая часть поля генерации → `Verdict` или `None`. `text` — поле целиком, `start` — начало нового, `window` —
        сколько последних символов смотреть (настройка модуля); `notes` — записная книжка детектора на это поле этого
        ответа (счётчики между порциями; новый ответ — новая)."""
        raise NotImplementedError

    def trigger(self, ctx, text, params):
        """Дешёвый признак «пора дорогому такту» (у дорогих детекторов)."""
        return False


#: Кольца памяти ленты, за которыми следят ленточные детекторы: сообщения (своё и чужое), тройки вызовов тулов, свои
#: законченные сообщения.
RING_FEED = 'feed'
RING_TOOLS = 'tools'
RING_OWN = 'own'


class FeedDetector(Detector):
    scope = FEED
    #: За каким кольцом следит детектор: зовётся, только когда в это кольцо легла новая запись. Иначе старая петля
    #: судилась бы заново на каждом следующем сообщении и считалась рецидивом (трасса sardine: тройка вызова тула
    #: в кольце, агент дальше пишет нормально — каждая его реплика поднимала лестницу).
    ring = RING_FEED

    def message(self, ctx, memory, params):
        """В кольцо памяти легла новая запись → `Verdict` или `None`."""
        raise NotImplementedError


def ratio(params, key, default):
    """Доля от нуля до единицы из параметров политики."""
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 1:
        raise ValueError(f'{key}: доля между 0 и 1, получено {value!r}')
    return float(value)


def flag(params, key, default):
    value = params.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f'{key}: да или нет, получено {value!r}')
    return value


def branch_of(field):
    """Ветка лестницы для петли в этом поле: размышление — своя (если политика её описала)."""
    return BRANCH_THINK if field == FIELD_THINKING else ''
