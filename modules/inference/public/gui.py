# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Договор инференса с GUI (арх GUI §8 «Договор с модулями»; письмо писателя GUI §2; ТЗ 2.2 §2.12): три функции
вкладки «Инференс» настроек агента — шаблон `.gui/activity_settings/inference.toml` (вид), значения и запись — здесь.

Пути вкладки ложатся на параметры регулировок агента (канон v26.57–v26.59; `agents/regulations.py`): правятся все,
кроме поправок стражей (надбавок); провайдер и модель — тоже, ценой сгоревшего кеша промпта (`note` её называет), при
идущей генерации — отказ `inference.provider_switch_refused`. `value` — регулировка агента, не эффективное с
надбавкой; `source` — `own` (своя регулировка) или `base` (предок или провайдер); значение через `{{global.*}}` —
после подстановки и только чтение. `set` — пачкой одной регулировкой, у каждого ключа свой ответ; `reset` — отмена
удалением (`inference_reset`). Меты агента GUI не пишет. Правка применяется со следующей генерации. Зону и рубильник оператора проверяет
модуль GUI до вызова; здесь — только семантика инференса. Тексты — `.gui/texts.toml` на языке окна."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.entities.activity import AgentActivity
from kernel.notifications import SEVERITY_INFO
from modules.inference import state
from modules.inference.agents import regulations
from modules.inference.build import sampling
from modules.inference.metrics import speed
from modules.inference.pipeline import stop
from modules.inference.public import adjust, api
from modules.inference.providers import selection

TAB = 'inference'
LANGUAGES = ('ru', 'en')
PROVIDER_PATH = 'model.provider'
TARGET_PATH = 'model.target_model'
ECONOMY_PATH = 'model.economy_level'
LIMIT_PATH = 'limits.max_tokens_per_answer'
DRIFT_PATH = 'sampling.drift'
SPEED_PATH = 'metrics.generation_speed'
MODE_PATH = 'bias.mode'
BIAS_PATH = 'bias.logit_bias'
SAMPLING_PREFIX = 'sampling.'
DRY_PREFIX = 'sampling.dry.'
MODES = (regulations.MODES[0], regulations.MODES[1])
READ_ONLY = (DRIFT_PATH, SPEED_PATH)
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


def _param(path):
    """Путь вкладки → параметр регулировки либо `None`."""
    parameter = _parameter(path)
    if parameter is not None:
        return regulations.SAMPLING_PREFIX + parameter
    return {LIMIT_PATH: regulations.MAX_TOKENS, MODE_PATH: regulations.LOGIT_BIAS_MODE, BIAS_PATH: regulations.LOGIT_BIAS,
            TARGET_PATH: regulations.TARGET_MODEL, PROVIDER_PATH: regulations.PROVIDER,
            ECONOMY_PATH: regulations.ECONOMY}.get(path)


def _typed(default, value):
    """Значение в тип шаблона: дробное — дробным (письмо §1.1), целое — целым."""
    if isinstance(default, float) and isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(default, int) and not isinstance(default, bool) and isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _setting(path, default, regs, messages, provider, quirks, info, context):
    param = _param(path)
    raw = regs.raw()
    found = param in raw and regs.source(param) == regulations.SOURCE_AGENT
    inherited, value = regs.try_get(param) if param else (False, None)
    if path == PROVIDER_PATH:
        shown = value if inherited and isinstance(value, str) else (provider.name if provider else '')
        options = [{'value': name, 'label': {language: name for language in LANGUAGES}}
                   for name in state.PROVIDERS.names() if state.PROVIDERS.get(name).advertise]
        return {'value': shown, 'note': _text('note.cache_cost', context), 'options': options,
                'source': 'own' if found else 'base'}
    if path == TARGET_PATH:
        chosen = (provider.default_model if provider else '') or ''
        return {'value': value if inherited and isinstance(value, str) else chosen,
                'note': _text('note.cache_cost', context), 'source': 'own' if found else 'base'}
    if path == ECONOMY_PATH:
        level = value if inherited and isinstance(value, int) else (regulations.provider_economy(provider)
                                                                    if provider else default)
        return {'value': _typed(default, level), 'note': _text('note.cache_cost', context),
                'source': 'own' if found else 'base'}
    if path == DRIFT_PATH:
        return {'value': _drift(regs, messages), 'readonly': True, 'note': _text('note.drift', context)}
    base = _base(path, provider, info)
    out = {'source': 'own' if found else 'base'}
    if base is not None:
        out['base'] = _typed(default, base)
    written = raw.get(param)
    if inherited and isinstance(written, str) and '{{' in written:
        out.update(value=_typed(default, _number_or_text(value)), readonly=True,
                   note=_text('note.global', context, source=written))
        return out
    value = value if inherited else base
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


def _base(path, provider, info):
    """База параметра: провайдер, затем рекомендованная выборка слитой карточки (запись оператора, карточка)."""
    if provider is None:
        return None
    parameter = _parameter(path)
    if parameter is not None:
        value = provider.sampling.get(parameter)
        return value if value is not None or info is None else info.sampling.get(parameter)
    if path == BIAS_PATH:
        return provider.sampling.get(sampling.LOGIT_BIAS)
    if path == MODE_PATH:
        return sampling.MODE_EXTEND
    return None


def _drift(regs, messages):
    parts = []
    for spec in state.SAMPLING:
        delta = regs.delta(regulations.SAMPLING_PREFIX + spec.name + regulations.DELTA_SUFFIX, messages)
        if delta is not None:
            parts.append(f'{spec.name} {delta:+g}')
    return ', '.join(parts)


def _context_of(activity_id):
    api.agent_activity(activity_id)
    ctx = state.CTX
    regs = regulations.of(ctx, activity_id)
    candidates, _reason = selection.chain(ctx, regs)
    provider, model = candidates[0] if candidates else (None, None)
    quirks = state.DIALECTS.get(provider.dialect) if provider is not None else None
    info = selection.info_of(provider, model) if quirks is not None else None
    return regs, ctx.kernel_get_feed_snapshot_non_atomic(activity_id).messages, provider, quirks, info


async def gui_activity_settings_get(activity_id, tab, context):
    _tab(tab)
    regs, messages, provider, quirks, info = _context_of(activity_id)
    return {path: _speed_setting(activity_id, context) if path == SPEED_PATH else
            _setting(path, default, regs, messages, provider, quirks, info, context)
            for path, default in state.GUI_TEMPLATE.items()}


async def gui_activity_setting_get(activity_id, tab, key, context):
    _tab(tab)
    if key not in state.GUI_TEMPLATE:
        raise ValueError(f'настройки «{key}» на вкладке «{TAB}» нет')
    if key == SPEED_PATH:
        return _speed_setting(activity_id, context)
    regs, messages, provider, quirks, info = _context_of(activity_id)
    return _setting(key, state.GUI_TEMPLATE[key], regs, messages, provider, quirks, info, context)


def _speed_setting(activity_id, context):
    settings = state.SETTINGS.metrics
    limit = settings.speed_window_samples
    snapshot = speed.snapshot(api.agent_activity(activity_id), limit=limit, capacity=settings.speed_samples)
    stats = snapshot['stats']
    if stats is None:
        text = _text('speed.' + snapshot['status'], context)
    else:
        numbers = {key: f'{value:.1f}' for key, value in stats.items()}
        if (context or {}).get('language') == 'ru':
            numbers = {key: value.replace('.', ',') for key, value in numbers.items()}
        text = _text('speed.summary', context, **numbers)
    return {'value': text, 'readonly': True, 'viewer_data': {**snapshot, 'limit': limit}}


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    _tab(tab)
    _regs, _messages, provider, quirks, _info = _context_of(activity_id)
    out = {}
    values = {}
    unlimited = []
    for path, value in dict(changes or {}).items():
        error, checked = _check(path, value, provider, quirks, activity_id, context)
        out[path] = error
        if error is None and path == LIMIT_PATH and checked == 0:
            unlimited.append(_param(path))               # предела нет (решение владельца 30.10) — снять своё значение
        elif error is None:
            values[_param(path)] = checked
    if values:
        adjust.inference_adjust(activity_id, values)
    if unlimited:
        adjust.inference_reset(activity_id, unlimited, adjust.MODE_DELETE)
    for path in reset or ():
        if path not in state.GUI_TEMPLATE or path in READ_ONLY:
            out[path] = _text('error.unknown_key' if path not in state.GUI_TEMPLATE else 'error.readonly', context,
                              key=path)
            continue
        adjust.inference_reset(activity_id, [_param(path)], adjust.MODE_DELETE)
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
        if path == PROVIDER_PATH and (not isinstance(value, str) or state.PROVIDERS.get(value) is None):
            return _text('error.values', context, key=path, values=', '.join(state.PROVIDERS.names())), None
        if not isinstance(value, str) or not value:
            return _text('error.type', context, key=path, kind=_text('kind.text', context)), None
        return None, value
    if path == ECONOMY_PATH:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return _text('error.type', context, key=path, kind=_text('kind.integer', context)), None
        return None, value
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
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return _text('error.type', context, key=path, kind=_text('kind.integer', context)), None
        return None, value                               # 0 — «без предела»: своё значение снимается (`set`)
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


# --- меню агента (решение владельца 02.11): «Остановить генерацию» — виден, только пока агент генерирует ---

MENU_STOP = 'stop'


async def gui_activity_menu_state(activity_id, items, context):
    """Быстро, без внешнего мира: пункт виден и доступен, пока у агента этого мира идёт генерация."""
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    running = isinstance(activity, AgentActivity) and stop.generating(activity.id)
    return {'items': {item: {'visible': running, 'enabled': running, 'note': None} for item in items
                      if item == MENU_STOP}}


async def gui_activity_menu_click(activity_id, item, context):
    """Нажатие — остановить генерацию агента; ответ — `None` или текст отказа на языке окна."""
    if item != MENU_STOP:
        return _text('menu.unknown', context, item=item)
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    if not isinstance(activity, AgentActivity) or not await stop.abort(activity.id):
        return _text('menu.not_generating', context)
    return None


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
    ('gui_activity_menu_state', gui_activity_menu_state,
     'договор с GUI: состояние пункта меню агента «Остановить генерацию» — виден, пока агент генерирует'),
    ('gui_activity_menu_click', gui_activity_menu_click,
     'договор с GUI: нажат пункт «Остановить генерацию» — генерация агента останавливается; ответ — None или текст '
     'отказа на языке окна'),
)
