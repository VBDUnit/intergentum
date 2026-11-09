# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сведения об объекте по ссылке (арх §7 «шестёрка метаинформации»; ТЗ §2.4): один запрос `HEAD` (сервер не умеет —
`GET` с `Range: bytes=0-0`, тело не читается). `get_info` отдаёт всё разом, пятёрка — по одному полю поверх той же
функции. «Сервер не отдал» — честный текст, не ошибка; даты создания в HTTP не бывает — всегда честное «не сообщает»,
запроса для неё нет."""
from modules.download import http_stream, protection, texts
from modules.download.common import answer, checked_url, me

FIELDS = ('all', 'size', 'type', 'modified', 'hash')


def _hashes(info):
    return ', '.join(f'{name}={value}' for name, value in sorted(info.hashes.items()))


def _ranges(info):
    return texts.text({True: 'yes', False: 'no', None: 'unknown'}[info.ranges])


def _all(info):
    lines = [texts.text('info_address', value=info.url), texts.text('info_status', value=info.status)]
    if info.size is not None:
        lines.append(texts.text('info_size', value=info.size))
    if info.content_type:
        lines.append(texts.text('info_type', value=info.content_type))
    if info.modified is not None:
        lines.append(texts.text('info_modified', value=info.modified.isoformat()))
    if info.etag:
        lines.append(texts.text('info_etag', value=info.etag))
    if info.hashes:
        lines.append(texts.text('info_hash', value=_hashes(info)))
    lines.append(texts.text('info_ranges', value=_ranges(info)))
    if info.filename:
        lines.append(texts.text('info_name', value=info.filename))
    lines.append(texts.text('info_created'))
    return '\n'.join(lines)


def _field(info, field):
    if field == 'size':
        return (texts.text('info_size', value=info.size) if info.size is not None
                else texts.text('not_reported', what=texts.text('what_size')))
    if field == 'type':
        return (texts.text('info_type', value=info.content_type) if info.content_type
                else texts.text('not_reported', what=texts.text('what_type')))
    if field == 'modified':
        return (texts.text('info_modified', value=info.modified.isoformat()) if info.modified is not None
                else texts.text('not_reported', what=texts.text('what_modified')))
    return (texts.text('info_hash', value=_hashes(info)) if info.hashes
            else texts.text('not_reported', what=texts.text('what_hash')))


async def describe(url, field):
    """Тело шестёрки: ссылка → текст сведений (`field` — одно из `FIELDS`); ответ — сообщение с `source`."""
    activity = me()
    url = checked_url(url)
    try:
        info = await http_stream.probe(url)
    except OSError as error:
        return answer(activity, url, texts.text('network', error=error))
    if info.status >= 400:
        text = protection.refusal_by_head(info.status, info.headers)
    elif field == 'all':
        text = _all(info)
    else:
        text = _field(info, field)
    return answer(activity, url, text)


def creation_date(url):
    """`get_creation_date`: в HTTP даты создания нет — честный текст без запроса (ссылка проверяется на форму)."""
    checked_url(url)
    return texts.text('creation_never')

