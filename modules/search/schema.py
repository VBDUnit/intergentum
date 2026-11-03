# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля поиска (арх search §13; ТЗ `TZ_modules_web_access` §1.6) — валидирует ядро
(`kernel_get_module_settings_atomic(schema)`). `#@ default` в `settings.toml` обязан совпадать с умолчаниями ниже.

Секции `[providers.<имя>]` — провайдер-специфика произвольной формы: модуль её не разбирает, отдаёт провайдеру
словарём (арх §13: «читает сам провайдер из ctx»)."""
import dataclasses
import typing


@dataclasses.dataclass
class SearchSection:
    default_provider: str = 'duckduckgo'
    # Срок одного вызова провайдера, рабочие секунды (секундомер ядра): сеть плюс разбор — десятки секунд с запасом.
    provider_timeout_s: int = 30
    # Жёсткий потолок пунктов поверх запроса (арх §13): страница выдачи поисковика — десятки пунктов.
    max_results_cap: int = 50


@dataclasses.dataclass
class LimitsSection:
    # Потолок одной миниатюры (арх §13): 1 МиБ — картинка-превью, а не полноразмерное изображение.
    preview_max_bytes: int = 1048576
    # Потолок текстовой части запроса (арх §13): поисковики сами режут запросы длиной в единицы килобайт.
    query_max_chars: int = 4096


@dataclasses.dataclass
class HttpSection:
    user_agent: str = 'Mozilla/5.0 (compatible; Intergentum-search/1.0)'
    # Переадресаций за запрос (ТЗ §1.6): цепочка длиннее пяти — признак петли, а не настоящей переадресации.
    max_redirects: int = 5


@dataclasses.dataclass
class SearchSettings:
    search: SearchSection = dataclasses.field(default_factory=SearchSection)
    limits: LimitsSection = dataclasses.field(default_factory=LimitsSection)
    http: HttpSection = dataclasses.field(default_factory=HttpSection)
    providers: dict[str, dict[str, typing.Any]] = dataclasses.field(default_factory=dict)


def check(settings):
    """Границы арх §13 — ошибка загрузки модуля с путём до поля, а не тихая подмена."""
    problems = []
    if not settings.search.default_provider.strip():
        problems.append('[search].default_provider: empty provider name')
    if settings.search.provider_timeout_s < 1:
        problems.append(f'[search].provider_timeout_s = {settings.search.provider_timeout_s}: must be >= 1')
    if settings.search.max_results_cap < 1:
        problems.append(f'[search].max_results_cap = {settings.search.max_results_cap}: must be >= 1')
    if settings.limits.preview_max_bytes < 1024:
        problems.append(f'[limits].preview_max_bytes = {settings.limits.preview_max_bytes}: must be >= 1024')
    if settings.limits.query_max_chars < 16:
        problems.append(f'[limits].query_max_chars = {settings.limits.query_max_chars}: must be >= 16')
    if settings.http.max_redirects < 0:
        problems.append(f'[http].max_redirects = {settings.http.max_redirects}: must be >= 0')
    if problems:
        raise ValueError('search settings: ' + '; '.join(problems))
    return settings
