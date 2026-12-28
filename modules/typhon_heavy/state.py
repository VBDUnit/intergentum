# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля TyphonHeavy — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт ничего):
контекст, настройки, готовые варианты служебных текстов, дверь хоста библиотеки, каталог пакетов и имена
собственных регистраций для снятия в `unload`. Пул процессов-песочниц живёт внутри библиотеки.

Каталог пакетов пересобирается целиком и подменяется одним присваиванием (читатели — тела тулов и резолвер описания —
берут ссылку один раз и работают с неизменяемым снимком)."""
from sync.async_floor import AsyncLock
from sync.atomic import Atomic

CTX = None
SETTINGS = None
#: Язык → ключ текста → кортеж готовых вариантов (готовятся в `init`, генератор из-под замка не зовётся).
TEXTS = {}
TEXT_INDEX = Atomic(0)
#: Дверь хоста (`host.ActsHost`), подставленная библиотеке в `init`.
HOST = None
CATALOG_TASK = None
#: Каталог пакетов (`catalog.Catalog`, неизменяемый); `None` — ещё не собран (до «все модули загружены»).
CATALOG = None
#: Языковой текст библиотеки для модели (`lib.get_language_prompt(params)`: что есть в языке, чего нет) — по значению
#: флага файлов скрипта (`True`/`False` → текст): собирается с каталогом, в описание `run_python` идёт при полной
#: подробности текст того флага, что стоит в настройках сейчас. Пусто — ещё не собран.
LANGUAGE_PROMPTS = {}
#: Путь к ядру файловой системы песочницы (`external_environment/chunk_core.py`).
CORE_PATH = None
#: Дверь шрифтов ОС (`fonts.build`: `fontgate.Gate` над актами) либо `None` — папка шрифтов этой ОС неизвестна.
FONTS = None
#: Настройки модулей-поставщиков `{модуль: {секция: …}}`, объявленные библиотеке (`providers.py`, арх II.4.7, v26.113),
#: и замок сборов (по одному: встречные сборы не кладут прежние значения поверх новых).
PROVIDER_SETTINGS = {}
PROVIDER_JOBS = None
#: Имена собственных регистраций по видам — снимаются в `unload` в обратном порядке.
PUBLIC_FUNCTIONS = ()
TOOLS = ()
SUBSCRIPTIONS = ()


def reset():
    global CTX, SETTINGS, TEXTS, TEXT_INDEX, HOST, CATALOG, CORE_PATH, FONTS, PUBLIC_FUNCTIONS, TOOLS, SUBSCRIPTIONS
    global PROVIDER_SETTINGS, PROVIDER_JOBS, LANGUAGE_PROMPTS, CATALOG_TASK
    CTX = None
    SETTINGS = None
    TEXTS = {}
    TEXT_INDEX = Atomic(0)
    HOST = None
    CATALOG_TASK = None
    CATALOG = None
    LANGUAGE_PROMPTS = {}
    CORE_PATH = None
    FONTS = None
    PROVIDER_SETTINGS = {}
    PROVIDER_JOBS = AsyncLock('typhon_heavy.provider_jobs')
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()
    SUBSCRIPTIONS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
