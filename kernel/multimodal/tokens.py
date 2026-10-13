# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функции токенов менеджера (концепт 043 «Функции расчёта мультимодальных токенов», арх 043 §7; ТЗ 1.11г §2.7).

Чанк: текстовый — оценщиком токенов текста (метод отделён от считающего: `kernel.lib.tokens`); бинарный — анализатором
`get_<нормализованная подсказка>_tokens` (нормализация одна на систему), нет подсказки или анализатора — маркер
«не посчитано» (по умолчанию −1). Наборы, сообщение и набор сообщений — кортеж `(сумма посчитанного, кортеж
непосчитанных)`: судьба непосчитанных у вызывающего; улучшенные формы добирают их лямбдой (кортеж непосчитанных пуст).

Посчитанное кладётся в кеш чанка (`caches`): ключ различает текст (оценщик и режим) и бинарный (подсказка — кеш блока
общий для чанков с разными подсказками). Из кеша берут готовый ответ токен-утверждения движка правил (синхронно).
"""
import itertools

from kernel.entities.chunks import TextChunk
from kernel.lib.tokens import CharClassTokenEstimator, TextTokenEstimator
from kernel.lib.type_hints import normalize_type_hint
from kernel.multimodal.errors import EffectorExecutionError

#: Маркер «не посчитано» по умолчанию.
UNCOUNTED = -1
CACHE_PREFIX = 'multimodal.tokens'


def _estimator_name(estimator):
    profile = getattr(estimator, 'profile', None)
    return f'{type(estimator).__qualname__}:{profile.name}' if profile is not None else type(estimator).__qualname__


class TokenCounter:
    """Подсчёт токенов менеджера; оценщик по умолчанию — классы символов с эталонным профилем."""

    def __init__(self, manager):
        self._manager = manager
        self._estimator = CharClassTokenEstimator()

    @property
    def estimator(self):
        return self._estimator

    def _resolve(self, estimator):
        if estimator is None:
            return self._estimator
        if not isinstance(estimator, TextTokenEstimator):
            raise TypeError(f'оценщик токенов — TextTokenEstimator, получено {type(estimator).__name__}')
        return estimator

    def estimate_text(self, text, *, estimator=None, upper_bound=False):
        estimator = self._resolve(estimator)
        return estimator.upper_bound(text) if upper_bound else estimator.estimate(text)

    def _key(self, chunk, estimator, upper_bound):
        if isinstance(chunk, TextChunk):
            return (CACHE_PREFIX, 'text', _estimator_name(estimator), bool(upper_bound))
        try:
            # Поколение реестра в ключе (вердикт 4.4, MM-09б): снятый или заменённый анализатор делает число чужим.
            return (CACHE_PREFIX, 'binary', normalize_type_hint(chunk.type_hint), self._manager.generation.get())
        except (TypeError, ValueError):
            return None                          # без годной подсказки анализатора не найти — и кешировать нечего

    def cached(self, chunk, *, estimator=None, upper_bound=False):
        """Готовое число из кеша чанка или `None` (ничего не считает)."""
        key = self._key(chunk, self._resolve(estimator), upper_bound)
        if key is None:
            return None
        found, value = chunk.caches.try_get(key)
        return value if found else None

    def chunk(self, chunk, unknown=UNCOUNTED, *, estimator=None, upper_bound=False):
        estimator = self._resolve(estimator)
        key = self._key(chunk, estimator, upper_bound)
        if key is None:
            return unknown
        found, value = chunk.caches.try_get(key)
        if found:
            return value
        if isinstance(chunk, TextChunk):
            value = self.estimate_text(chunk.text, estimator=estimator, upper_bound=upper_bound)
        else:
            analyzer = self._manager._registry.get(f'get_{key[2]}_tokens')
            if analyzer is None:
                return unknown
            ok, structure = analyzer.try_invoke(chunk)   # функции токенов синхронны: отказ попытки — «не посчитано»
            if not ok:
                return unknown
            value = structure.get('value')
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise EffectorExecutionError(f'анализатор токенов «{analyzer.name}» вернул {value!r}: ожидается целое '
                                             f'≥ 0 под ключом value')
        chunk.caches.set(key, value)
        return value

    def chunks(self, chunks, fallback=None, *, estimator=None, upper_bound=False):
        total = 0
        uncounted = []
        for chunk in chunks:
            value = self.chunk(chunk, estimator=estimator, upper_bound=upper_bound)
            if value == UNCOUNTED:
                uncounted.append(chunk)
            else:
                total += value
        if fallback is not None:
            total += sum(fallback(chunk) for chunk in uncounted)
            uncounted = []
        return total, tuple(uncounted)

    def message(self, message, fallback=None, **options):
        return self.chunks(message.chunks_non_atomic(), fallback, **options)

    def messages(self, messages, fallback=None, **options):
        return self.chunks(itertools.chain.from_iterable(m.chunks_non_atomic() for m in messages), fallback, **options)
