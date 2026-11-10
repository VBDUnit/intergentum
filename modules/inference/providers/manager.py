# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдеры (арх §3; ТЗ 2.2 §1.1 п.5): `Provider` — композиция осей «семейство × диалект» и «размещение» (движок —
фаза 4), без наследования; `ProviderManager` — имена без учёта регистра, умолчание, выбор провайдера агенту.

Пригоден включённый провайдер, у облачного — с токеном. Выбор агенту — цепочка селекторов (`selection.py`).

Токен провайдера — секретное поле `settings.toml` (`#@ type = "secret"`): ядро держит его в защищённых настройках модуля
(ТЗ ядра `TZ_kernel_protected_settings` §2.8), в копии настроек — `""`. Задан ли он — узнаётся при сборке провайдеров
(как и прочие настройки — к старту модуля: впервые заданный токен вступает после перезапуска); значение заданного
берётся в момент запроса (`token_async`) — заменённый токен действует сразу. Поле без разметки секрета — обычная
настройка: непустое значение копии и есть токен."""
import dataclasses

from kernel.modules import ProtectedSettingsUnavailableError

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
        return self.enabled and (self.placement != PLACEMENT_CLOUD or self.token_set)

    def stamp(self, model):
        """Штамп провайдера и модели для меты чанков (`inference.provider_stamp`)."""
        return f'{self.name}/{model}'


def token_path(section):
    return ('providers', section, 'token')


def token_set(ctx, section, plain):
    """Задан ли токен провайдера: неразмеченное непустое поле — да; иначе — есть ли секрет. Мир в контейнере
    синхронно секрет не видит (он у мира-родителя) — считается заданным, значение придёт асинхронно."""
    if plain:
        return True
    try:
        return ctx.kernel_get_settings_secret_non_atomic(token_path(section))[0]
    except ProtectedSettingsUnavailableError:
        return True


async def token_async(ctx, provider):
    """Токен провайдера для запроса (секретным аргументом акта); не задан — `""` сразу, без похода в хранилище."""
    if provider.plain_token:
        return provider.plain_token
    if not provider.token_set:
        return ''
    found, value = await ctx.kernel_get_settings_secret_async(token_path(provider.section))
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
        self._providers = {}
        for name, section in settings.providers.items():
            key = name.casefold()
            if key in self._providers:
                raise ValueError(f'провайдер «{name}» описан дважды (имена — без учёта регистра)')
            self._providers[key] = Provider(
                name=key, family=section.family, dialect=section.dialect, placement=section.placement,
                base_url=section.base_url, section=name, plain_token=section.token,
                token_set=token_set(ctx, name, section.token), enabled=section.enabled, advertise=section.advertise,
                models=tuple(section.models), default_model=section.default_model, streaming=section.streaming,
                economy=section.economy, max_parallel=_max_parallel(name, section),
                sampling=dict(section.sampling), extra=dict(section.extra))
        self.default = settings.default_provider.casefold() if settings.default_provider else ''

    def get(self, name):
        return self._providers.get(name.casefold()) if isinstance(name, str) else None

    def names(self):
        return tuple(self._providers)
