# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""OAuth 2.1 для HTTP-серверов MCP (ТЗ модуля М8; спека MCP «Authorization»; протокол — `mcpwire.oauth`).

Кто включён. Сетевой сервер без заданного человеком токена (секретное поле `[auth.<сервер>].token` или заголовок
`Authorization` в конфиге) при `[oauth].enabled`. До первого `401` авторизатор шлёт запросы как есть (сервер может и
не требовать входа); с токенами из хранилища — с `Authorization: Bearer`.

Ответ `401`:
1. Есть токен обновления — обновить и повторить запрос (транспорт повторяет один раз). Обновление — одно на
   сервер: одновременные `401` ждут его же, иначе второй предъявил бы уже погашенный токен обновления.
2. Нет или обновить не вышло — поток входа (`LoginFlow`, один на сервер на всё время входа): метаданные ресурса
   и сервера авторизации, клиент (заданный `[auth.<сервер>].client_id` / секретом `client_secret` либо
   динамическая регистрация — запомненный по адресу возврата), общий приёмник возврата модуля (`callback.py`),
   ссылка входа с PKCE. Ссылку получает человек: браузер этой машины открывается на ней сам
   (`[oauth].open_browser`, акт модуля gui `gui.browser.open`; систему запустили без gui — браузер не открывается),
   плюс WARNING `mcp_tools.oauth_login_required` и текст
   отказа вызова (агент передаст её человеку). Запрос, получивший `401`,
   отказывает сразу со ссылкой — вход не держит ни подъём серверов, ни вызов.
3. Браузер вернулся с кодом — обмен на токены, токены — в защищённые настройки модуля (прямые двери ядра,
   навык `modules` §7а путь 2: выданный сервером токен — не настройка), сервер поднимается заново, аватары
   синхронизируются. Срок входа — `[oauth].login_timeout_sec`; вышел — поток кончается, следующий `401` начнёт новый.

Хранилище: `('oauth', <сервер>)` → `{url, client, tokens}`; сменился адрес сервера — прежние токены и клиент не
предъявляются (они выданы другому ресурсу). Значения токенов не попадают ни в оповещения, ни в тексты, ни в
состояние модуля.
"""
from kernel.acts import names as act_names
from kernel.acts.errors import ActNotRegisteredError, ActRefusedError
from kernel.clock import ClockWaitAbandonedError
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.mcp_tools import state, texts
from modules.mcp_tools.auth.static import StaticHeaders
from modules.mcp_tools.lib.mcpwire import oauth as wire
from modules.mcp_tools.lib.mcpwire import urls
from modules.mcp_tools.transports.base import HINTS
from sync.async_floor import AsyncManualResetEvent

REQUEST = 'net.http_client.request'
#: Акт модуля gui: открыть системный браузер. Нет gui — систему запустили без интерфейса, браузер не нужен.
BROWSER_OPEN = 'gui.browser.open'
STORE = 'oauth'
#: Байт случайности на `state` и на секрет PKCE (32 байта → 43 символа base64url: минимум RFC 7636).
RANDOM_BYTES = 32
#: Сколько байт тела ответа показать в причине отказа.
ERROR_EXCERPT = 200


def enabled_for(server, settings):
    return server.transport in ('streamable_http', 'sse') and settings.oauth.enabled


class OAuthAuthorizer(StaticHeaders):
    name = 'oauth'

    async def headers_async(self):
        headers = await super().headers_async()
        if _has_authorization(headers):
            return headers
        stored = await load_async(self.ctx, self.server)
        tokens = stored.get('tokens') or {}
        if tokens.get('access_token'):
            headers['Authorization'] = f'Bearer {tokens["access_token"]}'
        return headers

    async def unauthorized_async(self, status, headers):
        self.refusal = None
        if _has_authorization(await super().headers_async()):
            return False            # токен задал человек: подменять его входом модуль не вправе
        stored = await load_async(self.ctx, self.server)
        tokens = stored.get('tokens') or {}
        if tokens.get('refresh_token') and stored.get('client') and stored.get('token_endpoint'):
            key = ('refresh', self.server.name)
            handle = state.OAUTH_SHARED.get_or_add(key, lambda: self.ctx.kernel_spawn_task_non_atomic(
                self._refresh_async, stored, awaited=True, name=f'mcp: обновление токена {self.server.name}'))
            try:
                refreshed = await handle.result_async(lambda: self.ctx.is_alive)
            finally:
                found, current = state.OAUTH_SHARED.try_get(key)
                if found and current is handle:
                    state.OAUTH_SHARED.try_remove(key)
            if refreshed:
                return True
        flow = start_login(self.ctx, self.server, self.settings, headers.get('www-authenticate'))
        try:
            await self.ctx.kernel_create_stopwatch_atomic(self.settings.protocol.request_timeout_sec).wait_async(
                flow.ready, sanity=lambda: self.ctx.is_alive)
        except ClockWaitAbandonedError:
            return False
        if flow.url is not None:
            self.refusal = texts.text('oauth_login', server=self.server.name, url=flow.url)
        else:
            self.refusal = texts.text('oauth_failed', server=self.server.name,
                                      reason=flow.failure or texts.text('oauth_slow'))
        return False

    async def _refresh_async(self, stored):
        """Обновить токены → удалось ли; не удалось — токены стёрты (нужен новый вход), WARNING."""
        resource = wire.canonical_resource(self.server.url)
        request_headers, body = wire.refresh_request(stored['client'], stored['tokens']['refresh_token'], resource)
        try:
            answer = await post_async(self.ctx, stored['token_endpoint'], request_headers, body, self.settings)
            tokens = wire.token_response(answer['body'])
        except (OSError, ActRefusedError, wire.OAuthError) as error:
            self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.oauth_refresh_failed',
                                          f'сервер MCP {self.server.name!r}: токен не обновлён '
                                          f'({type(error).__name__}) — нужен новый вход')
            await save_async(self.ctx, self.server, dict(stored, tokens={}))
            return False
        tokens.setdefault('refresh_token', stored['tokens']['refresh_token'])
        await save_async(self.ctx, self.server, dict(stored, tokens=tokens))
        return True


def _has_authorization(headers):
    return any(name.lower() == 'authorization' for name in headers)


# --- хранилище ---

async def load_async(ctx, server):
    """Сохранённое для сервера; адрес сменился — пусто (токены выданы другому ресурсу)."""
    found, value = await ctx.kernel_get_protected_setting_async((STORE, server.name))
    if not found or not isinstance(value, dict) or value.get('url') != server.url:
        return {}
    return value


async def save_async(ctx, server, value):
    await ctx.kernel_set_protected_setting_async((STORE, server.name), dict(value, url=server.url))


# --- сеть ---

async def request_async(ctx, method, url, headers, body, settings):
    seconds = settings.http.read_timeout_sec
    try:
        answer = (await ctx.kernel_get_act_atomic(REQUEST).run_async(
            method, url, headers, body, float(seconds) if seconds > 0 else None, None, None, hints=HINTS)).value
    except ActNotRegisteredError as error:
        raise ConnectionError(f'сетевой транспорт недоступен: {error}') from None
    return answer


async def post_async(ctx, url, headers, body, settings):
    answer = await request_async(ctx, 'POST', url, headers, body, settings)
    if answer['status'] > 400:          # 400 — ошибка OAuth телом JSON, её разбирает вызывающий
        excerpt = answer['body'][:ERROR_EXCERPT].decode('utf-8', errors='replace').strip()
        raise wire.OAuthError(f'POST {url}: HTTP {answer["status"]}' + (f': {excerpt}' if excerpt else ''))
    return answer


async def get_json_async(ctx, urls, settings, what):
    """Первый адрес из списка, ответивший `200` → тело; ни один — `OAuthError`."""
    statuses = []
    for url in urls:
        answer = await request_async(ctx, 'GET', url, {'Accept': 'application/json'}, b'', settings)
        if answer['status'] == 200:
            return answer['body']
        statuses.append(f'{url} → HTTP {answer["status"]}')
    raise wire.OAuthError(f'{what} не найдены: ' + '; '.join(statuses))


# --- поток входа ---

def receiver(ctx):
    """Приёмник возврата модуля (один на модуль, создаётся первым входом)."""
    from modules.mcp_tools.auth.callback import CallbackReceiver
    return state.OAUTH_SHARED.get_or_add('receiver', lambda: CallbackReceiver(ctx))


def start_login(ctx, server, settings, challenge):
    """Поток входа сервера: идущий — он же, иначе новый (одна проверка-и-вставка словаря слоя примитивов)."""
    created = []

    def make():
        flow = LoginFlow(ctx, server, settings)
        created.append(flow)
        return flow
    flow = state.OAUTH_FLOWS.get_or_add(server.name, make)
    if created and created[0] is flow:
        ctx.kernel_spawn_task_non_atomic(flow.run_async, challenge, name=f'mcp: вход OAuth {server.name}')
    return flow


class LoginFlow:
    def __init__(self, ctx, server, settings):
        self.ctx = ctx
        self.server = server
        self.settings = settings
        self.url = None
        self.failure = None
        self.ready = AsyncManualResetEvent(f'mcp_tools.oauth_ready.{server.name}')
        self._arrived = AsyncManualResetEvent(f'mcp_tools.oauth_callback.{server.name}')
        self._code = None
        self._refused = None
        self._cancelled = False

    def _random(self):
        """Секрет PKCE и `state` — криптостойкие байты ОС актом (генератор ядра для них не годится: он не
        криптостойкий)."""
        data = self.ctx.kernel_get_act_atomic(act_names.ENTROPY_ACT_NAME).run(RANDOM_BYTES, hints=HINTS).value
        return self.ctx.kernel_encode_base_non_atomic(data, 'base64url', padding=False)

    def _open_browser(self):
        """Открыть браузер на ссылке входа актом gui; gui не загружен — не открывать (ссылка и так у человека:
        оповещение и ответ вызова). Не открылся — то же."""
        try:
            act = self.ctx.kernel_get_act_atomic(BROWSER_OPEN)
        except ActNotRegisteredError:
            return False
        return bool(act.run(self.url, hints=HINTS).value)

    def arrive(self, code, refused):
        """Приёмник: браузер вернулся — с кодом или с отказом сервера авторизации."""
        self._code, self._refused = code, refused
        self._arrived.set()

    def cancel(self):
        self._cancelled = True
        self._arrived.set()

    async def run_async(self, challenge):
        ctx, server = self.ctx, self.server
        callbacks = receiver(ctx)
        expected = None
        leased = False
        try:
            params = wire.parse_challenge(challenge)
            plan = await self._discover_async(params)
            await callbacks.acquire_async()
            leased = True
            redirect = await callbacks.address_async(self.settings)
            client = await self._client_async(plan, redirect)
            verifier = self._random()
            expected = self._random()
            callbacks.expect(expected, self)
            resource = wire.canonical_resource(server.url)
            self.url = wire.authorization_url(plan['metadata']['authorization_endpoint'], client['client_id'],
                                              redirect, wire.pkce_challenge(verifier), expected, resource,
                                              plan['scope'])
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.oauth_login_required',
                                     f'сервер MCP {server.name!r} требует входа: откройте ссылку {self.url}')
            if self.settings.oauth.open_browser:
                self._open_browser()
            self.ready.set()
            arrived = await ctx.kernel_create_stopwatch_atomic(self.settings.oauth.login_timeout_sec).wait_async(
                self._arrived, sanity=lambda: ctx.is_alive)
            if self._cancelled:
                self.failure = 'модуль выгружается'
                return None
            if self._code is None:
                raise wire.OAuthError(self._refused if arrived and self._refused else
                                      f'вход не выполнен за {self.settings.oauth.login_timeout_sec} с')
            headers, body = wire.code_request(client, self._code, redirect, verifier, resource)
            answer = await post_async(ctx, plan['metadata']['token_endpoint'], headers, body, self.settings)
            tokens = wire.token_response(answer['body'])
            stored = await load_async(ctx, server)
            await save_async(ctx, server, dict(stored, client=client, tokens=tokens,
                                               token_endpoint=plan['metadata']['token_endpoint']))
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'mcp_tools.oauth_signed_in',
                                     f'сервер MCP {server.name!r}: вход выполнен')
        except (OSError, ActRefusedError, wire.OAuthError) as error:
            self.failure = str(error) or type(error).__name__
            if ctx.is_alive and not self._cancelled:
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.oauth_failed',
                                         f'сервер MCP {server.name!r}: вход OAuth не удался ({type(error).__name__})')
            return None
        except ClockWaitAbandonedError:
            self.failure = 'модуль выгружается'
            return None
        finally:
            self.ready.set()
            if expected is not None:
                callbacks.forget(expected)
            if leased:
                callbacks.release(self.settings)
            flows = state.OAUTH_FLOWS
            if flows is not None:
                found, current = flows.try_get(server.name)
                if found and current is self:
                    flows.try_remove(server.name)
        manager = state.MANAGER
        if manager is not None and ctx.is_alive:
            manager.lift_after_login(server.name)
        return None

    async def _discover_async(self, params):
        """Метаданные ресурса → сервер авторизации → его метаданные. Сервер старой спеки (2025-03-26) метаданных
        ресурса не отдаёт — тогда сервером авторизации считается начало адреса самого сервера MCP."""
        ctx, server, settings = self.ctx, self.server, self.settings
        scopes = ()
        try:
            body = await get_json_async(ctx, wire.resource_candidates(server.url, params.get('resource_metadata')),
                                        settings, 'метаданные ресурса')
            issuers, scopes = wire.resource_metadata(body, server.url)
        except wire.OAuthError:
            if params.get('resource_metadata'):
                raise
            issuers = (urls.origin(server.url),)
        metadata = None
        reasons = []
        for issuer in issuers:
            try:
                metadata = wire.server_metadata(await get_json_async(ctx, wire.metadata_candidates(issuer), settings,
                                                                     'метаданные сервера авторизации'))
                break
            except wire.OAuthError as error:
                reasons.append(str(error))
        if metadata is None:
            raise wire.OAuthError('; '.join(reasons))
        entry = settings.auth.get(server.name)
        scope = (entry.scope if entry is not None and entry.scope else None) or params.get('scope') or \
            (' '.join(scopes) if scopes else None)
        return {'metadata': metadata, 'scope': scope}

    async def _client_async(self, plan, redirect):
        """Клиент: заданный человеком → запомненный для этого адреса возврата и точки обмена → регистрация."""
        ctx, server = self.ctx, self.server
        entry = self.settings.auth.get(server.name)
        if entry is not None and entry.client_id:
            found, secret = await ctx.kernel_get_settings_secret_async(('auth', server.name, 'client_secret'))
            client = {'client_id': entry.client_id, 'auth_method': 'none'}
            if found and isinstance(secret, str) and secret:
                client.update(client_secret=secret, auth_method=entry.client_auth)
            return client
        stored = await load_async(ctx, server)
        known = stored.get('client')
        endpoint = plan['metadata'].get('registration_endpoint')
        if isinstance(known, dict) and known.get('redirect_uri') == redirect and \
                stored.get('token_endpoint') == plan['metadata']['token_endpoint']:
            return known
        if not isinstance(endpoint, str) or not endpoint:
            raise wire.OAuthError('сервер авторизации не даёт регистрацию клиента — впишите client_id в '
                                  f'[auth.{server.name}]')
        answer = await post_async(ctx, endpoint, {'Content-Type': 'application/json', 'Accept': 'application/json'},
                                  wire.registration_request(self.settings.oauth.client_name, redirect, plan['scope']),
                                  self.settings)
        client = dict(wire.registration_response(answer['body']), redirect_uri=redirect)
        await save_async(ctx, server, dict(stored, client=client, tokens={},
                                           token_endpoint=plan['metadata']['token_endpoint']))
        return client
