# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Политики модуля (П5 канона; ТЗ §5): файлы `policies/*.yaml` (YAML ядра, обычный режим), формат — как у политик
сжатия. Загрузка — в `init`, синхронными актами; каждая проверяется целиком (`guardkit.Policy.from_dict`): негодная —
ERROR `loop_guard.policy_invalid`, модуль живёт без неё. Политика по умолчанию обязана загрузиться — без неё лечить
нечем, и `init` честно падает.

Агенту политику выбирает мета `loop_guard.policy` (Г, имя файла без расширения); нет или такой нет — по умолчанию.
Настройка `[mode].observe` переводит всех в «только смотреть» поверх выбранной политики."""
import os

from kernel.acts import names as act_names
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_ERROR
from modules.loop_guard import detectors, state, treatments
from modules.loop_guard.lib import guardkit
from modules.loop_guard.treatments.drill import DRILL_LEVELS

FOLDER = 'policies'
SUFFIX = '.yaml'
POLICY_KEY = 'loop_guard.policy'
#: Окна рецидива и их умолчания (П3 канона: поток ~500–1000 токенов, лента — 3 сообщения).
WINDOWS = {'stream_chars': 3000, 'feed_messages': 3}


class LoopGuardInitError(RuntimeError):
    """Модуль не может начать работу: политика по умолчанию не загрузилась."""


def load(ctx, folder, default):
    """Имя → `Policy`. Политики `default` нет или она негодна — `LoopGuardInitError`."""
    path = os.path.join(folder, FOLDER)
    raw = {}
    for entry in ctx.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME).run(path).value:
        if entry.name.endswith(SUFFIX):
            text = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(os.path.join(path, entry.name)).value
            raw[entry.name[:-len(SUFFIX)]] = ctx.kernel_load_yaml_non_atomic(text.decode('utf-8'))
    policies = {}
    for name in sorted(raw):
        try:
            policies[name] = _build(name, raw)
        except guardkit.PolicyError as error:
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'loop_guard.policy_invalid',
                                     f'политика «{name}» ({path}) не загружена: {error}')
    if default not in policies:
        raise LoopGuardInitError(f'политика по умолчанию «{default}» не загружена (есть: {", ".join(policies) or "—"})')
    return policies


def _build(name, raw, seen=()):
    if name in seen:
        raise guardkit.PolicyError(f'extends: круг наследования {" → ".join(seen + (name,))}')
    if name not in raw:
        raise guardkit.PolicyError(f'extends: политики «{name}» нет')
    data = raw[name]
    if not isinstance(data, dict):
        raise guardkit.PolicyError('верх файла — словарь')
    parent = data.get('extends')
    if parent is not None:
        if not isinstance(parent, str):
            raise guardkit.PolicyError('extends: имя политики-родителя')
        base = _flat(parent, raw, seen + (name,))
        data = guardkit.merge(base, {key: value for key, value in data.items() if key != 'extends'})
    return guardkit.Policy.from_dict(data, detectors=detectors.checks(), treatments=frozenset(treatments.REGISTRY),
                                     windows=WINDOWS, drill_levels=DRILL_LEVELS,
                                     branches=detectors.BRANCHES)


def _flat(name, raw, seen):
    """Сырые данные политики с её родителями, слитые (без проверки — проверяется наследник целиком)."""
    if name in seen:
        raise guardkit.PolicyError(f'extends: круг наследования {" → ".join(seen + (name,))}')
    if name not in raw or not isinstance(raw[name], dict):
        raise guardkit.PolicyError(f'extends: политики «{name}» нет')
    data = raw[name]
    parent = data.get('extends')
    if parent is None:
        return data
    return guardkit.merge(_flat(parent, raw, seen + (name,)), {key: value for key, value in data.items()
                                                                if key != 'extends'})


def of(activity):
    """Политика агента и «только смотреть» ли → `(Policy, observe)`."""
    found, name = activity.meta.find_visible(POLICY_KEY)
    policy = state.POLICIES.get(name) if found and isinstance(name, str) else None
    policy = policy or state.POLICIES[state.SETTINGS.policies.default]
    return policy, policy.observe or state.SETTINGS.mode.observe
