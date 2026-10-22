# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelConfig` — изменение настроек ядра извне одной ручкой (ТЗ 1.15е-0 §3; арх 040 §5.4).

Ядро *может* писать свои настройки, модули — нет: модуль просит ядро, ядро проверяет и либо делает, либо отказывает
с причиной. У каждой настройки — класс изменяемости (`kernel/settings.py`): `live` применяется сразу и пишется в
файл, `restart` пишется и вступает после перезапуска, `fixed` извне не меняется. Порядок одного вызова
`kernel_config_async(**changes)`: неизвестное имя → ошибка целиком; те же валидаторы и инварианты, что при старте
(«текущие + изменения» собираются в новый `KernelSettings`) → невалидно — ошибка целиком, файл не тронут; `fixed` →
в отказы с причиной; событие `config_changing_atomic` (вето → ошибка с причиной: права решает модуль безопасности,
ядро прав не знает); запись `global_settings.toml` по месту (`kernel/toml_file.py`: актами `fs.file.*` под кадром
вызывающего, комментарии остаются, временный файл и переименование), если у процесса есть конфигурация запуска с путём
файла — иначе (встроенное ядро) ничего не пишется, `persisted=False`, и
хозяин читает `kernel_config_pending_atomic()` сам; затем под замком: `live` — новый объект настроек у `Kernel` и
крючок `_apply_config(changes)` у каждой подсистемы, `restart` — в ожидающие; событие `config_changed_atomic`, INFO
`config.changed`. Вызовы сериализованы замком слоя: два одновременных запроса не затирают друг другу файл.
"""
import dataclasses

from kernel.atomic import atomic_operation
from kernel.events import EventPayload, SCOPE_UNDER_LOCK, declare_event_kind
from kernel.lib.settings_text import join_text, split_text
from kernel.lib.toml_update import TomlUpdateError
from kernel.modules.errors import SettingsChangedError
from kernel.modules.model import SettingsStamp, SettingsWriteOutcome
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.settings import (CONFIG_CLASS_EXCEPTIONS, CONFIG_CLASSES, CONFIG_FIXED, CONFIG_LIVE, CONFIG_RESTART,
                             KernelSettings)
from kernel.subsystem import KernelSubsystem
from kernel.toml_file import TomlFileUpdater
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
        self._file = TomlFileUpdater(kernel, 'config.settings_file')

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

    @property
    def settings_file(self):
        """Писатель `global_settings.toml` — менеджер модулей спрашивает у него «писался ли файл после старта»."""
        return self._file

    async def write_settings_text_async(self, path, text, values, expect):
        """Записать `global_settings.toml` целиком (заход К-1; зовёт дверь менеджера модулей). `values` — разобранный
        TOML текста: собирается в `KernelSettings` целиком, как при запуске (неизвестное имя, лишняя таблица, невалидное
        значение — `KernelConfigError`, файл не тронут); изменения против текущих — через те же проверки и вето, что у
        `kernel_config_async`; `live` — сразу, `restart` и `fixed` — после перезапуска (файл читается при старте)."""
        try:
            KernelSettings(**values)
        except (TypeError, ValueError) as error:
            raise KernelConfigError(f'текст настроек ядра не принят: {error}') from None
        current = self._kernel.settings
        changes = {name: value for name, value in values.items()
                   if name in KernelSettings.__slots__ and getattr(current, name) != value}
        async with self._calls.held(self._kernel.is_alive):
            fixed = {}
            if changes:
                fixed = {name: value for name, value in changes.items() if config_class_of(name) == CONFIG_FIXED}
                accepted = {name: value for name, value in changes.items() if name not in fixed}
                self._check_atomic(changes, accepted)
            else:
                accepted = {}
            data = await self._file.read_bytes_async(path)
            bom, newline = (split_text(data)[1:] if data is not None else (False, '\n'))

            def check():
                if expect is not None:
                    info = self._file.file_info(path)
                    now = SettingsStamp(info.size, info.modified, bom, newline) if info is not None else None
                    if now is None or not expect.same_file(now):
                        raise SettingsChangedError(f'файл настроек «{path}» изменился с момента чтения — запись отменена', now)
            info = await self._file.write_bytes_async(path, join_text(text, bom, newline), check=check)
            applied, pending = self._commit_atomic(accepted, True) if accepted else ((), ())
            return SettingsWriteOutcome(None, SettingsStamp(info.size, info.modified, bom, newline), applied,
                                        tuple(pending) + tuple(fixed), ())

    async def apply_file_values_async(self, values):
        """`global_settings.toml` изменился (наблюдатель настроек менеджера модулей; ТЗ `TZ_kernel_settings_live` К3):
        разобранные значения собираются в `KernelSettings` целиком, как при запуске (не собираются — WARNING
        `config.file_rejected`, ничего не меняется); изменения против текущих, ещё не ждущие перезапуска с тем же
        значением: `fixed` — WARNING, `live` — сразу, `restart` — в ожидающие. Вето `config_changing_atomic` здесь не
        спрашивается: файл уже изменён оператором — отказать нечему. Записи ручками ядра (`kernel_config_async`,
        текст настроек) приходят сюда же и уже применены — повторно ничего не делается. Вернуть `(applied, pending)`."""
        try:
            KernelSettings(**values)
        except (TypeError, ValueError) as error:
            self._notify(SEVERITY_WARNING, 'config.file_rejected',
                         f'файл настроек ядра изменён, но не принят: {error} — действуют прежние настройки')
            return (), ()
        async with self._calls.held(self._kernel.is_alive):
            return self._apply_file_atomic(values)

    @atomic_operation('config.apply_file')
    def _apply_file_atomic(self, values):
        current, pending = self._kernel.settings, self._pending
        changes = {}
        for name, value in values.items():
            if name not in KernelSettings.__slots__ or getattr(current, name) == value:
                continue
            found, waiting = pending.try_get(name)
            if found and waiting == value:
                continue
            changes[name] = value
        if not changes:
            return (), ()
        try:
            current.with_changes(**changes)
        except (TypeError, ValueError) as error:
            self._notify(SEVERITY_WARNING, 'config.file_rejected',
                         f'файл настроек ядра изменён, но не принят: {error} — действуют прежние настройки')
            return (), ()
        fixed = sorted(name for name in changes if config_class_of(name) == CONFIG_FIXED)
        if fixed:
            self._notify(SEVERITY_WARNING, 'config.refused',
                         f'в файле настроек ядра изменены настройки, которые на ходу не меняются: {", ".join(fixed)} — '
                         f'вступят после перезапуска')
            for name in fixed:
                self._pending.set(name, changes.pop(name))
        if not changes:
            return (), tuple(fixed)
        applied, waiting = self._commit_atomic(changes, True)
        return applied, tuple(waiting) + tuple(fixed)

    @atomic_operation('config.check')
    def _check_atomic(self, changes, accepted):
        """Проверки текста до записи: валидаторы и инварианты целиком («текущие + изменения»), вето на принятые."""
        try:
            self._kernel.settings.with_changes(**changes)
        except (TypeError, ValueError) as error:
            raise KernelConfigError(f'настройки ядра не изменены: {error}') from None
        if accepted:
            result = self._kernel.events.kernel_emit_atomic(CONFIG_CHANGING,
                                                            ConfigChangingPayload(changes=tuple(accepted.items())))
            result.raise_if_vetoed(KernelConfigError, f'изменение настроек {sorted(accepted)}')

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
        """Заменить значения в `global_settings.toml` по месту (`kernel/toml_file.py`, та же процедура, что у настроек
        модуля); нет пути — встроенное ядро, ничего не пишется (`False`)."""
        launch = self._kernel.launch_configuration
        path = launch.settings_path if launch is not None else None
        if path is None:
            return False
        try:
            await self._file.update_async(path, {('', name): value for name, value in accepted.items()})
        except TomlUpdateError as error:
            raise KernelConfigError(f'настройки ядра не записаны в {path}: {error}') from None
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
