# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля безопасной оболочки — только то, чего в сущностях ядра нет (арх §4: кухни, переживающей
перезапуск, нет): контекст, настройки, готовые варианты текстов, дверь хоста, доступ к файлам, хост библиотеки,
состав команд (пути файлов и их сведения — пересобираются при старте) и имена своих регистраций для снятия в
`unload`."""
from sync.atomic import Atomic

CTX = None
SETTINGS = None
TEXTS = {}
TEXT_INDEX = Atomic(0)
#: Дверь хоста библиотеки (`host.ActsHost`) и доступ к файлам (`access.FsAccess`).
DOOR = None
ACCESS = None
#: Хост библиотеки — один на модуль (`shell.open_host`): пул процессов оболочки, правила доступа приходят с прогоном.
HOST = None
#: Состав команд: кортеж путей файлов (встроенные первыми) и сведения о командах «имя → описание, отличия, флаги» —
#: заменяются целиком одним присваиванием (читатели видят либо прежний, либо новый состав).
COMMAND_PATHS = ()
COMMANDS = {}
#: Папки `lib/` модулей, давших файлы команд (порядок состава): воркер кладёт их в путь импорта — файл команд зовёт
#: библиотеку своего модуля по короткому имени (`import microimg`), без своего поиска пути.
COMMAND_LIBS = ()
#: Модули-поставщики состава (чьи файлы команд вошли) и их настройки `{модуль: {секция: …}}` — воркеру при старте
#: (`providers.py`, арх §0.5, v26.113).
COMMAND_PROVIDERS = ()
PROVIDER_SETTINGS = {}
ASSERTIONS = ()
PUBLIC_FUNCTIONS = ()
TOOLS = ()
SUBSCRIPTIONS = ()


def reset():
    global CTX, SETTINGS, TEXTS, TEXT_INDEX, DOOR, ACCESS, HOST, COMMAND_PATHS, COMMANDS, COMMAND_LIBS, ASSERTIONS
    global PUBLIC_FUNCTIONS, TOOLS, SUBSCRIPTIONS, COMMAND_PROVIDERS, PROVIDER_SETTINGS
    CTX = None
    SETTINGS = None
    TEXTS = {}
    TEXT_INDEX = Atomic(0)
    DOOR = None
    ACCESS = None
    HOST = None
    COMMAND_PATHS = ()
    COMMANDS = {}
    COMMAND_LIBS = ()
    COMMAND_PROVIDERS = ()
    PROVIDER_SETTINGS = {}
    ASSERTIONS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()
    SUBSCRIPTIONS = ()
