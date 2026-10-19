# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции инференса (арх инференса §8). Классы — самодекларация (060): метрики — атомарно-быстрые (чтение
снимка банка из словаря слоя, без актов и ожиданий)."""
from modules.inference import state


def inference_get_metrics(activity_id):
    """Снимок банка метрик агента: провайдеро-независимая секция и разрезы (провайдер, модель); банка нет — `{}`."""
    found, bank = state.BANKS.try_get(activity_id)
    return bank.summary() if found else {}


def inference_get_provider_metrics(provider):
    """Не-агентное провайдера: остывание после 429, остатки лимитов из заголовков, счёт обрывов."""
    known = state.PROVIDERS.get(provider)
    if known is None:
        raise ValueError(f'провайдера «{provider}» нет (известны: {", ".join(state.PROVIDERS.names()) or "—"})')
    found, stats = state.PROVIDER_STATS.try_get(known.name)
    stats = stats if found else {}
    return {'name': known.name, 'cooling': stats.get('cooling_until') is not None,
            'cooling_until': stats.get('cooling_until'), 'rate_limits': dict(stats.get('rate_limits') or {}),
            'failures': stats.get('failures', 0)}


#: (имя, делегат, описание, класс) — регистрирует `main.py`.
FUNCTIONS = (
    ('inference_get_metrics', inference_get_metrics,
     'снимок банка метрик агента по id активности: последняя отправка, счётчики сборки, паспорт последней генерации, '
     'разрезы по провайдеру и модели; агент ещё не генерировал — пустой словарь', 'atomic'),
    ('inference_get_provider_metrics', inference_get_provider_metrics,
     'не-агентные метрики провайдера по имени: остывание после 429, остатки лимитов, счёт обрывов', 'atomic'),
)
