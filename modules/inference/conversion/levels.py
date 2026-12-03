# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка политики конвертации из уровней (арх §7.3 «Уровни и дополнения»; ТЗ 2.2г §1 п.1). Порядок строг:
(1) пер-провайдерная политика оператора → (2) глобальная → (3) дополнения модулей → (4) стоковый финал; первое
сработавшее правило применяется — оператор всегда перебивает модуль, модуль — только стоковый финал.

Правила оператора разбираются в `init` (битое — ошибка загрузки, как битая карточка модели). Дополнения — все `.toml`
из `.inference_politics` в папке каждого загруженного модуля (модули — в порядке загрузки, файлы — по алфавиту),
только при `[multimodal.policy].extensible`; собираются на первом прогоне асинхронными актами `fs.*` и кешируются по
составу загруженных модулей (горячей загрузки нет — состав меняет только перезапуск; слежения за файлами нет). Битый
файл, неизвестная секция, битое правило — WARNING `inference.politics_addition_invalid` один раз на пару «путь, время
изменения», файл пропускается целиком, сборка продолжается."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_WARNING
from modules.inference import state
from modules.inference.conversion import rules

FOLDER = '.inference_politics'
SUFFIX = '.toml'
INVALID = 'inference.politics_addition_invalid'
GLOBAL_SOURCE = '[multimodal.policy]'
_LIST = act_names.async_twin(act_names.FS_DIR_LIST_ACT_NAME)
_READ = act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)
_INFO = act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME)


def load_operator(ctx, settings):
    """Правила оператора (`init`): глобальные и пер-провайдерные → `(глобальные, {провайдер: правила})`."""
    policy = settings.multimodal.policy
    if not 1 <= policy.max_passes <= 64:
        raise rules.RuleError(f'{GLOBAL_SOURCE}.max_passes = {policy.max_passes}: нужно от 1 до 64')
    if policy.cache_entries < 0:
        raise rules.RuleError(f'{GLOBAL_SOURCE}.cache_entries = {policy.cache_entries}: нужно ≥ 0')
    own = rules.parse_rules(ctx, policy.conversion, GLOBAL_SOURCE, operator=True)
    return own, {name.casefold(): provider_rules(ctx, name, provider) for name, provider in settings.providers.items()}


def provider_rules(ctx, name, provider):
    source = f'[providers.{name}].multimodal'
    unknown = set(provider.multimodal) - {rules.CONVERSION}
    if unknown:
        raise rules.RuleError(f'{source}: неизвестные секции {sorted(unknown)} (есть: {rules.CONVERSION})')
    return rules.parse_rules(ctx, provider.multimodal.get(rules.CONVERSION, ()), source, operator=True)


def composition(ctx):
    """Состав загруженных модулей — ключ кеша дополнений и подготовленных форм."""
    return tuple(ctx.kernel_get_module_names_atomic())


async def _read_async(ctx, act, path):
    return (await ctx.kernel_get_act_atomic(act).run_async(path)).value


async def additions_async(ctx, modules):
    """Правила дополнений по составу `modules` (из кеша либо обходом диска)."""
    found, cached = state.POLITICS_ADDITIONS.try_get(modules)
    if found:
        return cached
    collected = []
    for module in modules:
        folder = os.path.join(ctx.kernel_get_module_info_atomic(module).path, FOLDER)
        try:
            entries = await _read_async(ctx, _LIST, folder)
        except (FileNotFoundError, NotADirectoryError):
            continue
        for entry in sorted(entries, key=lambda item: item.name):
            if not entry.is_file or not entry.name.endswith(SUFFIX):
                continue
            path = os.path.join(folder, entry.name)
            try:
                stamp = (await _read_async(ctx, _INFO, path)).modified
                data = await _read_async(ctx, _READ, path)
            except FileNotFoundError:
                continue                                 # файл исчез между перечнем и чтением: его нет
            try:
                collected.extend(rules.parse_addition(ctx, tomllib.loads(data.decode('utf-8')), f'{module}:{entry.name}'))
            except ValueError as error:                  # UnicodeDecodeError, TOMLDecodeError, RuleError
                if state.POLITICS_WARNED.try_add((path, stamp), True):
                    ctx.kernel_notify_atomic(SEVERITY_WARNING, INVALID, {
                        'text': f'дополнение к политике инференса {path} пропущено: {error}', 'module': module,
                        'path': path})
    out = tuple(collected)
    state.POLITICS_ADDITIONS.set(modules, out)
    return out


async def effective_async(ctx, provider_name, modules):
    """Эффективная политика для провайдера: уровни по порядку."""
    policy = state.SETTINGS.multimodal.policy
    added = await additions_async(ctx, modules) if policy.extensible else ()
    return state.POLICY_PROVIDERS.get(provider_name, ()) + state.POLICY_GLOBAL + added + rules.STOCK
