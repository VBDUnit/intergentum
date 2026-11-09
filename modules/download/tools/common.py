# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у дескрипторов тулов модуля (арх §7): группа `network`, все опциональные, внешнее взаимодействие — да у всех
(акты сети). Метки потоков обязательны: `export` — `url` (адрес утекает в сеть всегда), `import` — `network` (данные
пришли из сети) — распознаватель и пересылка ставят их по `auto_export_mark` / `auto_import_mark`; `source` (сам адрес)
пишет тело на свой ответ. `compress.result_prompt` не ставится никому намеренно (концепт: `download_inline` жмёт
сам)."""
from kernel.tools import ToolArgument
from modules.download.texts import both

GROUP = 'network'
META = (('auto_export_mark', ('url',)), ('auto_import_mark', ('network',)))
#: Таймауты жизни по умолчанию (`APPENDIX_tool_timeouts`, раздел download): качалка — сутки «кратно за рамками»;
#: сведения по ссылке — сетевой короткий класс (300 с).
TIMEOUT_DOWNLOAD = 86400
TIMEOUT_INFO = 300

URL = ToolArgument('url', 'text', both('ссылка http(s)://… на то, что скачать', 'an http(s)://… link to download'))
CONTEXT = ToolArgument('context', 'text', both('зачем качаем: что хотим узнать (уходит сжатию)',
                                               'why we download: what we want to learn (goes to compression)'),
                       optional=True)

REFERER = ToolArgument('referer', 'text', both(
    'адрес страницы, с которой пришла ссылка (картинка или файл со страницы): некоторые сайты без него не отдают',
    'the address of the page the link came from (a picture or a file from a page): some sites do not serve without it'),
    optional=True)
LANGUAGE = ToolArgument('language', 'text', both(
    'на каком языке просить страницу: тег (ru, en, en-GB); по умолчанию — язык из настроек модуля (обычно язык '
    'системы). Нужен оригинал на другом языке — укажи его',
    'the language to ask the page in: a tag (ru, en, en-GB); by default the module setting (usually the system '
    'language). Need the original in another language — name it'),
    optional=True)


def descriptor(name, description, arguments, *, timeout):
    return dict(name=name, description=description, arguments=tuple(arguments), group=GROUP, external=True,
                meta=META, required=False, default_timeout=timeout)
