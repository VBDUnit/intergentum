# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдеры (арх §3; ТЗ 2.2 §1.1 п.5): `Provider` — композиция осей «семейство × диалект» и «размещение» (движок —
фаза 4), без наследования; `ProviderManager` — имена без учёта регистра, умолчание, выбор провайдера агенту.

Пригоден включённый провайдер, у облачного — с токеном. Выбор агенту — цепочка селекторов (`selection.py`).

Токен провайдера — секретное поле `settings.toml` (`#@ type = "secret"`): ядро держит его в защищённых настройках модуля
(ТЗ ядра `TZ_kernel_protected_settings` §2.8), в копии настроек — `""`. Задан ли он — узнаётся при сборке провайдеров
и обновляется при изменении настроек. При открытии запроса ядро сверяет версию привязки и адрес подключения."""
import dataclasses

from kernel.modules import ProtectedSettingsUnavailableError, Settings
from sync.collections_concurrent import ConcurrentDict

PLACEMENT_CLOUD = 'cloud'


@dataclasses.dataclass(frozen=True)
class Provider:
    name: str
    family: str
    dialect: str
    placement: str
    base_url: str
    #: Имя секции `[providers.<имя>]` как в файле — путь секрета токена.
    section: str
    #: Токен — значение неразмеченного поля; размеченное — `""` (берётся `token_async`).
    plain_token: str
    token_set: bool
    binding: str | None
    binding_valid: bool
    enabled: bool
    advertise: bool
    models: tuple
    default_model: str
    streaming: bool
    economy: int | None             # не задан — умолчание по размещению (`[metrics].economy_default_*`)
    #: Сколько генераций разом к провайдеру; `0` — без предела (`pipeline/slots.py`).
    max_parallel: int
    sampling: dict
    extra: dict

    @property
    def usable(self):
        return self.enabled and self.binding_valid and (self.placement != PLACEMENT_CLOUD or self.token_set)

    def stamp(self, model):
        """Штамп провайдера и модели для меты чанков (`inference.provider_stamp`)."""
        return f'{self.name}/{model}'


def token_path(section):
    return ('providers', section, 'token')


def token_status(ctx, section):
    try:
        return ctx.kernel_get_settings_secret_non_atomic(token_path(section), describe=True)
    except ProtectedSettingsUnavailableError:
        # Статус у родителя. Получаем его асинхронно до выбора подключения.
        return False, None


async def token_async(ctx, provider):
    """Значение и версия привязки читаются из одной версии защищённого хранилища."""
    if provider.plain_token:
        return provider.plain_token
    if not provider.binding_valid or provider.binding is None:
        raise OSError(f'провайдер «{provider.name}»: привязка подключения недоступна')
    try:
        found, value = await ctx.kernel_get_settings_secret_async(token_path(provider.section),
            expected=provider.binding, destination=provider.base_url)
    except ProtectedSettingsUnavailableError as error:
        raise OSError(str(error)) from error
    if not found and provider.placement == PLACEMENT_CLOUD:
        raise OSError(f'провайдер «{provider.name}»: ключ подключения очищен')
    return value if found and isinstance(value, str) else ''


#: Предел одновременных генераций, когда оператор его не задал (решение владельца 10.11, трасса `stable`): локальный
#: движок считает на железе этой машины, и разом пущенные генерации делят его память — четыре запроса к модели 27B
#: уронили LM Studio; облачному провайдеру железо не наше — без предела (`0`).
PARALLEL_BY_PLACEMENT = {'local': 1, PLACEMENT_CLOUD: 0}


def _max_parallel(name, section):
    value = section.max_parallel
    if value is None:
        return PARALLEL_BY_PLACEMENT.get(section.placement, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f'провайдер «{name}»: max_parallel — целое ≥ 0 (0 — без предела), получено {value!r}')
    return value


class ProviderManager:
    def __init__(self, settings, ctx):
        self._providers = ConcurrentDict('inference.providers')
        remote = []
        for name, section in settings.providers.items():
            key = name.casefold()
            if self._providers.contains(key):
                raise ValueError(f'провайдер «{name}» описан дважды (имена — без учёта регистра)')
            present, version = token_status(ctx, name)
            if version is None:
                remote.append(key)
            self._providers.set(key, Provider(
                name=key, family=section.family, dialect=section.dialect, placement=section.placement,
                base_url=section.base_url, section=name, plain_token=section.token,
                token_set=bool(section.token) or present, binding=version, binding_valid=version is not None, enabled=section.enabled, advertise=section.advertise,
                models=tuple(section.models), default_model=section.default_model, streaming=section.streaming,
                economy=section.economy, max_parallel=_max_parallel(name, section),
                sampling=dict(section.sampling), extra=dict(section.extra)))
        self._remote = tuple(remote)
        self.default = settings.default_provider.casefold() if settings.default_provider else ''

    def get(self, name):
        return self._providers.try_get(name.casefold())[1] if isinstance(name, str) else None

    def names(self):
        return self._providers.keys_snapshot()

    def update_status(self, changes):
        for key, provider in self._providers.snapshot():
            status = changes.get(Settings.format_path(token_path(provider.section)))
            if status is not None and key not in self._remote:
                present, version = status
                self._providers.try_update(key, dataclasses.replace(provider, token_set=present,
                    binding_valid=provider.binding == version), provider)

    async def refresh_remote(self, ctx):
        for key in self._remote:
            provider = self.get(key)
            try:
                present, version = await ctx.kernel_get_settings_secret_async(token_path(provider.section),
                    describe=True, destination=provider.base_url)
            except ProtectedSettingsUnavailableError:
                present, version = False, None
            expected = provider.binding or version
            self._providers.try_update(key, dataclasses.replace(provider, token_set=present, binding=expected,
                binding_valid=version is not None and expected == version), provider)
