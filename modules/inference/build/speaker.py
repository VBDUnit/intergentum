# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подпись говорящего (ТЗ контракта вызова §3.1; ТЗ «Порядок 04.11» §6): одно правило «кто сказал», два режима.

- **Как в запросе** (`sender`) — подпись только чужим репликам: свои идут ролью `assistant`, ответы тулов — ролью
  результата или префиксом; `inference.hide_from` на сообщении — никого; `inference.from` — подпись; автор — не сам
  агент и без `inference.hide_from` на себе — его id.
- **Плоско** (`flat_label`) — метка **всем**: в плоском списке кусков ролей протокола нет. Сам агент — «ты»; человек
  (`hide_from` на сообщении или на авторе, нет автора) — «user»; результат тула (маркер распознавателя) — «result of
  tool X»; `inference.from` — подпись; иначе — id агента-автора. Без «я» (`None`) метки «ты» не бывает.

Детерминизм (арх §7.2: кеш префикса у провайдеров): тексты меток — без случайных вариантов, язык выбирается один раз на
сборку; решение зависит только от меты сообщения, поля автора и `hide_from` активности-автора."""

#: Маркер результата тула в `inference.author_override` (ставит распознаватель; канон 120).
TOOL_MARKER = 'tool'
OVERRIDE_KEY = 'inference.author_override'
FROM_KEY = 'inference.from'
HIDE_FROM_KEY = 'inference.hide_from'
TOOL_KEY = 'recognizer.tool'
#: Язык системы — глобальная переменная ядра (`kernel/language.py`); шаблоны `[render]` с языками — по нему.
LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'


class Words:
    """Шаблоны `[render]` с языками — на языке системы, выбранном один раз на сборку (детерминизм запроса)."""

    def __init__(self, ctx, render):
        found, language = ctx.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
        self.language = language if found and isinstance(language, str) else DEFAULT_LANGUAGE
        self._render = render

    def text(self, name):
        bank = getattr(self._render, name)
        return bank.get(self.language) or bank.get(DEFAULT_LANGUAGE) or next(iter(bank.values()))

    def signed(self, sender, content):
        """Подпись отправителя первой строкой реплики: строка — перед текстом; части — в первой текстовой части."""
        if sender is None:
            return content
        line = self.text('from_line').format(sender=sender)
        if isinstance(content, str):
            return f'{line}\n{content}' if content else line
        parts = list(content)
        if parts and parts[0].get('type') == 'text':
            parts[0] = {**parts[0], 'text': f'{line}\n{parts[0]["text"]}'}
        else:
            parts.insert(0, {'type': 'text', 'text': line})
        return parts


def values_of(message):
    """Мета сообщения словарём «имя → значение» (видимые пары): живое сообщение — `Meta`, снимок ленты — пары."""
    meta = message.meta
    pairs = meta.pairs() if hasattr(meta, 'pairs') else meta
    return {key.name: value for key, value in pairs}


def _author_hidden(ctx, author):
    found = ctx.kernel_find_activity_atomic(author)
    return found is not None and found.meta.find_visible(HIDE_FROM_KEY)[1] is True


def sender(ctx, agent_id, message, values):
    """Режим «как в запросе»: кого подписать отправителем реплики собеседника или `None`. Сравнение с агентом — по
    полю автора, не по затенённому: реплики распознавателя до 03.11 — от имени самого агента."""
    if values.get(HIDE_FROM_KEY) is True:
        return None
    label = values.get(FROM_KEY)
    if isinstance(label, str) and label:
        return label
    author = message.author
    if author is None or author == agent_id or _author_hidden(ctx, author):
        return None
    return author.value


def flat_label(ctx, self_agent_id, message, values, words):
    """Режим «плоско»: метка говорящего для любого сообщения (текст по `[render]` на языке системы)."""
    if values.get(HIDE_FROM_KEY) is True:
        return words.text('flat_user')
    label = values.get(FROM_KEY)
    if isinstance(label, str) and label:
        return words.text('flat_other').format(sender=label)
    tool = values.get(TOOL_KEY)
    if values.get(OVERRIDE_KEY) == TOOL_MARKER and isinstance(tool, str) and tool:
        return words.text('flat_tool').format(tool=tool)
    author = message.author
    if author is not None and self_agent_id is not None and author == self_agent_id:
        return words.text('flat_you')
    if author is None or _author_hidden(ctx, author):
        return words.text('flat_user')
    return words.text('flat_other').format(sender=author.value)
