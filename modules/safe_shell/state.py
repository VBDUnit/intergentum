# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля безопасной оболочки — только то, чего в сущностях ядра нет (арх §4: кухни, переживающей
перезапуск, нет): контекст, настройки, готовые варианты текстов, дверь хоста, доступ к файлам, хост библиотеки,
состав команд (пути файлов и их сведения — пересобираются при старте) и имена своих регистраций для снятия в
`unload`."""
from sync.async_floor import AsyncLock
from sync.atomic import Atomic

CTX = None
SETTINGS = None
TEXTS = {}
TEXT_INDEX = Atomic(0)
#: Дверь хоста библиотеки (`host.ActsHost`) и доступ к файлам (`access.FsAccess`).
DOOR = None
ACCESS = None
#: Дверь шрифтов ОС (`fonts.build`: `fontgate.Gate` над актами) либо `None` — папка шрифтов этой ОС неизвестна.
FONTS = None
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
#: Сбор настроек поставщиков — по одному: встречные сборы не кладут прежние значения поверх новых.
PROVIDER_JOBS = None
ASSERTIONS = ()
PUBLIC_FUNCTIONS = ()
TOOLS = ()
SUBSCRIPTIONS = ()


def reset():
    global CTX, SETTINGS, TEXTS, TEXT_INDEX, DOOR, ACCESS, FONTS, HOST, COMMAND_PATHS, COMMANDS, COMMAND_LIBS
    global ASSERTIONS, PUBLIC_FUNCTIONS, TOOLS, SUBSCRIPTIONS, COMMAND_PROVIDERS, PROVIDER_SETTINGS
    global PROVIDER_JOBS
    CTX = None
    SETTINGS = None
    TEXTS = {}
    TEXT_INDEX = Atomic(0)
    DOOR = None
    ACCESS = None
    FONTS = None
    HOST = None
    COMMAND_PATHS = ()
    COMMANDS = {}
    COMMAND_LIBS = ()
    COMMAND_PROVIDERS = ()
    PROVIDER_SETTINGS = {}
    PROVIDER_JOBS = AsyncLock('safe_shell.provider_jobs')
    ASSERTIONS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()
    SUBSCRIPTIONS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
