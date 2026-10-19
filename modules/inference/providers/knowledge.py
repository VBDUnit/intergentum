# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Знание о моделях и диалектах (арх §4.1–§4.2; ТЗ 2.2 §2.6): таблица диалектов `data/dialects.toml` — данные, не код;
слитая карточка модели — слой (1) ручного оверрайда `[models.<имя>]` поверх слоя (4) консервативного умолчания
диалекта. Слои (2) живого опроса и (3) карточной базы — фаза 4."""
import dataclasses
import os
import tomllib

from kernel.acts import names as act_names

DIALECTS_FILE = os.path.join('data', 'dialects.toml')
#: Консервативное окно контекста, когда о модели не известно ничего (арх §4.1 слой 4).
DEFAULT_CONTEXT_WINDOW = 8192


@dataclasses.dataclass(frozen=True)
class DialectQuirks:
    name: str
    tools_placement: str = 'system_text'
    mid_system: str = 'to_user'
    merge_consecutive: bool = True
    requires_reasoning_echo: bool = False
    tool_result_error_flag: bool = False
    call_id_prefix: str = 'call_'
    call_id_length: int = 0
    max_tokens_field: str = 'max_tokens'
    reasoning_style: str = 'none'
    tool_choice_mode: str = ''
    template_error_is_client: bool = False
    stream_error_in_body: bool = False
    keep_special_tokens: bool = False
    stream_usage_optin: bool = False
    sse_comment_skip: bool = False
    field_whitelist: tuple = ()           # пусто — диалект берёт любые поля сэмплинга (Groq: неизвестное поле → 400)


@dataclasses.dataclass(frozen=True)
class ModelInfo:
    name: str
    context_window: int
    max_output: int
    tools_placement: str
    continuation_style: str


def load_dialects(ctx, folder):
    """Таблица диалектов из файла модуля синхронным актом (`init` — вне замка); неизвестное поле — ошибка загрузки."""
    path = os.path.join(folder, DIALECTS_FILE)
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
    table = tomllib.loads(raw.decode('utf-8'))
    known = {field.name for field in dataclasses.fields(DialectQuirks)} - {'name'}
    out = {}
    for name, values in table.items():
        unknown = set(values) - known
        if unknown:
            raise ValueError(f'{DIALECTS_FILE}: диалект «{name}» — неизвестные поля {sorted(unknown)}')
        out[name] = DialectQuirks(name=name, **{key: tuple(value) if isinstance(value, list) else value
                                                for key, value in values.items()})
    return out


SAMPLING_FILE = os.path.join('data', 'sampling.toml')


@dataclasses.dataclass(frozen=True)
class SamplingRange:
    name: str
    min: float
    max: float
    integer: bool = False


def load_sampling(ctx, folder):
    """Параметры сэмплинга и их диапазоны из файла модуля (порядок файла — порядок в запросе)."""
    path = os.path.join(folder, SAMPLING_FILE)
    raw = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME).run(path).value
    return tuple(SamplingRange(name=name, **values) for name, values in tomllib.loads(raw.decode('utf-8')).items())


def model_info(settings, quirks, model):
    """Слитая карточка: оверрайд оператора поверх умолчаний диалекта."""
    override = settings.models.get(model)
    window = override.context_window if override and override.context_window else DEFAULT_CONTEXT_WINDOW
    return ModelInfo(name=model, context_window=window,
                     max_output=override.max_output if override else 0,
                     tools_placement=(override.tools_placement if override and override.tools_placement
                                      else quirks.tools_placement),
                     continuation_style=(override.continuation_style if override and override.continuation_style
                                         else 'none'))
