# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Банк метрик агента (арх инференса §9, этаж 1): провайдеро-независимая секция — ссылки на чанки последней отправки
(сырьё новизны), счётчики последней сборки по происхождению, паспорт последней генерации; разрезы по (провайдер,
модель) — кольца TTFT и скоростей в корзинах длины контекста, счётчики генераций и обрывов.

Всё — оперативная память: в снимок не входит, чистится по удалению агента. Банк неизменяем и меняется заменой целиком
под замком словаря банков (`state.BANKS.update_or_remove`): читатель снимка (публичная функция, GUI) не видит банк
посреди записи. Ряд скорости текущей попытки (`SpeedSeries`) защищает свою запись и снятие копии собственным замком.
Замер одной генерации (`Meter`) живёт в её задаче — обрыв не теряет порционный счёт.

Каждая позиция паспорта — `{'value', 'accuracy'}`, точность `exact` / `derived` / `estimated` / `absent`
(absent ≠ 0: «провайдер не сказал» — не ноль). Время — монотонные часы актом: TTFT и скорость меряют провайдера, а он
нашей паузе мира не подчинён (срок внешней среды, не мира)."""
import dataclasses
import hashlib

from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from modules.inference import state
from modules.inference.build import view
from modules.inference.metrics.averager import Averager
from modules.inference.metrics.speed import SpeedSeries

EXACT = 'exact'
DERIVED = 'derived'
ESTIMATED = 'estimated'
ABSENT = 'absent'
#: Строки паспорта, которые сообщает провайдер (нейтральные имена; семейство приводит к ним свои поля).
USAGE_ROWS = ('input', 'cached_read', 'cache_write_5m', 'cache_write_1h', 'output', 'reasoning')
ENGINE_TIMINGS = ('prompt_eval_ms', 'eval_ms', 'load_ms')
#: Корзины длины контекста (арх §9.1: скорость деградирует с ростом контекста, одна цифра врёт): верхняя граница → имя.
BUCKETS = ((8 * 1024, '0-8k'), (32 * 1024, '8-32k'), (None, '32k+'))


def now(ctx):
    """Монотонные секунды актом времени (атомарный акт — можно из любого места)."""
    return ctx.kernel_get_act_atomic(act_names.CLOCK_ACT_NAME).run().value


def text_tokens(ctx, text):
    if not text:
        return 0
    return max(ctx.kernel_get_chunk_tokens_non_atomic(TextChunk(text)), 0)


def _synthetic(kind, text):
    """Служебная вставка сборки — не чанк: ей синтетический id по содержимому (арх §9.3)."""
    return f'{kind}:{hashlib.sha1(text.encode("utf-8")).hexdigest()[:19]}'


def sent_refs(ctx, request, messages, anchor):
    """Ссылки последней отправки в порядке запроса (`tools → system → messages`): `(id, токены)`; и счётчики сборки
    по происхождению. Сообщения — диапазон до якоря, без скрытых."""
    refs = []
    tools_text = '\n'.join(f'{item["name"]}: {item.get("description", "")}' for item in request.get('tools') or ())
    tools_tokens = text_tokens(ctx, tools_text)
    if tools_text:
        refs.append((_synthetic('tools', tools_text), tools_tokens))
    system = request.get('system') or ''
    system_tokens = text_tokens(ctx, system)
    if system:
        refs.append((_synthetic('system', system), system_tokens))
    messages_tokens = 0
    results_tokens = 0
    for message in messages:
        values = view.meta(message)
        if view.is_slot(message, values):
            break
        if values.get(view.HIDDEN_KEY) is not True:
            for chunk in message.chunks:
                tokens = max(ctx.kernel_get_chunk_tokens_non_atomic(chunk), 0)
                refs.append((chunk.id.value, tokens))
                messages_tokens += tokens
                if values.get(view.ANSWER_KEY) is True:
                    results_tokens += tokens
        if message.id == anchor:
            break
    counts = {'tools': tools_tokens, 'system': system_tokens, 'messages': messages_tokens,
              'tool_results_share': results_tokens / messages_tokens if messages_tokens else 0.0,
              'accuracy': ESTIMATED}
    return tuple(refs), counts


def novelty(previous, refs, at):
    """Новизна отправки против прошлой (префиксная семантика кешей): общий префикс по id — «старое», первый другой —
    префикс сломан на этой позиции, весь хвост — «новое»; потерянные кешированные токены — прошлые ссылки после слома."""
    if previous is None:
        return {'old': 0, 'new': len(refs), 'age_sec': None, 'prefix_broken': False, 'broken_at': None,
                'lost_tokens': 0}
    before = previous['refs']
    common = 0
    while common < len(before) and common < len(refs) and before[common][0] == refs[common][0]:
        common += 1
    broken = common < len(before)
    return {'old': common, 'new': len(refs) - common, 'age_sec': max(at - previous['at'], 0.0),
            'prefix_broken': broken, 'broken_at': common if broken else None,
            'lost_tokens': sum(tokens for _, tokens in before[common:]) if broken else 0}


def bucket(context_tokens):
    for limit, name in BUCKETS:
        if limit is None or context_tokens < limit:
            return name
    return BUCKETS[-1][1]


@dataclasses.dataclass(frozen=True)
class SliceStats:
    """Разрез по (провайдер, модель): не сравнимое между провайдерами."""
    ttft: Averager
    speed: tuple                    # пары (корзина, Averager)
    generations: int = 0
    interrupted: int = 0
    length_hits: int = 0

    def summary(self):
        return {'generations': self.generations, 'interrupted': self.interrupted, 'length_hits': self.length_hits,
                'ttft_ms': self.ttft.summary(), 'speed_tps': {name: ring.summary() for name, ring in self.speed}}


@dataclasses.dataclass(frozen=True)
class Bank:
    last_send: dict | None = None
    last_build: dict | None = None
    passport: dict | None = None
    slices: tuple = ()              # пары (штамп, SliceStats)
    active: str | None = None
    speed_series: SpeedSeries | None = None

    def summary(self):
        last = None
        if self.last_send is not None:
            last = {'stamp': self.last_send['stamp'], 'at': self.last_send['at'],
                    'chunks': [ref for ref, _ in self.last_send['refs']]}
        return {'active': self.active, 'last_send': last, 'last_build': dict(self.last_build or {}),
                'passport': self.passport, 'slices': {stamp: stats.summary() for stamp, stats in self.slices}}


def with_send(bank, stamp, refs, counts, series):
    base = bank or Bank()
    return dataclasses.replace(base, last_send={'stamp': stamp, 'at': series.started, 'refs': refs}, last_build=counts,
                               active=stamp, speed_series=series)


def speed_of(activity_id, *, limit=None):
    found, entry = state.BANKS.try_get(activity_id)
    series = entry.speed_series if found else None
    if series is None or series.epoch != state.EPOCH.get():
        return {'status': 'idle', 'points': [], 'stats': None, 'accuracy': ABSENT}
    snapshot = series.snapshot(limit=limit)
    return {**snapshot, 'accuracy': ESTIMATED if snapshot['points'] else ABSENT}


def with_generation(bank, stamp, passport, context_tokens, *, interrupted, length_hit, ring_size):
    """Закрыть генерацию в банке: паспорт, кольца разреза, счётчики."""
    base = bank or Bank()
    slices = dict(base.slices)
    stats = slices.get(stamp) or SliceStats(Averager(ring_size), tuple((name, Averager(ring_size))
                                                                       for _, name in BUCKETS))
    ttft = stats.ttft.copy()
    if passport['ttft_ms']['value'] is not None:
        ttft.put_value(passport['ttft_ms']['value'])
    speed = []
    for name, ring in stats.speed:
        ring = ring.copy()
        if name == bucket(context_tokens) and passport['speed_tps']['value'] is not None:
            ring.put_value(passport['speed_tps']['value'])
        speed.append((name, ring))
    slices[stamp] = dataclasses.replace(stats, ttft=ttft, speed=tuple(speed), generations=stats.generations + 1,
                                        interrupted=stats.interrupted + (1 if interrupted else 0),
                                        length_hits=stats.length_hits + (1 if length_hit else 0))
    return dataclasses.replace(base, passport=passport, slices=tuple(slices.items()), active=stamp)


class Meter:
    """Замер одной генерации — принадлежит её задаче (один писатель, без замков)."""

    def __init__(self, ctx, provider, model, started, series):
        self._ctx = ctx
        self.provider = provider
        self.model = model
        self.started = started
        self.series = series
        self.first = None
        self.last = None
        self.output = 0                 # порционные инкременты: обрыв не теряет счёт
        self.reported = {}              # что сказал провайдер в финале
        self.finish = None
        self.sent_input = None          # вход по сборке при отправке (токены ядра) — оценка, если провайдер промолчит

    def portion(self, events, at):
        if self.first is None:
            self.first = at
        self.last = at
        previous_output = self.output
        for event in events:
            if event.get('kind') == 'text':
                self.output += text_tokens(self._ctx, event.get('text', ''))
            elif event.get('kind') == 'finish':
                self.finish = event.get('reason')
                self.reported = dict(event.get('usage') or {})
        self.series.portion(self.output - previous_output, at)

    @property
    def ttft_ms(self):
        return None if self.first is None else (self.first - self.started) * 1000.0

    def passport(self, ended):
        rows = {}
        for row in USAGE_ROWS:
            value = self.reported.get(row)
            rows[row] = {'value': value, 'accuracy': EXACT} if isinstance(value, (int, float)) \
                else {'value': None, 'accuracy': ABSENT}
        if rows['output']['accuracy'] == ABSENT and (self.output or self.first is not None):
            rows['output'] = {'value': self.output, 'accuracy': ESTIMATED}
        if rows['input']['accuracy'] == ABSENT and self.sent_input is not None:
            rows['input'] = {'value': self.sent_input, 'accuracy': ESTIMATED}    # ТЗ «Порядок 04.11» §4
        for row in ENGINE_TIMINGS:
            value = self.reported.get(row)
            rows[row] = {'value': value, 'accuracy': EXACT} if isinstance(value, (int, float)) \
                else {'value': None, 'accuracy': ABSENT}
        ttft = self.ttft_ms
        wall = (ended - self.started) * 1000.0
        rows['ttft_ms'] = {'value': ttft, 'accuracy': EXACT if ttft is not None else ABSENT}
        rows['wall_ms'] = {'value': wall, 'accuracy': EXACT}
        generating = (ended - self.first) if self.first is not None else 0.0
        output = rows['output']['value']
        if output and generating > 0:
            rows['speed_tps'] = {'value': output / generating, 'accuracy': DERIVED}
        else:
            rows['speed_tps'] = {'value': None, 'accuracy': ABSENT}
        rows['reconcile'] = {'output_increments': self.output, 'output_exact': self.reported.get('output')}
        return {'provider': self.provider, 'model': self.model, 'finish': self.finish, **rows}


def is_cooling(ctx, provider):
    """Провайдер остывает после устойчивых 429 (арх §3.5): срок остывания ещё не вышел."""
    found, stats = state.PROVIDER_STATS.try_get(provider)
    until = stats.get('cooling_until') if found else None
    return until is not None and now(ctx) < until


def cool(ctx, provider, seconds):
    """Пометить провайдера «остывает» на `seconds` (срок внешней среды — настоящие часы)."""
    cooling_until = now(ctx) + seconds
    state.PROVIDER_STATS.update_or_remove(provider, lambda found, old: (
        True, {**(old if found else {}), 'cooling_until': cooling_until}))


def count_failure(provider):
    state.PROVIDER_STATS.update_or_remove(provider, lambda found, old: (
        True, {**(old if found else {}), 'failures': (old.get('failures', 0) if found else 0) + 1}))
