# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelConfig` — изменение настроек ядра извне одной ручкой (ТЗ 1.15е-0 §3; арх 040 §5.4).

Ядро *может* писать свои настройки, модули — нет: модуль просит ядро, ядро проверяет и либо делает, либо отказывает
с причиной. У каждой настройки — класс изменяемости (`kernel/settings.py`): `live` применяется сразу и пишется в
файл, `restart` пишется и вступает после перезапуска, `fixed` извне не меняется. Порядок одного вызова
`kernel_config_async(**changes)`: неизвестное имя → ошибка целиком; те же валидаторы и инварианты, что при старте
(«текущие + изменения» собираются в новый `KernelSettings`) → невалидно — ошибка целиком, файл не тронут; `fixed` →
в отказы с причиной; событие `config_changing_atomic` (вето → ошибка с причиной: права решает модуль безопасности,
ядро прав не знает); запись `global_settings.toml` по месту актами `fs.file.*` (комментарии остаются), если у
процесса есть конфигурация запуска с путём файла — иначе (встроенное ядро) ничего не пишется, `persisted=False`, и
хозяин читает `kernel_config_pending_atomic()` сам; затем под замком: `live` — новый объект настроек у `Kernel` и
крючок `_apply_config(changes)` у каждой подсистемы, `restart` — в ожидающие; событие `config_changed_atomic`, INFO
`config.changed`. Вызовы сериализованы замком слоя: два одновременных запроса не затирают друг другу файл.
"""
import dataclasses

from kernel.acts import names as act_names
from kernel.atomic import atomic_operation
from kernel.events import EventPayload, SCOPE_UNDER_LOCK, declare_event_kind
from kernel.lib.toml_update import TomlUpdateError, update_values
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.settings import (CONFIG_CLASS_EXCEPTIONS, CONFIG_CLASSES, CONFIG_FIXED, CONFIG_LIVE, CONFIG_RESTART,
                             KernelSettings)
from kernel.subsystem import KernelSubsystem
from sync.async_floor import AsyncLock
from sync.collections_rw import ReadWriteDict

__all__ = ('CONFIG_CHANGED', 'CONFIG_CHANGING', 'CONFIG_CLASSES', 'CONFIG_FIXED', 'CONFIG_LIVE', 'CONFIG_RESTART',
           'ConfigChangedPayload', 'ConfigChangingPayload', 'ConfigOutcome', 'KernelConfig', 'KernelConfigError',
           'config_class_of')

#: События изменения настроек (каталог событий, строки 36–37): «перед» — с вето, «после» — факт.
CONFIG_CHANGING = declare_event_kind('config_changing_atomic', SCOPE_UNDER_LOCK,
                                     'настройки ядра сейчас изменятся по просьбе извне (вето — отказ целиком с причиной)')
CONFIG_CHANGED = declare_event_kind('config_changed_atomic', SCOPE_UNDER_LOCK,
                                    'настройки ядра изменены: что применено сразу, что после перезапуска, записано ли')


class KernelConfigError(ValueError):
    """Просьба изменить настройки отвергнута целиком: неизвестное имя, невалидное значение, вето, сбой записи."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ConfigChangingPayload(EventPayload):
    """Нагрузка «перед»: принятые к изменению пары «имя, значение» (без `fixed`); инициатор — из контекста."""

    changes: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ConfigChangedPayload(EventPayload):
    """Нагрузка «после»: те же пары, что применено сразу, что вступит после перезапуска, записано ли в файл."""

    changes: tuple = ()
    applied: tuple = ()
    pending: tuple = ()
    persisted: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class ConfigOutcome:
    """Исход одной просьбы: имена, применённые сразу; имена, что вступят после перезапуска; отказы «имя, причина»;
    записано ли в `global_settings.toml`."""

    applied: tuple
    pending: tuple
    refused: tuple
    persisted: bool


def config_class_of(name):
    """Класс изменяемости настройки ядра по имени (как в `global_settings.toml`); неизвестное имя — ошибка."""
    if name not in KernelSettings.__slots__:
        raise KernelConfigError(f'настройки ядра «{name}» нет')
    return CONFIG_CLASS_EXCEPTIONS.get(name, CONFIG_RESTART)


class KernelConfig(KernelSubsystem):
    """Одна дверь изменения настроек и память о том, что вступит после перезапуска."""

    def __init__(self, kernel):
        super().__init__(kernel, 'config')
        #: Что вступит после перезапуска: всё `restart`, прошедшее через ручку с момента старта (при старте пусто).
        self._pending = ReadWriteDict('config.pending')
        #: Просьбы сериализованы: чтение-правка-запись файла двумя вызовами вперемешку затёрло бы одну из них.
        self._calls = AsyncLock('config.calls')

    async def kernel_config_async(self, **changes):
        """Изменить настройки ядра: имена — как в `global_settings.toml`; исход — `ConfigOutcome` с причинами."""
        if not changes:
            raise KernelConfigError('просьба изменить настройки пуста: ни одного имени')
        async with self._calls.held(self._kernel.is_alive):
            refused, accepted = self._sort_atomic(changes)
            if not accepted:
                return ConfigOutcome((), (), refused, False)
            persisted = await self._persist_async(accepted)
            applied, pending = self._commit_atomic(accepted, persisted)
            return ConfigOutcome(applied, pending, refused, persisted)

    @atomic_operation('config.sort')
    def _sort_atomic(self, changes):
        """Проверки до любой записи: имена, валидаторы и инварианты целиком, класс; `fixed` — в отказы; вето."""
        settings = self._kernel.settings
        try:
            settings.with_changes(**changes)
        except (TypeError, ValueError) as error:
            raise KernelConfigError(f'настройки ядра не изменены: {error}') from None
        refused, accepted = [], {}
        for name, value in changes.items():
            if config_class_of(name) == CONFIG_FIXED:
                refused.append((name, f'настройка «{name}» извне не меняется: задаётся файлом при запуске'))
            else:
                accepted[name] = value
        if refused:
            self._notify(SEVERITY_WARNING, 'config.refused', '; '.join(reason for _, reason in refused))
        if accepted:
            result = self._kernel.events.kernel_emit_atomic(CONFIG_CHANGING,
                                                            ConfigChangingPayload(changes=tuple(accepted.items())))
            result.raise_if_vetoed(KernelConfigError, f'изменение настроек {sorted(accepted)}')
        return tuple(refused), accepted

    async def _persist_async(self, accepted):
        """Заменить значения в `global_settings.toml` по месту актами (образец — настройки модуля); нет пути —
        встроенное ядро, ничего не пишется (`False`)."""
        launch = self._kernel.launch_configuration
        path = launch.settings_path if launch is not None else None
        if path is None:
            return False
        acts = self._kernel.acts
        reader = acts.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME + '_async')
        writer = acts.kernel_get_act_atomic(act_names.FS_FILE_WRITE_ACT_NAME + '_async')
        if acts.kernel_get_act_atomic(act_names.FS_FILE_EXISTS_ACT_NAME).run(path).value:
            text = bytes((await reader.run_async(path)).value).decode('utf-8-sig')
        else:
            text = ''
        try:
            updated = update_values(text, {('', name): value for name, value in accepted.items()})
        except TomlUpdateError as error:
            raise KernelConfigError(f'настройки ядра не записаны в {path}: {error}') from None
        await writer.run_async(path, updated.encode('utf-8'), True)
        return True

    @atomic_operation('config.commit')
    def _commit_atomic(self, accepted, persisted):
        """Применить под замком: `live` — новый объект настроек и крючки подсистем, `restart` — в ожидающие."""
        kernel = self._kernel
        live = {name: value for name, value in accepted.items() if config_class_of(name) == CONFIG_LIVE}
        restart = {name: value for name, value in accepted.items() if name not in live}
        if live:
            kernel.kernel_replace_settings_atomic(kernel.settings.with_changes(**live))
            for name in kernel.subsystem_names():
                kernel.subsystem(name)._apply_config(live)
        for name, value in restart.items():
            self._pending.set(name, value)
        applied, pending = tuple(live), tuple(restart)
        kernel.events.kernel_emit_atomic(CONFIG_CHANGED, ConfigChangedPayload(
            changes=tuple(accepted.items()), applied=applied, pending=pending, persisted=persisted))
        parts = []
        if applied:
            parts.append(f'применено сразу: {", ".join(applied)}')
        if pending:
            parts.append(f'после перезапуска: {", ".join(pending)}')
        parts.append('записано в файл настроек' if persisted else 'не записано: ядро без файла настроек')
        self._notify(SEVERITY_INFO, 'config.changed', '; '.join(parts))
        return applied, pending

    @atomic_operation('config.pending')
    def kernel_config_pending_atomic(self):
        """Что вступит после перезапуска: `{имя: значение}` (копия); при старте пусто."""
        return dict(self._pending.snapshot())

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['pending'] = self.kernel_config_pending_atomic()
        return snapshot
