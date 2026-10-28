# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки менеджера модулей и контекста модуля (ТЗ 1.13 §2.1) — диагностируемые, различимые (арх 060 «Ошибки»)."""


class ModuleError(RuntimeError):
    """Корень ошибок менеджера модулей."""


class ModuleLoadError(ModuleError):
    """Критический сбой загрузки: система не стартует. `problems` — ВСЕ найденные проблемы, не первая (концепт 060)."""

    def __init__(self, problems):
        self.problems = tuple(problems)
        super().__init__('загрузка модулей невозможна: ' + '; '.join(self.problems))


class ModulesAlreadyLoadedError(ModuleError):
    """Дверь загрузки позвана второй раз: смена состава модулей = рестарт (вердикт bs)."""


class ModuleNotLoadedError(ModuleError):
    """Модуль не загружен (не найден, отключён, упал или уже выгружен)."""


class ModuleUnloadingError(ModuleError):
    """Модуль выгружается: двери закрыты, новых вызовов нет (концепт 040 «Модули и регистрация сущностей»)."""


class PublicFunctionNotFoundError(ModuleError):
    """У модуля нет такой публичной функции (или её снимает не владелец)."""


class PublicFunctionClassError(ModuleError):
    """Класс вызова не совпал с задекларированным классом функции (арх 060 «Вызов публичных функций»)."""


class PublicFunctionRegistrationError(ModuleError):
    """Гейт регистрации публичной функции: имя, класс, форма, описание, коллизия."""


class ModuleContextDeadError(ModuleError):
    """Контекст погашен выгрузкой: любой вызов через него — ошибка с именем модуля-зомби (арх 040 §1.3)."""


class ModuleContextTransferError(ModuleError):
    """`ModuleContext` среди аргументов публичной функции: контекст — идентичность, он непередаваем (арх 040 §1.3)."""


class ModuleSettingsError(ModuleError):
    """Настройки модуля: не по схеме, запись секции ядра, таблица по месту."""


class SettingsTextError(ModuleSettingsError):
    """Текст настроек не принят: не TOML (`line` — строка ошибки, если разбор её назвал) либо не текст."""

    def __init__(self, message, line=None):
        super().__init__(message)
        self.line = line


class SettingsSecretTextError(SettingsTextError):
    """Текст настроек не принят из-за секретного поля: новое значение (секрет текстом не задаётся — только дверью
    секретного поля, решение 27.10) либо маска у незаданного."""


class SettingsValueError(ModuleSettingsError):
    """Значение настройки не принято по разметке умолчаний: ключа нет, тип, пределы, варианты, шаблон сущности,
    секция ядра, секрет значением, поле только для чтения. `path` — путь ключа."""

    def __init__(self, message, path=None):
        super().__init__(message)
        self.path = path


class SettingsChangedError(ModuleSettingsError):
    """Файл настроек изменился с момента чтения: штамп `expect` не совпал с текущим (`current`); файл не тронут."""

    def __init__(self, message, current):
        super().__init__(message)
        self.current = current


class RemoteControlShapeError(ModuleError):
    """Класс с `@remote_control` не по регламенту пульта (арх 060 «Пульты»): метод без постфикса класса, `_async` не
    `async def` или наоборот, сериализация пульта."""


class RemoteControlDeadError(ModuleError):
    """Нажатие погашенного пульта: вызов, в который его отдали, уже кончился (арх 060 «Пульты», П2)."""


class RemoteControlTransferError(ModuleError):
    """Пульт отдан не своим создателем или повторно (арх 060 «Пульты», П3–П4)."""


class ProtectedSettingsError(ModuleError):
    """Защищённые настройки модуля (ТЗ `TZ_kernel_protected_settings`; черновик архитектуры §9) — общий предок."""


class ProtectedSettingsFileError(ProtectedSettingsError, PermissionError):
    """Публичный файловый акт на файле защищённых настроек (`settings.bin`, его поколения и временные файлы,
    `settings.lock`, файл главного ключа): эти файлы меняет и читает только приватный контур ядра `protected.*`."""


class ProtectedSettingsLimitError(ProtectedSettingsError, ValueError):
    """Защищённая настройка вне лимитов (форма, размер, синхронная дверь не для такого значения или файла)."""


class ProtectedSettingsCorruptedError(ProtectedSettingsError):
    """Файл защищённых настроек модуля не читается ни в одной версии: поверх него не пишется; выход — сброс."""


class ProtectedSettingsKeyError(ProtectedSettingsError):
    """Главный ключ защищённых настроек потерян или не читается: файлы модулей не читаются и не перезаписываются."""


class ProtectedSettingsUnavailableError(ProtectedSettingsError):
    """Защищённые настройки недоступны этой дверью (ТЗ `TZ_kernel_protected_settings` §2.5): мир в контейнере — своего
    хранилища нет, синхронные двери отказывают («зовите `_async`»); мир-родитель не отвечает, не представился, отключил
    ответы контейнерам (`protected_settings_containers`) или запрос не вскрывается."""
