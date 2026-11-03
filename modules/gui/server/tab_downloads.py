# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файл из вкладки модуля на скачивание (письмо рекордера 02.11; намерение — `custom_tabs.py`).

- **Ссылка.** Модуль описал файл ответом `gui_custom_tab_call`: `{'download': {ref, name, size, type}}` (`ref` — его
  значение 078, gui его не разбирает и только возвращает модулю). gui заводит одноразовый знак (16 случайных байт
  актом) и отдаёт окну `{url, name, size}`; окно начинает обычную загрузку браузера по `url` (токен — параметром, как
  у страницы окна). Знак действует один раз, только для пользователя, которому выдан, и `[downloads].keep_s` секунд.
- **Байты.** `GET /api/tab_download/<знак>` → поток: gui тянет у модуля окнами
  `gui_custom_tab_download(tab, ref, offset, size, context) -> bytes` (обязательной процедурой; пусто — конец) и
  отдаёт порциями с `Content-Disposition: attachment`. Файл в память окна и бекенда целиком не поднимается.
- **Отказ.** Знака нет (истёк, уже взят, чужой) — 404. Функции нет или она упала до первой порции — 404 с причиной;
  посреди передачи — соединение рвётся (браузер покажет «загрузка не удалась»), WARNING `gui.custom_tab_download_failed`.

Сроки — внешней среды (браузер паузе мира не подчинён): настоящие часы актом, как у загрузок вложений."""
from kernel.notifications import SEVERITY_WARNING
from sync.collections_concurrent import ConcurrentDict

from modules.gui import state
from modules.gui.server import auth
from modules.gui.server.commands import Refused

PREFIX = '/api/tab_download/'
FUNCTION_NAME = 'gui_custom_tab_download'
#: Окно чтения у модуля за один вызов, байт (как у тел чанков, `live.py`).
WINDOW = 64 * 1024
DEFAULT_TYPE = 'application/octet-stream'
DEFAULT_NAME = 'file'
NAME_MAX = 255


def safe_name(name):
    """Имя файла для заголовка: без путей и управляющих символов; пусто — `file`."""
    text = name if isinstance(name, str) else ''
    text = text.replace('\\', '/').rsplit('/', 1)[-1]
    text = ''.join(ch for ch in text if ch.isprintable() and ch not in '"').strip()[:NAME_MAX]
    return text or DEFAULT_NAME


#: Символы, которые RFC 5987 (attr-char) пускает в `filename*` как есть; прочее — %XX байтов UTF-8.
ATTR_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!#$&+-.^_`|~')


def percent(text):
    """Значение `filename*` по RFC 5987: байты UTF-8 вне attr-char — %XX (заглавные)."""
    return ''.join(chr(b) if chr(b) in ATTR_CHARS else f'%{b:02X}' for b in text.encode('utf-8'))


def disposition(name):
    """`Content-Disposition` с запасным ASCII-именем и точным UTF-8 (RFC 6266 / 5987)."""
    fallback = ''.join(ch if ch.isascii() and ch.isprintable() else '_' for ch in name)
    return f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{percent(name)}'


class Download:
    __slots__ = ('sign', 'module', 'tab', 'ref', 'name', 'size', 'type', 'user', 'context', 'issued_at')

    def __init__(self, sign, tab, described, user, context, issued_at):
        self.sign = sign
        self.module = tab.module
        self.tab = tab.name
        self.ref = described.get('ref')
        self.name = safe_name(described.get('name'))
        size = described.get('size')
        self.size = size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None
        kind = described.get('type')
        self.type = kind if isinstance(kind, str) and kind and kind.isascii() and kind.isprintable() else DEFAULT_TYPE
        self.user = user
        self.context = context
        self.issued_at = issued_at


class TabDownloads:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts
        #: знак → `Download`.
        self._signs = ConcurrentDict(name='gui-tab-downloads')

    def register(self, routes):
        routes.api_prefixes.append(('GET', PREFIX, self.get))

    def _now(self):
        # Срок внешней среды: настоящие часы законны (навык `modules` §11а).
        return self._ctx.kernel_get_act_atomic(auth.CLOCK_ACT).run().value

    def issue(self, tab, described, command, context):
        """Описание файла от модуля → одноразовая ссылка окну `{url, name, size}`."""
        if not self._contracts.has_function(tab.module, FUNCTION_NAME):
            raise Refused('no_function')
        sign = auth.random_hex(self._ctx, 16)
        item = Download(sign, tab, described, command.user, context, self._now())
        self._signs.set(sign, item)
        return {'url': PREFIX + sign, 'name': item.name, 'size': item.size}

    def sweep(self):
        """Такт трансляции: знаки старше `[downloads].keep_s` — выбросить."""
        if self._signs.size() == 0:
            return
        now, keep = self._now(), state.SETTINGS.downloads.keep_s
        for sign, item in self._signs.snapshot():
            if now - item.issued_at >= keep:
                self._signs.try_remove(sign)

    async def get(self, request, user, body):
        sign = request.path[len(PREFIX):]
        found, item = self._signs.try_remove(sign) if sign else (False, None)   # одноразовый: взят — его больше нет
        if not found or item.user != user or self._now() - item.issued_at >= state.SETTINGS.downloads.keep_s:
            return await self._text(request, 404, 'not available')
        headers = {'content-type': item.type, 'content-disposition': disposition(item.name),
                   'cache-control': 'no-store', 'x-content-type-options': 'nosniff',
                   'content-security-policy': 'sandbox'}
        offset, status = 0, 200
        while True:
            try:
                data = await self._contracts.call(item.module, FUNCTION_NAME, item.tab, item.ref, offset, WINDOW,
                                                  item.context)
            except Refused as refusal:
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.custom_tab_download_failed',
                                               {'module': item.module, 'tab': item.tab, 'reason': refusal.reason,
                                                'offset': offset})
                if status is not None:
                    return await self._text(request, 404, f'{refusal.reason}: {refusal.text or ""}'.rstrip(': '))
                return await self._server.transport_close(request.session)   # посреди передачи — рвём: файл не целый
            data = bytes(data or b'')
            offset += len(data)
            last = not data or (item.size is not None and offset >= item.size)
            request.started = True
            await self._server.transport_send(request.session, status, headers if status else None, data, not last)
            if last:
                return None
            status = None

    async def _text(self, request, status, text):
        request.started = True
        await self._server.transport_send(request.session, status, {'content-type': 'text/plain; charset=utf-8',
                                                                     'x-content-type-options': 'nosniff'},
                                          text.encode('utf-8'), False)
