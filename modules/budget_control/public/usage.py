# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее представление накопленных счётчиков для двух вкладок GUI."""
from modules.budget_control import state
from modules.budget_control.public import api

LABELS = {
    'tokens_full': ('Новые входные токены', 'New input tokens'),
    'tokens_hidden': ('Кешированные входные токены', 'Cached input tokens'),
    'tokens_out': ('Выходные токены', 'Output tokens'),
    'tokens_reasoning': ('Токены рассуждений', 'Reasoning tokens'),
    'tokens': ('Токены без кешированного входа', 'Tokens excluding cached input'),
    'time_wall': ('Суммарное время инференса', 'Total inference time'),
    'generations': ('Генерации', 'Generations'),
    'interruptions': ('Прерывания', 'Interruptions'),
    'cpu_integral': ('Интеграл CPU', 'CPU integral'),
    'gpu_integral': ('Интеграл GPU', 'GPU integral'),
    'ssd_read_integral': ('Интеграл чтения SSD', 'SSD read integral'),
    'ssd_write_integral': ('Интеграл записи SSD', 'SSD write integral'),
    'usd': ('Стоимость по настроенному прайсу (оценка)', 'Estimated cost at configured rates'),
}


def summary(target_id, language):
    spent = api.budget_get_spent(target_id)
    language_index = 0 if language == 'ru' else 1
    seconds = ('с', 's')[language_index]
    groups = [(None, spent['total']), *sorted(spent['providers'].items())]
    rows = []
    for provider, counters in groups:
        metrics = (*LABELS, *sorted(counters.keys() - LABELS.keys()))
        for metric in metrics:
            if metric not in counters:
                continue
            article = f'{provider}.{metric}' if provider is not None else metric
            reset = spent['reset_at'].get(article)
            derived = state.SETTINGS.derived.get(metric)
            unit = derived.unit if derived is not None else ''
            value = counters[metric]
            if metric == 'time_wall':
                unit, value = seconds, value / 1000
            label = LABELS.get(metric, (metric, metric))[language_index]
            shown = str(value) if isinstance(value, int) else format(value, '.16g')
            rows.append({'provider': provider, 'metric': metric, 'label': label, 'value': value,
                         'display': f'{shown} {unit}' if unit else shown,
                         'reset_at': reset.isoformat() if hasattr(reset, 'isoformat') else ''})
    return {'enabled': state.SETTINGS.metrics.enabled, 'rows': rows}
