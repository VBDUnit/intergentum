# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Договор инференса с GUI (арх GUI §8 «Договор с модулями»; письмо писателя GUI §2; ТЗ 2.2 §2.12): три функции
вкладки «Инференс» настроек агента — шаблон `.gui/activity_settings/inference.toml` (вид), значения и запись — здесь.

Пути вкладки ложатся на мету агента по таблице письма §2.2. Провайдер, модель и уровень экономии — только чтение
(смена провайдера живого агента — смена модели, модель живого агента неизменна: физика кешей). `value` сэмплинга —
база агента (мета), не эффективное с дельтой; `source` — `own` (своё в мете) или `base` (база провайдера); значение
через `{{global.*}}` — после подстановки и только чтение. `set` — пачкой, у каждого ключа свой ответ; `reset` — удалить
ключ меты. Правка применяется со следующей генерации: идущий поток не трогается. Зону и рубильник оператора проверяет
модуль GUI до вызова; здесь — только семантика инференса. Тексты — `.gui/texts.toml` на языке окна."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_INFO
from modules.inference import state
from modules.inference.build import sampling
from modules.inference.public import api
from modules.inference.providers import selection

TAB = 'inference'
LANGUAGES = ('ru', 'en')
PROVIDER_PATH = 'model.provider'
TARGET_PATH = 'model.target_model'
ECONOMY_PATH = 'model.economy_level'
LIMIT_PATH = 'limits.max_tokens_per_answer'
DRIFT_PATH = 'sampling.drift'
MODE_PATH = 'bias.mode'
BIAS_PATH = 'bias.logit_bias'
SAMPLING_PREFIX = 'sampling.'
DRY_PREFIX = 'sampling.dry.'
MODES = (sampling.MODE_EXTEND, sampling.MODE_REPLACE)
READ_ONLY = (PROVIDER_PATH, TARGET_PATH, ECONOMY_PATH, DRIFT_PATH)
TEMPLATE_FILE = os.path.join('.gui', 'activity_settings', 'inference.toml')
TEXTS_FILE = os.path.join('.gui', 'texts.toml')
#: Таблица шаблона, которая — значение одного поля (`type = "raw"`), а не свиток.
RAW_FIELDS = ('logit_bias',)


def load(ctx, folder):
    """Шаблон вкладки (путь → умолчание шаблона, по порядку файла) и тексты договора — синхронным актом в `init`."""
    read = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME)
    template = tomllib.loads(read.run(os.path.join(folder, TEMPLATE_FILE)).value.decode('utf-8'))
    texts = tomllib.loads(read.run(os.path.join(folder, TEXTS_FILE)).value.decode('utf-8'))
    return _flat(template), texts


def _flat(table, prefix=''):
    out = {}
    for key, value in table.items():
        if isinstance(value, dict) and key not in RAW_FIELDS:
            out.update(_flat(value, f'{prefix}{key}.'))
        else:
            out[f'{prefix}{key}'] = value
    return out


def _text(name, context, **values):
    language = (context or {}).get('language')
    texts = state.GUI_TEXTS.get(f'inference.{name}', {})
    return texts.get(language if language in LANGUAGES else 'en', texts.get('en', name)).format(**values)


def _tab(tab):
    if tab != TAB:
        raise ValueError(f'вкладки «{tab}» у инференса нет (есть «{TAB}»)')


def _parameter(path):
    """Путь вкладки → имя параметра сэмплинга (`sampling.dry.base` → `dry_base`) либо `None`."""
    if path.startswith(DRY_PREFIX):
        return 'dry_' + path[len(DRY_PREFIX):]
    if path.startswith(SAMPLING_PREFIX) and path != DRIFT_PATH:
        return path[len(SAMPLING_PREFIX):]
    return None


def _meta_key(path):
    parameter = _parameter(path)
    if parameter is not None:
        return sampling.BASE_PREFIX + parameter
    return {LIMIT_PATH: sampling.MAX_TOKENS_KEY, MODE_PATH: sampling.LOGIT_BIAS_MODE_KEY,
            BIAS_PATH: sampling.LOGIT_BIAS_KEY, TARGET_PATH: selection.TARGET_MODEL_KEY,
            PROVIDER_PATH: selection.PROVIDER_KEY, ECONOMY_PATH: 'inference.economy_level'}.get(path)


def _typed(default, value):
    """Значение в тип шаблона: дробное — дробным (письмо §1.1), целое — целым."""
    if isinstance(default, float) and isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(default, int) and not isinstance(default, bool) and isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _setting(path, default, activity, provider, quirks, context):
    key = _meta_key(path)
    found, raw = activity.meta.try_get(AREA_GLOBAL, key) if key else (False, None)
    if path == PROVIDER_PATH:
        chosen = api.inference_get_provider_for(activity.id)['provider'] or ''
        shown = raw if found and isinstance(raw, str) else chosen
        options = [{'value': name, 'label': {language: name for language in LANGUAGES}}
                   for name in state.PROVIDERS.names() if state.PROVIDERS.get(name).advertise]
        return {'value': shown, 'readonly': True, 'note': _text('note.model_fixed', context), 'options': options,
                'source': 'own' if found else 'base'}
    if path == TARGET_PATH:
        chosen = api.inference_get_provider_for(activity.id)['model'] or ''
        return {'value': raw if found and isinstance(raw, str) else chosen, 'readonly': True,
                'note': _text('note.model_fixed', context), 'source': 'own' if found else 'base'}
    if path == ECONOMY_PATH:
        level = raw if found and isinstance(raw, int) else (provider.economy if provider and provider.economy
                                                              is not None else default)
        return {'value': _typed(default, level), 'readonly': True, 'note': _text('note.economy_fixed', context)}
    if path == DRIFT_PATH:
        return {'value': _drift(activity), 'readonly': True, 'note': _text('note.drift', context)}
    base = _base(path, provider)
    out = {'source': 'own' if found else 'base'}
    if base is not None:
        out['base'] = _typed(default, base)
    if found and isinstance(raw, str) and '{{' in raw:
        resolved = state.CTX.kernel_try_render_text_non_atomic(raw, None, selection.GLOBALS_ONLY)
        out.update(value=_typed(default, _number_or_text(resolved)), readonly=True,
                   note=_text('note.global', context, source=raw))
        return out
    value = raw if found else base
    out['value'] = _typed(default, value if value is not None else default)
    name = _parameter(path) or (sampling.LOGIT_BIAS if path == BIAS_PATH else None)
    if name and quirks is not None and quirks.field_whitelist and name not in quirks.field_whitelist:
        out.update(readonly=True, note=_text('note.unsupported', context, provider=provider.name, key=name))
    return out


def _number_or_text(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return text


def _base(path, provider):
    if provider is None:
        return None
    parameter = _parameter(path)
    if parameter is not None:
        return provider.sampling.get(parameter)
    if path == BIAS_PATH:
        return provider.sampling.get(sampling.LOGIT_BIAS)
    if path == MODE_PATH:
        return sampling.MODE_EXTEND
    return None


def _drift(activity):
    parts = []
    for spec in state.SAMPLING:
        found, delta = activity.meta.try_get(AREA_GLOBAL, sampling.BASE_PREFIX + spec.name + sampling.DELTA_SUFFIX)
        if found and isinstance(delta, (int, float)) and not isinstance(delta, bool):
            parts.append(f'{spec.name} {delta:+g}')
    return ', '.join(parts)


def _context_of(activity_id):
    activity = api.agent_activity(activity_id)
    candidates, _reason = selection.chain(state.CTX, activity)
    provider = candidates[0][0] if candidates else None
    quirks = state.DIALECTS.get(provider.dialect) if provider is not None else None
    return activity, provider, quirks


async def gui_activity_settings_get(activity_id, tab, context):
    _tab(tab)
    activity, provider, quirks = _context_of(activity_id)
    return {path: _setting(path, default, activity, provider, quirks, context)
            for path, default in state.GUI_TEMPLATE.items()}


async def gui_activity_setting_get(activity_id, tab, key, context):
    _tab(tab)
    if key not in state.GUI_TEMPLATE:
        raise ValueError(f'настройки «{key}» на вкладке «{TAB}» нет')
    activity, provider, quirks = _context_of(activity_id)
    return _setting(key, state.GUI_TEMPLATE[key], activity, provider, quirks, context)


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    _tab(tab)
    activity, provider, quirks = _context_of(activity_id)
    out = {}
    pairs = []
    for path, value in dict(changes or {}).items():
        error, checked = _check(path, value, provider, quirks, activity_id, context)
        out[path] = error
        if error is None:
            pairs.append((_meta_key(path), checked))
    if pairs:
        activity.meta.set_many(AREA_GLOBAL, pairs)
    for path in reset or ():
        if path not in state.GUI_TEMPLATE or path in READ_ONLY:
            out[path] = _text('error.unknown_key' if path not in state.GUI_TEMPLATE else 'error.readonly', context,
                              key=path)
            continue
        activity.meta.try_delete(AREA_GLOBAL, _meta_key(path))
        out[path] = None
    return out


def _check(path, value, provider, quirks, activity_id, context):
    """`(текст ошибки | None, значение для меты)`."""
    if path not in state.GUI_TEMPLATE:
        return _text('error.unknown_key', context, key=path), None
    if path in (PROVIDER_PATH, TARGET_PATH):
        if state.LOCKS.contains(activity_id):
            state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'inference.provider_switch_refused',
                                           f'правка «{path}» агента {activity_id.value} отклонена: идёт генерация')
            return _text('error.busy', context), None
        return _text('error.readonly', context), None
    if path in READ_ONLY:
        return _text('error.readonly', context), None
    parameter = _parameter(path)
    if parameter is not None:
        spec = next((item for item in state.SAMPLING if item.name == parameter), None)
        if spec is None:
            return _text('error.unknown_key', context, key=path), None
        if quirks is not None and quirks.field_whitelist and parameter not in quirks.field_whitelist:
            return _text('error.unsupported', context, provider=provider.name, key=parameter), None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (spec.integer and isinstance(value, float)
                                                                              and not value.is_integer()):
            kind = _text('kind.integer' if spec.integer else 'kind.number', context)
            return _text('error.type', context, key=parameter, kind=kind), None
        if not spec.min <= value <= spec.max:
            return _text('error.range', context, key=parameter, min=spec.min, max=spec.max), None
        return None, int(value) if spec.integer else float(value)
    if path == LIMIT_PATH:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return _text('error.type', context, key=path, kind=_text('kind.integer', context)), None
        return None, value
    if path == MODE_PATH:
        if value not in MODES:
            return _text('error.values', context, key=path, values=', '.join(MODES)), None
        return None, value
    if path == BIAS_PATH:
        if not isinstance(value, dict) or not all(isinstance(bias, (int, float)) and not isinstance(bias, bool)
                                                  for bias in value.values()):
            return _text('error.type', context, key=path, kind=_text('kind.table', context)), None
        if quirks is not None and quirks.field_whitelist and sampling.LOGIT_BIAS not in quirks.field_whitelist:
            return _text('error.unsupported', context, provider=provider.name, key=sampling.LOGIT_BIAS), None
        return None, {str(token): float(bias) for token, bias in value.items()}
    return _text('error.unknown_key', context, key=path), None


#: (имя, делегат, описание) — регистрирует `main.py` классом «асинхронная».
FUNCTIONS = (
    ('gui_activity_settings_get', gui_activity_settings_get,
     'договор с GUI: все значения вкладки «Инференс» настроек агента — путь → Setting (value, readonly, note, '
     'options, source, base)'),
    ('gui_activity_setting_get', gui_activity_setting_get,
     'договор с GUI: одно значение вкладки «Инференс» по пути'),
    ('gui_activity_settings_set', gui_activity_settings_set,
     'договор с GUI: записать пачку правок вкладки «Инференс» в мету агента и сбросить ключи; ответ — путь → None '
     '(принято) или текст ошибки на языке окна'),
)
