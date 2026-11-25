# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Политика выбирает реакцию по диагнозу и номеру ступени."""
import os
import re
import tomllib
from dataclasses import dataclass
from statistics import mean, median

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_ERROR
from kernel.render import VARIANTS_ONLY
from modules.idle_guard import state

DIAGNOSES = frozenset(('SILENT_FINISH', 'MALFORMED_CALL', 'INSTRUCTED_WAIT', 'WAITING', 'WAITING_LEGIT',
                      'ORPHAN_WAIT', 'DEADLOCK_CYCLE', 'HELD', 'PROVIDER_DOWN', 'GENERATION_FAILED',
                      'EMPTY_GENERATION', 'UNKNOWN_IDLE'))
ACTIONS = frozenset(('WAIT', 'LOG', 'PROBE', 'ANNOUNCE', 'ESCALATE', 'STOP', 'WOUND_WAIT_STOP'))
PROTOCOL_VARIANTS = frozenset(('probe_context', 'clarify_missing', 'orphan_known'))
WORD = re.compile(r'\w+')


@dataclass(frozen=True)
class Policy:
    rules: dict
    response_timeout_sec: int
    max_nudges: int
    allow_wait: bool
    allow_stop: bool
    floor_sec: int
    ceiling_sec: int
    stage_clamps: tuple

    def actions(self, diagnosis, step):
        ladder = self.rules[diagnosis]
        return ladder[step] if step < len(ladder) else ()


@dataclass(frozen=True)
class Banks:
    texts: dict
    triggers: dict
    whole_words: dict

    def matches(self, name, text):
        if any(tree.check(text) is True for tree in self.triggers[name]):
            return True
        words = self.whole_words.get(name)
        return bool(words) and any(match.group().casefold() in words for match in WORD.finditer(text))

    def render(self, ctx, name, **fields):
        found, language = ctx.kernel_global_try_get_atomic('kernel_language')
        translations = self.texts[name]
        source = translations.get(language if found else None, translations['en'])
        text = ctx.kernel_try_render_text_non_atomic(source, None, VARIANTS_ONLY) or source
        return text.format(**fields)


def _policy(data, texts, settings):
    if not isinstance(data, dict):
        raise ValueError('политика должна быть словарём')
    data = dict(data)
    rules = data.pop('rules')
    if not isinstance(rules, dict) or set(rules) != DIAGNOSES:
        raise ValueError('политика должна содержать лестницы всех известных диагнозов')
    nudge_texts = texts.keys() - PROTOCOL_VARIANTS
    for diagnosis, ladder in rules.items():
        if not isinstance(ladder, list) or any(not isinstance(step, list) for step in ladder):
            raise ValueError(f'{diagnosis}: лестница должна быть списком ступеней')
        for step in ladder:
            for action in step:
                if not isinstance(action, str) or not (action in ACTIONS or
                    action.startswith('NUDGE ') and action.removeprefix('NUDGE ') in nudge_texts
                ):
                    raise ValueError(f'{diagnosis}: неизвестная реакция {action!r}')
    stage_clamps = data.pop('stage_clamps', [])
    options = dict(response_timeout_sec=180, max_nudges=2, allow_wait=False, allow_stop=False,
                   floor_sec=settings.adaptive.floor_sec, ceiling_sec=settings.adaptive.ceiling_sec)
    if set(data) - set(options):
        raise ValueError(f'неизвестные параметры политики: {sorted(set(data) - set(options))}')
    options.update(data)
    for name, value in options.items():
        expected = bool if name in ('allow_wait', 'allow_stop') else int
        if type(value) is not expected or expected is int and value < 1:
            raise ValueError(f'неверное значение {name}')
    if not (settings.adaptive.floor_sec <= options['floor_sec'] <= options['ceiling_sec']
            <= settings.adaptive.ceiling_sec):
        raise ValueError('рамки порога политики должны лежать внутри рамок модуля')
    if not isinstance(stage_clamps, list):
        raise ValueError('stage_clamps должен быть списком рамок в порядке ступеней')
    bounds = []
    for clamp in stage_clamps:
        if not isinstance(clamp, dict) or clamp.keys() - {'floor_sec', 'ceiling_sec'}:
            raise ValueError('рамки ступени задаются полями floor_sec и ceiling_sec')
        floor = clamp.get('floor_sec', options['floor_sec'])
        ceiling = clamp.get('ceiling_sec', options['ceiling_sec'])
        if (type(floor) is not int or type(ceiling) is not int
                or not options['floor_sec'] <= floor <= ceiling <= options['ceiling_sec']):
            raise ValueError('рамки ступени должны лежать внутри рамок политики')
        bounds.append((floor, ceiling))
    return Policy(rules, stage_clamps=tuple(bounds), **options)


def load(ctx, folder, settings):
    reader = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME)

    def read(path):
        return reader.run(path).value.decode('utf-8')

    texts = tomllib.loads(read(os.path.join(folder, settings.banks.texts)))
    for name, translations in texts.items():
        if not all(isinstance(translations.get(lang), str) for lang in ('en', 'ru')):
            raise ValueError(f'idle_guard: для {name} нужны тексты en и ru')
    triggers = {}
    whole_words = {}
    for name, block in tomllib.loads(read(os.path.join(folder, settings.banks.triggers))).items():
        triggers[name] = tuple(ctx.kernel_parse_assertion_tree_non_atomic(node, format='structure', strict=True)
                               for node in block['any'])
        words = block.get('whole_words', [])
        if not isinstance(words, list) or any(not isinstance(word, str) or not WORD.fullmatch(word) for word in words):
            raise ValueError(f'idle_guard: {name}.whole_words должен быть списком отдельных слов')
        if words:
            whole_words[name] = frozenset(word.casefold() for word in words)
    path = os.path.join(folder, settings.policies.dir)
    policies = {}
    listing = ctx.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME).run(path).value
    raw = {}
    for entry in listing:
        if entry.name.endswith('.yaml'):
            name = entry.name.removesuffix('.yaml')
            try:
                raw[name] = ctx.kernel_load_yaml_non_atomic(read(os.path.join(path, entry.name)))
            except (ValueError, OSError) as error:
                ctx.kernel_notify_atomic(SEVERITY_ERROR, 'idle_guard.policy_invalid', f'{name}: {error}')
    for name, data in raw.items():
        try:
            if isinstance(data, dict) and 'extends' in data:
                parent = raw[data['extends']]
                if 'extends' in parent:
                    raise ValueError('наследуется только базовая политика')
                data = {**parent, **{key: value for key, value in data.items() if key != 'extends'},
                        'rules': {**parent['rules'], **data.get('rules', {})}}
            policies[name] = _policy(data, texts, settings)
        except (ValueError, KeyError, TypeError) as error:
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'idle_guard.policy_invalid', f'{name}: {error}')
    if settings.policies.default not in policies:
        raise ValueError(f'idle_guard: политика {settings.policies.default!r} недоступна')
    return Banks(texts, triggers, whole_words), policies


def for_activity(activity):
    name = activity.meta.find_visible(state.POLICY)[1]
    policies = state.POLICIES
    return policies.get(name, policies[state.SETTINGS.policies.default]) if isinstance(name, str) else (
        policies[state.SETTINGS.policies.default]
    )


def threshold(settings, chosen, samples, step=0):
    if settings.timeout.mode == 'fixed' or len(samples) < 4:
        return settings.timeout.fixed_first_sec
    center = median(samples) if settings.adaptive.aggregate == 'median' else mean(samples)
    floor, ceiling = (chosen.stage_clamps[step] if step < len(chosen.stage_clamps)
                      else (chosen.floor_sec, chosen.ceiling_sec))
    return max(floor, min(ceiling, center * settings.adaptive.coefficient))
