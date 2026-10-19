# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдеры (арх §3; ТЗ 2.2 §1.1 п.5): `Provider` — композиция осей «семейство × диалект» и «размещение» (движок —
фаза 4), без наследования; `ProviderManager` — имена без учёта регистра, умолчание, выбор провайдера агенту.

Выбор — по мете агента `inference.provider` (имя или список имён — первый пригодный), иначе умолчание модуля; пригоден
включённый провайдер, у облачного — с токеном. Селекторы-деревья 042 — следующим этапом (ТЗ §1.1 п.5)."""
import dataclasses

from kernel.entities.meta import AREA_GLOBAL

PROVIDER_KEY = 'inference.provider'
TARGET_MODEL_KEY = 'inference.target_model'
PLACEMENT_CLOUD = 'cloud'


@dataclasses.dataclass(frozen=True)
class Provider:
    name: str
    family: str
    dialect: str
    placement: str
    base_url: str
    token: str
    enabled: bool
    advertise: bool
    models: tuple
    default_model: str
    streaming: bool
    economy: int
    sampling: dict
    extra: dict

    @property
    def usable(self):
        return self.enabled and (self.placement != PLACEMENT_CLOUD or bool(self.token))

    def stamp(self, model):
        """Штамп провайдера и модели для меты чанков (`inference.provider_stamp`)."""
        return f'{self.name}/{model}'


class ProviderManager:
    def __init__(self, settings):
        self._providers = {}
        for name, section in settings.providers.items():
            key = name.casefold()
            if key in self._providers:
                raise ValueError(f'провайдер «{name}» описан дважды (имена — без учёта регистра)')
            self._providers[key] = Provider(
                name=key, family=section.family, dialect=section.dialect, placement=section.placement,
                base_url=section.base_url, token=section.token, enabled=section.enabled, advertise=section.advertise,
                models=tuple(section.models), default_model=section.default_model, streaming=section.streaming,
                economy=section.economy, sampling=dict(section.sampling), extra=dict(section.extra))
        self.default = settings.default_provider.casefold() if settings.default_provider else ''

    def get(self, name):
        return self._providers.get(name.casefold()) if isinstance(name, str) else None

    def names(self):
        return tuple(self._providers)

    def select(self, activity):
        """`(провайдер, модель)` агенту либо `(None, причина)`: мета агента, затем умолчание."""
        found, wanted = activity.meta.try_get(AREA_GLOBAL, PROVIDER_KEY)
        if found and isinstance(wanted, str):
            chain = [wanted]
        elif found and isinstance(wanted, list):
            chain = [item for item in wanted if isinstance(item, str)]
        else:
            chain = []
        if self.default:
            chain.append(self.default)
        for name in chain:
            provider = self.get(name)
            if provider is not None and provider.usable:
                found, model = activity.meta.try_get(AREA_GLOBAL, TARGET_MODEL_KEY)
                return provider, model if found and isinstance(model, str) and model else provider.default_model
        return None, f'нет пригодного провайдера среди {chain or ["—"]}'
