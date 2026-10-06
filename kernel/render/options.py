# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опции рендера — неизменяемый класс и готовые константы вместо функций-обёрток (ТЗ 1.12 §1 п.4–5).

Поля канона (арх 040 §6.4) — флаги миров, `seed`, `lod`, политика отсутствующего ключа, `clear_space`, бюджет
серотонина; сверх них — затенение значений и вердиктов деревьев, решение об асинхронном утверждении,
преобразователи значений, оценщик токенов для `{{#lod}}`, язык умолчаний. Изменение одного поля —
`dataclasses.replace(константа, поле=…)`. Словари опций замораживаются копией: опции, отданные одному рендеру,
не меняются у него под ногами из другого потока.
"""
import dataclasses
import enum
import math
import types

from kernel.lib.tokens import TextTokenEstimator
from kernel.render.errors import RenderAsyncAssertionError

MISSING_POLICIES = ('keep', 'empty', 'error')
#: Бюджет серотонина по умолчанию — 10 000 000 единиц (концепт 040 «Защищённая функция генерации текста»).
DEFAULT_SEROTONIN = 10_000_000


class AsyncDecision(enum.Enum):
    """Ответ функции `on_async_assertion`: утверждение верно, неверно или попытка сдаётся («не получилось»)."""

    TRUE = 'true'
    FALSE = 'false'
    GIVE_UP = 'give_up'


def raise_on_async_assertion(tag, node):
    """Решение констант `STRICT`: асинхронное утверждение в попытке синхронного рендера — ошибка."""
    raise RenderAsyncAssertionError(f'асинхронное утверждение «{node.assertion.name}» в попытке синхронного рендера'
                                    + (f' (дерево с тегом «{tag}»)' if tag is not None else ''))


def _frozen(value, what):
    if value is None:
        return None
    if not isinstance(value, (dict, types.MappingProxyType)):
        raise TypeError(f'{what} — словарь или None, получено {type(value).__name__}')
    return types.MappingProxyType(dict(value))


@dataclasses.dataclass(frozen=True, slots=True)
class TextRenderOptions:
    substitute_jinja: bool = True
    substitute_variants: bool = True
    substitute_globals: bool = False
    substitute_now: bool = False
    seed: int | None = None
    lod: float = 1.0
    missing_policy: str = 'keep'
    clear_space: bool = False
    serotonin: int = DEFAULT_SEROTONIN
    known_values: object = None
    known_verdicts: object = None
    on_async_assertion: object = None
    converters: object = None
    fallback_converter: object = None
    token_estimator: TextTokenEstimator | None = None
    language: str | None = None

    def __post_init__(self):
        for name in ('substitute_jinja', 'substitute_variants', 'substitute_globals', 'substitute_now', 'clear_space'):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f'{name} — bool, получено {getattr(self, name)!r}')
        if self.seed is not None and (not isinstance(self.seed, int) or isinstance(self.seed, bool)):
            raise TypeError(f'seed — целое или None, получено {self.seed!r}')
        if isinstance(self.lod, bool) or not isinstance(self.lod, (int, float)) or math.isnan(self.lod) \
                or not 0.0 <= self.lod <= 1.0:
            raise ValueError(f'lod — число в [0, 1], получено {self.lod!r}')
        if self.missing_policy not in MISSING_POLICIES:
            raise ValueError(f'missing_policy — одно из {MISSING_POLICIES}, получено {self.missing_policy!r}')
        if isinstance(self.serotonin, bool) or not isinstance(self.serotonin, int) or self.serotonin <= 0:
            raise ValueError(f'serotonin — целое больше нуля, получено {self.serotonin!r}')
        for name in ('on_async_assertion', 'fallback_converter'):
            value = getattr(self, name)
            if value is not None and not callable(value):
                raise TypeError(f'{name} — функция или None, получено {type(value).__name__}')
        if self.token_estimator is not None and not isinstance(self.token_estimator, TextTokenEstimator):
            raise TypeError(f'token_estimator — TextTokenEstimator, получено {type(self.token_estimator).__name__}')
        if self.language is not None and not isinstance(self.language, str):
            raise TypeError(f'language — строка или None, получено {self.language!r}')
        setter = object.__setattr__
        setter(self, 'known_values', _frozen(self.known_values, 'known_values'))
        verdicts = _frozen(self.known_verdicts, 'known_verdicts')
        if verdicts is not None and any(not isinstance(value, bool) for value in verdicts.values()):
            raise TypeError('known_verdicts — словарь «тег → bool»')
        setter(self, 'known_verdicts', verdicts)
        converters = _frozen(self.converters, 'converters')
        if converters is not None and any(not isinstance(key, type) or not callable(value)
                                          for key, value in converters.items()):
            raise TypeError('converters — словарь «тип → функция значение → строка»')
        setter(self, 'converters', converters)


#: Данные и вариативность; глобальные и время — только явным флагом (не всякому рендеру положено их видеть).
DEFAULT = TextRenderOptions()
#: Только мир данных `{{…}}` (бывшая обёртка `kernel_render_template_non_atomic`).
TEMPLATE_ONLY = TextRenderOptions(substitute_variants=False)
#: Только вариативность `{a|b}` (бывшая обёртка `kernel_generate_variant_text_non_atomic`): всегда «получилось».
VARIANTS_ONLY = TextRenderOptions(substitute_jinja=False)
#: Строгий режим: неизвестный ключ — ошибка, асинхронное утверждение в попытке — ошибка.
STRICT = TextRenderOptions(missing_policy='error', on_async_assertion=raise_on_async_assertion)
#: Рендер параметров деревьев утверждений при `rules_full_render_parameters` — только глобальные (ТЗ 1.12 §2.5).
RULES_PARAMETERS = TextRenderOptions(substitute_variants=False, substitute_globals=True)
