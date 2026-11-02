# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство протокола (арх §8.2; ТЗ 2.2д §1) — базовый класс. Семейство знает чистые части протокола: тело запроса,
что оно доставляет нативно, какими способами доделывает ответ, как разобрать поток и однократный ответ, откуда и как
брать список моделей. Сеть, карантин и транспорт — у тел актов (`acts/generation.py`): тело берёт семейство по имени
и зовёт его методы. Новое семейство — наследник и строка реестра (`families/base.py::family_of`), не ветка `if`.

`driver` — каким телом акта семейство исполняется: `http` — общий сетевой путь (адрес запроса, заголовки, разборщик
семейства), `local` — без сети (дамми)."""
from modules.inference.providers.families import catalogs

DRIVER_HTTP = 'http'
DRIVER_LOCAL = 'local'
#: Способ `continuation` (арх §17а), который собирает сборщик запроса, — есть у любого семейства.
STYLE_USER_INSTRUCTION = 'user_instruction'


class Family:
    name = ''
    driver = DRIVER_HTTP
    #: Типы, которые семейство доставляет нативно (base64-инлайном в запросе).
    native_types = frozenset()
    #: Несёт ли протокол вложения в ответе тула. Нет — общая сборка оставляет в ответе тула текст (имена вложений на
    #: своих местах) и переносит сами вложения репликой пользователя сразу после ответов тулов (арх §7.4).
    tool_result_attachments = True
    #: Способы доделать ответ, которые умеет сериализатор семейства (кроме `user_instruction` — он есть всегда).
    continuation_styles = frozenset()
    #: Путь запроса генерации относительно адреса провайдера.
    chat_path = ''

    def serialize(self, request, quirks):
        """Нейтральный запрос сборщика → тело запроса семейства."""
        raise NotImplementedError(f'семейство {self.name}: нет сериализатора')

    def delivers(self, media_type):
        """Доставит ли семейство вложение этого типа нативно."""
        return media_type in self.native_types

    def accepted_types(self, modalities):
        """Типы, которые модель ест: текст всегда и нативные типы семейства по её модальностям (семейство типа —
        модальность: `image/png` — `image`)."""
        native = sorted(kind for kind in self.native_types if kind.split('/', 1)[0] in modalities)
        return (catalogs.TEXT_PLAIN,) + tuple(native)

    def continues(self, style):
        """Умеет ли семейство доделать ответ этим способом (`none` и незнакомый — нет)."""
        return style == STYLE_USER_INSTRUCTION or style in self.continuation_styles

    def parser_flags(self, quirks):
        """Что разборщику потока нужно знать о диалекте — опции `begin` (тело акта конфигурации не видит)."""
        return {}

    def request_headers(self, streaming, token):
        """Заголовки запроса генерации."""
        return {}

    def parser(self, flags):
        """Разборщик потока: `feed(строка)` → события, `done`, `close()` → хвост событий."""
        raise NotImplementedError(f'семейство {self.name}: нет разборщика потока')

    def parse_whole(self, text):
        """Однократный ответ (`streaming = false`) → события одной порцией."""
        raise NotImplementedError(f'семейство {self.name}: нет разбора однократного ответа')

    def sources(self, quirks):
        """Источники списка моделей по порядку: первый ответивший даёт список (`catalogs.ModelSource`)."""
        return catalogs.sources_of(quirks.models_sources if quirks is not None else ())
