# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`download` и `download_async` (арх §7): одна работа — скачать в файл (`to_file.py`); второй — асинхронный ТУЛ
(завершения не ждут), его тело печатает `run_in_background` с нагрузкой `download` (`launch.py`). Снапшот-контракты:
`download` — ПРОДОЛЖЕНИЕ (параметры — аргументы вызова, смещение — размер `.download` на диске), `download_async` —
РЕСТАРТ по отметке напечатанного вызова."""
from kernel.tools import ToolArgument
from modules.download import launch, to_file
from modules.download.common import refusing
from modules.download.texts import both
from modules.download.tools.common import CONTEXT, LANGUAGE, REFERER, TIMEOUT_DOWNLOAD, URL, descriptor


@refusing
async def download(url, path=None, replace_policy=None, context=None, referer=None, language=None):
    return await to_file.download_to_file(url, path, replace_policy, context, referer, language)


@refusing
async def download_async(url, path=None, replace_policy=None, context=None, referer=None, language=None):
    return await launch.download_async_body(url, path, replace_policy, context, referer, language)


def _arguments(settings):
    path = ToolArgument('path', 'text', both(
        'куда сохранить: файл или папка (тогда имя — от сервера); пусто — рабочая папка',
        'where to save: a file or a folder (then the name comes from the server); empty — the working folder'),
        optional=True)
    policy = ToolArgument('replace_policy', 'text', both(
        'файл уже есть: skip — оставить, overwrite — перекачать, if_newer — если на сервере новее, if_differs — если '
        'отличается (размер, хеш, дата)',
        'the file already exists: skip — keep it, overwrite — download again, if_newer — when the server has a newer '
        'one, if_differs — when it differs (size, hash, date)'),
        optional=True, default=settings.behavior.replace_policy)
    return (URL, path, policy, CONTEXT, REFERER, LANGUAGE)


def tools(settings):
    arguments = _arguments(settings)
    return (
        (descriptor('download', both(
            'Скачать файл по ссылке на диск — с прогрессом в своей ленте и докачкой при обрыве (повторный вызов с тем '
            'же адресом и путём продолжит с места). Когда нужен ФАЙЛ (для программ, человека, больших объёмов). Нужно '
            'содержимое себе в контекст — download_inline. Вернёт путь, размер, докачано ли. Не для страниц, которые '
            'надо прочитать.',
            'Download a file by link to disk — with progress in its feed and resume after a break (calling again with '
            'the same link and path continues from where it stopped). Use when you need a FILE (for programs, a human, '
            'large volumes). Need the content in your context — download_inline. Returns the path, size, whether it '
            'resumed. Not for pages you need to read.'), arguments, timeout=TIMEOUT_DOWNLOAD), download),
        (descriptor('download_async', both(
            'То же, что download, но не ждёт конца: запускает скачивание в фоне и сразу отвечает «запущено» (или '
            'почему не запустилось); результат придёт позже отдельным сообщением. Для долгих скачиваний, пока ты '
            'работаешь дальше.',
            'The same as download but does not wait for the end: starts the download in the background and answers '
            'at once «started» (or why it did not start); the result arrives later as a separate message. For long '
            'downloads while you keep working.'), arguments, timeout=TIMEOUT_DOWNLOAD), download_async),
    )
