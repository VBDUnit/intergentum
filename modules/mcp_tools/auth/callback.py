# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приёмник возврата OAuth — один на модуль: слушатель `net.http_server.*` на `[oauth].redirect_host:redirect_port`,
адрес возврата `http://<хост>:<порт>/callback`.

Один, потому что входов может идти несколько (два сервера потребовали вход одновременно), а порт возврата один и
постоянный (зарегистрированный клиент годен, пока адрес возврата тот же). Возврат разводится по `state` — у каждого
потока входа свой; чужой или устаревший `state` — страница ошибки, поток не трогается.

Слушатель поднимается первым входом и закрывается после простоя `[oauth].listener_idle_sec` (час: с запасом над
сроком входа) — или при выгрузке модуля. Слушает только адрес возврата (по умолчанию 127.0.0.1). Подъём — задача
модуля, общая для одновременных входов; не вышел (порт занят) — причина отдаётся входам, следующий вход пробует
заново.

Простой без гонок: вход берёт приёмник в аренду (`acquire_async` … `release`), счётчик аренд — `Atomic`. Сторож
простоя закрывает слушатель, только если аренд ноль и простой вышел, и только атомарным переходом счётчика 0 → −1
(«закрывается»): вход, пришедший в эту минуту, ждёт конца закрытия и поднимает слушатель заново, а не получает
закрытый.
"""
from kernel.acts.errors import ActRefusedError
from kernel.clock import ClockWaitAbandonedError
from modules.mcp_tools.lib.mcpwire import oauth as wire
from modules.mcp_tools.transports.base import HINTS
from sync.async_floor import AsyncManualResetEvent
from sync.atomic import Atomic
from sync.collections_rw import ReadWriteDict
from sync.errors import WaitExhaustedError

LISTEN = 'net.http_server.listen'
ACCEPT_BEGIN = 'net.http_server.accept.begin'
ACCEPT_NEXT = 'net.http_server.accept.next'
ACCEPT_FINISH = 'net.http_server.accept.finish'
SEND = 'net.http_server.send'
CLOSE = 'net.http_server.close'
CALLBACK_PATH = '/callback'
#: Потолок одновременных соединений слушателя: возврат — один запрос браузера на вход.
MAX_CONNECTIONS = 8
PAGE_DONE = ('<!doctype html><meta charset="utf-8"><title>OK</title>'
             '<p>Вход выполнен, окно можно закрыть.</p><p>Signed in, you can close this window.</p>')
PAGE_FAILED = ('<!doctype html><meta charset="utf-8"><title>Error</title>'
               '<p>Вход не выполнен: {reason}</p><p>Sign-in failed: {reason}</p>')
#: Ключи словаря задач приёмника: единственный подъём, единственный сторож простоя.
START = 'start'
WATCH = 'watch'
#: Счётчик аренд в состоянии «закрывается».
CLOSING = -1


def _escape(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


class CallbackReceiver:
    def __init__(self, ctx):
        self.ctx = ctx
        self.routes = ReadWriteDict('mcp_tools.oauth_routes')       # state → поток входа
        self._starts = ReadWriteDict('mcp_tools.oauth_listener')     # START → задача подъёма (одна на раз)
        self._talon = None
        self._closed = False
        self._leases = Atomic(0)
        self._last_release = Atomic(None)
        self._settled = AsyncManualResetEvent('mcp_tools.oauth_listener_settled')    # не идёт закрытие
        self._settled.set()

    async def acquire_async(self):
        """Взять приёмник в аренду на время входа; идёт закрытие по простою — дождаться его конца."""
        while True:
            leases = self._leases.get()
            if leases == CLOSING:
                try:
                    await self._settled.wait(lambda: self.ctx.is_alive)
                except WaitExhaustedError:
                    raise ConnectionError('модуль выгружается: вход не начат') from None
                continue
            if self._leases.compare_exchange(leases, leases + 1) == leases:
                return None

    def release(self, settings):
        """Вернуть аренду; последняя — запустить сторожа простоя (один на приёмник)."""
        self._last_release.set(self.ctx.kernel_get_coarse_time_atomic().work)
        if self._leases.decrement() == 1:
            self._starts.get_or_add(WATCH, lambda: self.ctx.kernel_spawn_task_non_atomic(
                self._watch_idle_async, settings.oauth.listener_idle_sec, name='mcp: простой слушателя OAuth'))

    async def _watch_idle_async(self, idle):
        """Сторож простоя: спит до конца простоя; аренд нет и простой вышел — закрыть (0 → −1 → закрыть → 0), иначе
        спать дальше. Запись о себе сторож убирает, пока счётчик в «закрывается»: ни один `release` не увидит
        уходящего сторожа вместо нового."""
        never = AsyncManualResetEvent('mcp_tools.oauth_idle')
        try:
            while self.ctx.is_alive and not self._closed:
                last = self._last_release.get()
                left = idle - (self.ctx.kernel_get_coarse_time_atomic().work - last) if last is not None else idle
                if left > 0 or self._leases.compare_exchange(0, CLOSING) != 0:
                    await self.ctx.kernel_create_stopwatch_atomic(max(left, 1.0)).wait_async(
                        never, sanity=lambda: self.ctx.is_alive and not self._closed)
                    continue
                self._settled.clear()
                try:
                    self._starts.try_remove(WATCH)
                    await self._close_listener_async()
                    self._starts.try_remove(START)
                finally:
                    self._leases.set(0)
                    self._settled.set()
                return None
        except ClockWaitAbandonedError:
            self._starts.try_remove(WATCH)
        return None

    async def address_async(self, settings):
        """Адрес возврата; слушатель поднят (этим вызовом или раньше). Не поднялся — `OSError` с причиной."""
        handle = self._starts.get_or_add(START, lambda: self.ctx.kernel_spawn_task_non_atomic(
            self._start_async, settings.oauth.redirect_host, settings.oauth.redirect_port, awaited=True,
            name='mcp: слушатель возврата OAuth'))
        address, failure = await handle.result_async(lambda: self.ctx.is_alive)
        if address is None:
            found, current = self._starts.try_get(START)
            if found and current is handle:
                self._starts.try_remove(START)     # следующий вход пробует заново
            raise ConnectionError(failure)
        return address

    async def _start_async(self, host, port):
        """→ (адрес возврата, None) или (None, причина)."""
        try:
            self._talon = (await self.ctx.kernel_get_act_atomic(LISTEN).run_async(
                port, host, None, None, MAX_CONNECTIONS, None, None, None, hints=HINTS)).value
        except (OSError, ActRefusedError) as error:
            return None, f'слушатель возврата {host}:{port} не поднялся: {type(error).__name__}: {error}'
        iterator = (await self.ctx.kernel_get_act_atomic(ACCEPT_BEGIN).run_async(self._talon, hints=HINTS)).value
        self.ctx.kernel_spawn_task_non_atomic(self._accept_async, iterator, name='mcp: возвраты OAuth')
        return f'http://{host}:{port}{CALLBACK_PATH}', None

    def expect(self, state, flow):
        self.routes.set(state, flow)

    def forget(self, state):
        self.routes.try_remove(state)

    async def _accept_async(self, iterator):
        ctx = self.ctx
        try:
            while ctx.is_alive and not self._closed:
                item = (await ctx.kernel_get_act_atomic(ACCEPT_NEXT).run_async(iterator, hints=HINTS)).value
                if item.get('done'):
                    return None
                if 'method' in item and not item.get('more'):
                    await self._answer_async(item)
        except (OSError, ActRefusedError, KeyError):
            return None                     # слушатель закрыт или умер: следующий вход поднимет новый
        finally:
            if ctx.is_alive:
                self._starts.try_remove(START)
                try:
                    await ctx.kernel_get_act_atomic(ACCEPT_FINISH).run_async(iterator, hints=HINTS)
                except (OSError, ActRefusedError, KeyError):
                    pass
        return None

    async def _answer_async(self, item):
        path, params = wire.parse_callback(item['path'])
        if item['method'] != 'GET' or path != CALLBACK_PATH:
            return await self._send_async(item['session'], 404, 'not found')
        found, flow = self.routes.try_get(params.get('state'))
        if not found:
            return await self._send_async(item['session'], 400, PAGE_FAILED.format(reason='state'))
        if params.get('error'):
            reason = params.get('error_description') or params['error']
            await self._send_async(item['session'], 400, PAGE_FAILED.format(reason=_escape(reason)))
            flow.arrive(None, f'сервер авторизации отказал: {params["error"]}')
            return None
        if not params.get('code'):
            return await self._send_async(item['session'], 400, PAGE_FAILED.format(reason='code'))
        await self._send_async(item['session'], 200, PAGE_DONE)
        flow.arrive(params['code'], None)
        return None

    async def _send_async(self, session, status, page):
        try:
            await self.ctx.kernel_get_act_atomic(SEND).run_async(
                session, status, {'Content-Type': 'text/html; charset=utf-8'}, page.encode('utf-8'), False, None,
                hints=HINTS)
        except (OSError, ActRefusedError, KeyError):
            pass                        # браузер ушёл: исход входа от страницы не зависит
        return None

    async def close_async(self):
        self._closed = True
        await self._close_listener_async()

    async def _close_listener_async(self):
        talon, self._talon = self._talon, None
        if talon is not None:
            try:
                await self.ctx.kernel_get_act_atomic(CLOSE).run_async(talon, hints=HINTS)
            except (OSError, ActRefusedError, KeyError):
                pass
