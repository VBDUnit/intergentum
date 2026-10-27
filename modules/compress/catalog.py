# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы политик и дополнений (арх справки §3а «Сборка-на-применение»).

Истина — файлы: каждый прогон читает диск заново, без кеша и слежения. Политика — `<папка политик>/<имя>.yaml`
(`.yml`, `.toml`); дополнения — все `.yaml` / `.yml` / `.toml` из `.compress` в папке каждого загруженного модуля.
Модуль-владелец папки и модуль сжатия друг о друге не знают (файловая конвенция, как `.roles`).

Битое дополнение пропускается с WARNING `compress.addition_invalid`, прогон продолжается; дополнение, чей `on_missing`
отклоняется от тройки устойчивости, — WARNING `compress.addition_not_resilient` (автор вправе, но удаление чужого модуля
уронит такое сжатие). Оба — один раз на пару «путь, время изменения». Отсутствие утверждений, анализаторов и
эффекторов здесь не проверяется: только в точке применения.

Обход написан один раз — генератором запросов к файловой системе; синхронный и асинхронный исполнители гоняют его
актами `fs.*` и их асинхронными двойниками."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_WARNING
from modules.compress import policy as policy_model
from modules.compress import state

FOLDER = '.compress'
POLICIES = 'policies'
YAML = ('.yaml', '.yml')
TOML = '.toml'
SUFFIXES = YAML + (TOML,)
INVALID = 'compress.addition_invalid'
NOT_RESILIENT = 'compress.addition_not_resilient'

_LIST, _READ, _INFO = act_names.FS_DIR_LIST_ACT_NAME, act_names.FS_FILE_READ_ACT_NAME, act_names.FS_FILE_INFO_ACT_NAME


class PolicyNotFoundError(LookupError):
    """Политики с таким именем в папке политик нет."""


def policies_dir():
    configured = state.SETTINGS.policies.dir
    if not configured:
        return os.path.join(state.FOLDER, POLICIES)
    return configured if os.path.isabs(configured) else os.path.join(state.FOLDER, configured)


def decode(ctx, name, data):
    """Байты файла → словарь по расширению `name`: YAML — дверью ядра, TOML — разбором stdlib. Битый текст —
    `ValueError` (у YAML и TOML ошибки разбора — его наследники)."""
    text = data.decode('utf-8')
    if name.endswith(YAML):
        return ctx.kernel_load_yaml_non_atomic(text)
    if name.endswith(TOML):
        return tomllib.loads(text)
    raise ValueError(f'{name}: формат по расширению — {SUFFIXES}')


def _warn_once(ctx, key, code, text):
    if state.WARNED.try_add(key, True):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, code, text)


def _policy_walk(ctx, name):
    if not isinstance(name, str) or not name or os.sep in name or (os.altsep and os.altsep in name):
        raise PolicyNotFoundError(f'имя политики — имя файла без расширения и без папок, получено {name!r}')
    folder = policies_dir()
    for suffix in SUFFIXES:
        path = os.path.join(folder, name + suffix)
        try:
            data = yield _READ, path
        except (FileNotFoundError, NotADirectoryError):
            continue
        try:
            return policy_model.parse_policy(decode(ctx, path, data))
        except ValueError as error:
            raise policy_model.PolicyError('', f'политика {path}: {error}') from error
    raise PolicyNotFoundError(f'политики «{name}» нет в {folder} ({", ".join(SUFFIXES)})')


def _additions_walk(ctx):
    found = []
    for module in ctx.kernel_get_module_names_atomic():
        folder = os.path.join(ctx.kernel_get_module_info_atomic(module).path, FOLDER)
        try:
            entries = yield _LIST, folder
        except (FileNotFoundError, NotADirectoryError):
            continue
        for entry in sorted(entries, key=lambda item: item.name):
            if not entry.is_file or not entry.name.endswith(SUFFIXES):
                continue
            path = os.path.join(folder, entry.name)
            try:
                stamp = (yield _INFO, path).modified
                data = yield _READ, path
            except FileNotFoundError:
                continue                                 # файл исчез между перечнем и чтением: его нет
            try:
                addition = policy_model.parse_addition(decode(ctx, path, data))
            except ValueError as error:                  # UnicodeDecodeError, разбор YAML/TOML, PolicyError
                _warn_once(ctx, (path, stamp), INVALID, {
                    'text': f'дополнение к политике сжатия {path} пропущено: {error}', 'module': module, 'path': path})
                continue
            fragile = policy_model.fragile_actions(addition)
            if fragile:
                listed = ', '.join(f'вклад {index}: {field} = {value}' for index, field, value in fragile)
                _warn_once(ctx, (path, stamp, NOT_RESILIENT), NOT_RESILIENT, {
                    'text': f'дополнение {path}: {listed} — при удалении чужого модуля сжатие с этим дополнением будет '
                            f'падать; устойчиво — assertion = assume_false, analyzer = assume_zero, processor = '
                            f'replace_with_stub', 'module': module, 'path': path})
            found.append((module, entry.name, addition))
    return found


def _run(ctx, walk):
    reply = None
    error = None
    while True:
        try:
            act, path = walk.throw(error) if error is not None else walk.send(reply)
        except StopIteration as stop:
            return stop.value
        reply = error = None
        try:
            reply = ctx.kernel_get_act_atomic(act).run(path).value
        except (FileNotFoundError, NotADirectoryError) as missing:
            error = missing


async def _run_async(ctx, walk):
    reply = None
    error = None
    while True:
        try:
            act, path = walk.throw(error) if error is not None else walk.send(reply)
        except StopIteration as stop:
            return stop.value
        reply = error = None
        try:
            reply = (await ctx.kernel_get_act_atomic(act_names.async_twin(act)).run_async(path)).value
        except (FileNotFoundError, NotADirectoryError) as missing:
            error = missing


def resolve(ctx, source):
    """Политика по имени файла (синхронными актами) или из готовой структуры; `None` — политика по умолчанию."""
    if isinstance(source, dict):
        return policy_model.parse_policy(source)
    return _run(ctx, _policy_walk(ctx, state.SETTINGS.policies.default if source is None else source))


async def resolve_async(ctx, source):
    if isinstance(source, dict):
        return policy_model.parse_policy(source)
    return await _run_async(ctx, _policy_walk(ctx, state.SETTINGS.policies.default if source is None else source))


def additions(ctx):
    """Дополнения `.compress` всех загруженных модулей: `(модуль, файл, CompressionAddition)` по порядку загрузки."""
    return _run(ctx, _additions_walk(ctx))


async def additions_async(ctx):
    return await _run_async(ctx, _additions_walk(ctx))


async def build_effective_policy_async(ctx, policy):
    """Эффективная политика одного прогона (арх справки §3а): обогащаемая — с дополнениями, прочитанными сейчас;
    необогащаемая — как написана. Не публичная функция: сборку зовёт сам модуль в начале каждого прогона."""
    if not policy.extensible:
        return policy
    return policy_model.merge(policy, await additions_async(ctx))
